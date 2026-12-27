"""Offline tests for identity review, bounded local inference and correction isolation."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bili_social_bot import role_review as rr
from bili_social_bot import character_samples as samples


def record(*names, count=5):
    return dict(local_frames=[
        dict(image=f'frames/frame_{i:03d}.jpg', candidates=[
            dict(name=n, score=.98, reason='counted_primary' if not rank else 'secondary_candidate')
            for rank, n in enumerate(names)])
        for i in range(count)], visual_frames=[dict(roles=[])])


class RoleReview(unittest.TestCase):
    def check(self, e, tags='', text='', confirmed=(), verified=''):
        return rr.review(list(confirmed), e, '标签：' + tags, text, verified, {})

    def test_pair_requires_both_roles(self):
        self.assertEqual(self.check(record(rr.RENKO), '秘封组'), [])
        self.assertEqual(self.check(record(rr.RENKO, rr.MERRY), '秘封组'), [rr.RENKO, rr.MERRY])
        missing = record(rr.RENKO, rr.MERRY)
        missing['local_frames'] *= 2
        for f in missing['local_frames']:
            f['image'] = 'frames/frame_001.jpg'
        self.assertEqual(self.check(missing, '秘封组'), [])

    def test_never_multiply_same_view(self):
        self.assertEqual(self.check(record(rr.REIMU, rr.MARISA, count=2), '灵魔'), [])
        self.assertEqual(self.check(record(rr.MARISA), '雾雨魔理沙', verified=rr.REIMU), [])
        ev = record(rr.KOISHI)
        for f in ev['local_frames']:
            f['image'] = 'cover.jpg'
        self.assertEqual(self.check(ev, rr.KOISHI), [])

    def test_alias_and_visible_cues(self):
        self.assertEqual(self.check(record('克劳恩皮丝'), '小皮'), ['克劳恩皮丝'])
        self.assertEqual(self.check(record(rr.MARISA), text='金色长发，头戴黑色魔女帽，骑着扫帚。'), [rr.MARISA])
        self.assertEqual(self.check(record(rr.MARISA), text='没有金色长发和扫帚。'), [])
        self.assertEqual(self.check(record(rr.MARISA), text='【候选】金发，扫帚。'), [])

    def test_sibling_conflict(self):
        ev = record(rr.KOISHI)
        ev['visual_frames'][0]['roles'] = [dict(name=rr.SATORI, confidence='高')]
        self.assertEqual(self.check(ev, rr.KOISHI), [])
        self.assertEqual(self.check(record(rr.KOISHI, rr.SATORI), '古明地姐妹'), [rr.KOISHI, rr.SATORI])

    def test_supported_secondary_and_no_guessing(self):
        rabbit = '铃仙·优昙华院·因幡'
        self.assertEqual(self.check(record(rabbit, '纯狐', count=4), '纯狐', confirmed=[rabbit]),
                         [rabbit, '纯狐'])
        self.assertEqual(self.check(record(rabbit), '纯狐', confirmed=[rabbit]), [rabbit])

    def test_partner_disambiguation_preserves_repeated_conflict(self):
        rabbit = '铃仙·优昙华院·因幡'
        ev = record(rabbit, '纯狐', count=4)
        ev['visual_frames'] = [dict(roles=[dict(name='爱丽丝·玛格特洛依德', confidence='高')])]
        self.assertEqual(self.check(ev, '纯狐', confirmed=[rabbit]), [rabbit, '纯狐'])
        ev['visual_frames'] *= 2
        self.assertEqual(self.check(ev, '纯狐', confirmed=[rabbit]), [rabbit])

    def test_in_memory_budget_and_game_guard(self):
        from PIL import Image, ImageDraw
        calls = []

        class Predictor:
            def predict(self, stream, topk):
                with Image.open(stream) as im:
                    calls.append(im.size)
                return [('灵梦', .98)]

        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / 'frames'
            folder.mkdir()
            p = folder / 'frame_020.jpg'
            image = Image.new('RGB', (420, 240))
            ImageDraw.Draw(image).rectangle((40, 30, 260, 200), fill='white')
            image.save(p)
            args = ([p], record(rr.REIMU), Predictor(), {'灵梦': rr.REIMU}, .6)
            self.assertFalse(rr.supplement(*args, lambda: True))
            self.assertFalse(calls)
            result = rr.supplement(*args, lambda: False)
            self.assertTrue(2 <= len(result) <= 3)
            self.assertIsNone(result[0]['box'])
            self.assertLess(calls[-1][0], calls[0][0])
            self.assertEqual(list(folder.iterdir()), [p])

    def test_isolated_correction_queue(self):
        from PIL import Image, ImageDraw
        with tempfile.TemporaryDirectory() as temp, patch('bili_social_bot.utils.project_root', return_value=Path(temp)):
            vid = 'BVabcdefghij'
            folder = Path(temp) / 'data' / 'media' / vid
            (folder / 'frames').mkdir(parents=True)
            ev = record(rr.SATORI, count=2)
            for i, f in enumerate(ev['local_frames']):
                path = folder / f['image']
                f['image'] = str(path)
                img = Image.new('L', (64, 64))
                ImageDraw.Draw(img).rectangle((12 + i*18, 8, 25 + i*18, 49), fill=255)
                img.save(path)
            payload = dict(analysis=dict(bvid=vid, role_identity=dict(confirmed=[rr.KOISHI], evidence=ev)))
            (folder / 'analysis_a.json').write_text(json.dumps(payload), encoding='utf-8')
            args = (vid, rr.SATORI, rr.KOISHI, {rr.SATORI: [], rr.KOISHI: []})
            self.assertTrue(samples.queue_correction(*args))
            self.assertFalse(samples.queue_correction(*args))
            self.assertFalse(samples.queue_correction('../unsafe', *args[1:]))
            self.assertFalse((Path(temp) / 'data/character_correction_samples.json').exists())
            queue = json.loads((Path(temp) / 'data/role_review_pending.json').read_bytes())['entries']
            self.assertEqual(len(queue), 1)
            self.assertEqual(set(queue[0]), {'video_id', 'correct', 'wrong', 'samples'})
