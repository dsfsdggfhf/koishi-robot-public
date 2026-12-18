"""Private catalog export uses only completed, evidence-backed invitations."""
import hashlib
import json
from unittest import TestCase

from tools.export_watched import catalog


class ExportWatchedTests(TestCase):
    def test_omit_private_fields_and_unverified_videos(self):
        bv = 'BV1TEST00011'
        source = dict(status='done', phase='reply_sent', created_at='2026-01-01T12:10:00',
                      bvid=bv, uid='12345', incoming='对话内容', nickname='某昵称',
                      video=dict(bvid=bv, title='山间小路', tags=['风景'], desc='简介内容'),
                      analysis=dict(bvid=bv, vision_text='一个画面', audio_text='两句台词'))
        index = catalog([source, source, dict(source, uid='22345')])
        self.assertEqual(index['videos'], {bv: dict(title='山间小路', tags=['风景'])})
        self.assertEqual(len(index['shared']), 2)
        for uid in ('12345', '22345'):
            key = hashlib.sha256((index['seed']+':'+uid).encode()).hexdigest()
            self.assertEqual(index['shared'][key], {bv:'2026-01-01'})
        for field in ('对话内容', '某昵称', '简介内容', '一个画面', '两句台词', '"12345"'):
            self.assertNotIn(field, json.dumps(index, ensure_ascii=False))
        invalid = [dict(source, **changes) for changes in (
            dict(status='unknown'), dict(phase='prepared'), dict(created_at='missing'),
            dict(analysis={'bvid':bv, 'summary':'只有摘要'}),
            dict(bvid='BV1TEST00022'),
            dict(video={'bvid':bv, 'title':'https://example.invalid'}),
        )]
        self.assertEqual(catalog(invalid)['videos'], {})
        self.assertEqual(catalog(invalid)['shared'], {})
