"""Exercise the maintenance policy only inside disposable app trees."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch, Mock
from types import SimpleNamespace

from bili_social_bot import media_retention as retention, media_work


class ExpiryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        for module in (retention, 'bili_social_bot.utils'):
            scope = (patch.object(module, 'project_root', return_value=self.root)
                     if module is retention else patch(module+'.project_root', return_value=self.root))
            scope.start()
            self.addCleanup(scope.stop)
        self.base = self.root / 'data' / 'media'
        self.bv = 'BV1TEST00011'
        self.folder = self.base / self.bv
        (self.folder / 'frames').mkdir(parents=True)
        self.frame = self.folder / 'frames' / 'frame_001.jpg'
        self.frame.write_bytes(b'\xff\xd8\xff' + b'dummy image content')
        key = 'a' * 64
        self.receipt = self.folder / ('analysis_' + key[:16] + '.json')
        self.data = dict(cache_key=key, analysis=dict(bvid=self.bv,
            image_paths=[str(self.frame.relative_to(self.root))]))
        self.receipt.write_text(json.dumps(self.data), encoding='utf8')
        self.future = time.time() + 8 * 86400

    def sweep(self, *, cfg=None, delete=True, **kwargs):
        with patch.object(retention.time, 'time', return_value=self.future):
            return retention.prune_media(cfg or {}, delete=delete, **kwargs)

    @unittest.skipUnless(os.name == 'nt', 'Windows file handle')
    def test_approved_only_and_idempotent(self):
        others = [self.folder / 'video.mp4', self.folder / 'something.mp4',
                  self.frame.with_name('frame_002.jpg'), self.folder / 'cover.jpg']
        for path in others:
            path.write_bytes(b'\xff\xd8\xfftest')
        self.assertEqual(self.sweep(delete=False)['files'], 1)
        self.assertTrue(self.frame.exists())
        self.assertEqual(self.sweep()['deleted_files'], 1)
        self.assertFalse(self.frame.exists())
        self.assertTrue(all(p.exists() for p in others+[self.receipt]))
        self.assertEqual(self.sweep()['deleted_files'], 0)

    def test_recent_access_other_frame_and_retention(self):
        self.assertEqual(retention.prune_media({}, delete=True)['files'], 0)
        self.assertEqual(self.sweep(cfg={'media_understanding':{'analysis_cache_ttl_hours':240}})['files'], 0)
        when = self.future - 6 * 86400
        os.utime(self.frame, (when, self.frame.stat().st_mtime))
        self.assertEqual(self.sweep()['files'], 0)
        self.assertTrue(self.frame.exists())

    def test_corrupt_or_different_video_and_custom_path(self):
        self.assertEqual(self.sweep(cfg={'media_understanding':{'cache_dir':str(self.root)}})['files'], 0)
        self.data['analysis']['bvid'] = 'BV1TEST00012'
        self.receipt.write_text(json.dumps(self.data), encoding='utf8')
        self.assertEqual(self.sweep()['files'], 0)
        self.receipt.write_bytes(b'{')
        self.assertGreater(self.sweep()['errors'], 0)
        self.assertTrue(self.frame.exists())

    def test_inflight_corrections_and_game(self):
        for filename, value in (
            ('state.json', {'commenting_videos':{self.bv:'reserved'}}),
            ('chat_state.json', {'comment_quality_retries':[self.bv]}),
            ('character_correction_samples.json', {'entries':[{'video_id':self.bv}]}),
            ('at_video_tasks.json', {'jobs':{'one':{'bvid':self.bv}}}),
            ('bilidown_owned_files.json', {'files':{'x':{'bvid':self.bv}}}),
        ):
            path = self.root / 'data' / filename
            path.write_text(json.dumps(value), encoding='utf8')
            self.assertEqual(self.sweep()['files'], 0, filename)
            path.unlink()
        self.assertTrue(self.sweep(busy=lambda:True)['paused'])
        self.assertTrue(self.frame.exists())

    def test_use_marker_covers_json_only_hits(self):
        with media_work.analysis_job(self.base, self.bv):
            stamp = self.folder / '.media-use'
            self.assertTrue(stamp.exists())
            os.utime(stamp, (1, 1))
        self.assertGreater(stamp.stat().st_mtime, 1)
        os.utime(stamp,(self.future, self.future))
        self.assertEqual(self.sweep()['files'], 0)

    def test_download_requires_timed_task_and_frame_receipts(self):
        video = self.folder / 'video.mp4'
        video.write_bytes(b'0000ftypmp42')
        # A JSON reference alone never authorizes a source download.
        self.data['analysis']['image_paths'].append(str(video))
        self.receipt.write_text(json.dumps(self.data), encoding='utf8')
        self.assertEqual(self.sweep(delete=False)['files'], 1)
        timestamp = time.strftime('%Y-%m-%dT%H:%M:%S')
        log = self.root / 'logs' / 'supervised_run.log'
        log.parent.mkdir()
        log.write_text(''.join(f'[{timestamp}] [INFO] {prefix}{self.bv}\n' for prefix
                       in ('自适应关键帧：','已获取 1 个分P首帧：','Bilidown下载失败 ','开始视觉分析：')),
                       encoding='utf8')
        self.assertEqual(self.sweep(delete=False)['files'], 2)
        self.assertTrue(video.exists())

    @unittest.skipUnless(os.name == 'nt', 'Windows file handle')
    def test_open_wrong_header_changed_and_hardlink_survive(self):
        info = self.frame.lstat()
        with self.frame.open('rb'):
            self.assertEqual(self.sweep()['deleted_files'], 0)
        self.frame.write_bytes(b'changed')
        self.assertFalse(retention._remove(self.frame, info, self.future))
        self.assertEqual(self.sweep()['deleted_files'], 0)
        self.frame.write_bytes(b'\xff\xd8\xfftest')
        copy = self.root / 'linked.jpg'
        os.link(self.frame, copy)
        self.assertEqual(self.sweep()['deleted_files'], 0)
        self.assertTrue(self.frame.exists() and copy.exists())

    def test_batch_boundary_and_scratch(self):
        self.assertTrue(self.sweep(limit=0)['paused'])
        self.assertTrue(self.frame.exists())
        (self.folder / '.analysis-active').mkdir()
        self.assertEqual(self.sweep()['files'], 0)
        self.assertTrue(self.frame.exists())

    def test_recent_log_hit_protects_old_media(self):
        log = self.root / 'logs' / 'supervised_run.log'
        log.parent.mkdir()
        timestamp = time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(self.future-120))
        log.write_text(f'[{timestamp}] [INFO] 命中媒体分析缓存：{self.bv}\n', encoding='utf8')
        self.assertEqual(self.sweep()['files'], 0)
        self.assertTrue(self.frame.exists())

    def test_redirected_subdirectory(self):
        outside = self.root / 'external'
        self.frame.parent.rename(outside)
        try:
            if os.name == 'nt':
                import _winapi
                _winapi.CreateJunction(str(outside), str(self.frame.parent))
            else:
                self.frame.parent.symlink_to(outside, target_is_directory=True)
        except (OSError, AttributeError):
            self.skipTest('Symbolic link unavailable')
        self.assertEqual(self.sweep()['files'], 0)
        self.assertTrue((outside / self.frame.name).exists())


class ScheduleTests(unittest.IsolatedAsyncioTestCase):
    async def test_daily_and_resume(self):
        from bili_social_bot.health import HealthMonitor
        job = HealthMonitor.__new__(HealthMonitor)
        job._media_day = ''
        job.config = SimpleNamespace(data={})
        job.log = Mock()
        result = dict(deleted_files=0, deleted_bytes=0, paused=False, errors=0, skipped=0)
        with patch('bili_social_bot.health.game_gate.busy', return_value=False), \
             patch.object(retention, 'prune_media', side_effect=[dict(result,paused=True), result]) as sweep:
            for _ in range(3):
                await job._expire_media()
            self.assertEqual(sweep.call_count, 2)
            self.assertTrue(sweep.call_args.kwargs['delete'])
