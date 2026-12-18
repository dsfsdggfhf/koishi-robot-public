"""Dashboard inventory reuse never changes media deletion decisions."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from bili_social_bot import operations

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('inventory_control', ROOT/'手机控制台/control_core.py')
phone = importlib.util.module_from_spec(spec)
spec.loader.exec_module(phone)


class InventoryCacheTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.media = self.root/'media'
        self.media.mkdir()
        self.video = self.media/'BVabcdefghij'
        self.video.mkdir()
        (self.video/'frame.jpg').write_bytes(b'existing image bytes')
        self.config = {'state_file':str(self.root/'state.json'), 'log_file':str(self.root/'bot.log'),
                       'media_understanding':{'cache_dir':str(self.media)}, 'ai':{'enabled':True}}
        self.save_config()
        self.core = phone.ControlCore(self.root, self.root/'phone')
        self.addCleanup(patch.stopall)
        patch.object(operations, 'project_root', return_value=self.root).start()

    def save_config(self):
        (self.root/'config.json').write_text(json.dumps(self.config), encoding='utf-8')

    def read(self, clock):
        with patch.object(phone.time, 'monotonic', return_value=clock):
            return self.core._metrics()

    def test_five_metrics_refreshes_reuse_one_inventory_then_expire(self):
        now = datetime.now()
        with patch.object(operations, 'media_cleanup', wraps=operations.media_cleanup) as scan:
            for index, clock in enumerate((1000,1121,1242,1363,1484)):
                (self.root/'state.json').write_text(json.dumps({'daily':{
                    now.date().isoformat():{'comments':index}}}), encoding='utf-8')
                result = self.read(clock)
                self.assertEqual(result['daily']['comments'],index)
                self.assertEqual(result['stale_audio']['cache_bytes'],20)
            self.assertEqual(scan.call_count,1)
            self.assertTrue(result['stale_audio']['cached'])
            self.assertEqual(result['stale_audio']['cache_age_seconds'],484)
            self.read(1601)
            self.assertEqual(scan.call_count,2)

    def test_config_and_directory_changes_invalidate_inside_metrics_ttl(self):
        with patch.object(operations, 'media_cleanup', wraps=operations.media_cleanup) as scan:
            self.read(1000)
            before=self.media.stat()
            (self.media/'extra.bin').write_bytes(b'new')
            os.utime(self.media,ns=(before.st_atime_ns,before.st_mtime_ns+1_000_000_000))
            self.assertEqual(self.read(1001)['stale_audio']['cache_bytes'],23)
            self.config['ai']['enabled']=False
            self.save_config()
            self.read(1002)
            self.assertEqual(scan.call_count,3)

    def test_replaced_directory_identity_and_new_path_do_not_reuse_old_size(self):
        self.read(1000)
        original=self.media.stat()
        self.media.rename(self.root/'old-media')
        self.media.mkdir()
        (self.media/'new.bin').write_bytes(b'new bytes')
        os.utime(self.media,ns=(original.st_atime_ns,original.st_mtime_ns))
        self.assertEqual(self.read(1001)['stale_audio']['cache_bytes'],9)
        other=self.root/'other-media';other.mkdir()
        self.config['media_understanding']['cache_dir']=str(other)
        self.save_config()
        self.assertEqual(self.read(1002)['stale_audio']['cache_bytes'],0)

    def test_configuration_content_invalidates_when_file_metadata_is_preserved(self):
        self.config['daily_comment_limit']=10
        self.save_config()
        with patch.object(operations,'media_cleanup',wraps=operations.media_cleanup) as scan:
            self.read(1000)
            stat=(self.root/'config.json').stat()
            self.config['daily_comment_limit']=11
            self.save_config()
            os.utime(self.root/'config.json',ns=(stat.st_atime_ns,stat.st_mtime_ns))
            self.read(1001)
            self.assertEqual(scan.call_count,2)

    def test_partial_refresh_retains_previous_complete_inventory_and_timestamp(self):
        first=self.read(1000)['stale_audio']
        with patch.object(operations,'_cache_size',return_value=(0,1)):
            result=self.read(1601)
        inventory=result['stale_audio']
        self.assertEqual(inventory['cache_bytes'],first['cache_bytes'])
        self.assertEqual(inventory['scanned_at'],first['scanned_at'])
        self.assertTrue(inventory['complete'])
        self.assertTrue(inventory['refresh_error'])
        self.assertEqual(inventory['cache_age_seconds'],601)
        self.assertIn('刷新失败',operations.status_html(result))

    def test_first_partial_scan_and_missing_directory_are_shown_as_incomplete(self):
        with patch.object(operations,'_cache_size',return_value=(0,1)):
            result=self.read(1000)
        self.assertFalse(result['stale_audio']['complete'])
        self.assertIn('未完成',operations.status_html(result))
        self.assertTrue(any('容量暂不可确认' in message for message in operations.operational_alerts(result)))
        self.media.rename(self.root/'removed-media')
        self.assertFalse(self.read(1001)['stale_audio']['complete'])

    def test_failed_first_scan_is_not_retried_on_every_status_request(self):
        with (patch.object(operations,'_cache_size',return_value=(0,1)),
              patch.object(operations,'media_cleanup',wraps=operations.media_cleanup) as scan):
            self.read(1000)
            self.read(1010)
            self.read(1050)
            self.assertEqual(scan.call_count,1)
            self.read(1121)
            self.assertEqual(scan.call_count,2)

    def test_concurrent_status_requests_share_a_single_scan(self):
        with (patch.object(phone.time,'monotonic',return_value=1000),
              patch.object(operations,'media_cleanup',wraps=operations.media_cleanup) as scan):
            with ThreadPoolExecutor(max_workers=6) as pool:
                results=list(pool.map(lambda _:self.core._metrics(),range(6)))
        self.assertEqual(scan.call_count,1)
        self.assertTrue(all(row['stale_audio']==results[0]['stale_audio'] for row in results))

    def test_optional_summary_skips_scan_and_default_call_stays_fresh(self):
        first=operations.status_snapshot(self.config)['stale_audio']
        with patch.object(operations,'media_cleanup',side_effect=AssertionError('cached status must not scan')):
            reused=operations.status_snapshot(self.config,media_summary=first)
        self.assertEqual(reused['stale_audio'],first)
        with patch.object(operations,'media_cleanup',wraps=operations.media_cleanup) as scan:
            operations.status_snapshot(self.config)
            operations.status_snapshot(self.config)
        self.assertEqual(scan.call_count,2)

    def test_existing_custom_snapshot_callback_keeps_its_single_argument(self):
        calls=[]
        def snapshot(config):
            calls.append(config)
            return {'updated':'synthetic','stale_audio':{'cache_bytes':7}}
        core=phone.ControlCore(self.root,self.root/'phone',snapshot_fn=snapshot)
        with patch.object(phone.time,'monotonic',return_value=1000):first=core._metrics()
        with patch.object(phone.time,'monotonic',return_value=1050):second=core._metrics()
        self.assertIs(first,second)
        self.assertEqual(len(calls),1)
        self.assertEqual(second['stale_audio'],{'cache_bytes':7})

    def test_delete_always_scans_current_files_after_cached_status(self):
        self.read(1000)
        wav=self.video/'audio.wav';wav.write_bytes(b'generated audio')
        old=(datetime.now()-timedelta(days=10)).timestamp()
        os.utime(wav,(old,old))
        with patch.object(operations,'_cache_size',wraps=operations._cache_size) as scan:
            result=operations.media_cleanup(self.media,delete=True)
        self.assertTrue(scan.called)
        self.assertEqual(result['deleted_files'],1)
        self.assertFalse(wav.exists())
        self.assertTrue((self.video/'frame.jpg').exists())


if __name__=='__main__':unittest.main()
