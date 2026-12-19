"""Offline fixtures. No outbound model calls or platform operations."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from bili_social_bot import comment_review, scene_checks, video_insight, video_quality
from bili_social_bot.ai import AIClient, _comment_length_guidance, _comment_text
from bili_social_bot.bili_client import VideoItem
from bili_social_bot.bot import SocialBot
from bili_social_bot.media import MediaAnalysis, _comment_quality, _compact_evidence
from bili_social_bot.safety import validate_comment


_SCENES = (
    '窗前的女孩拿起一把红色的小伞，伞柄上挂着一枝纸花。'
    '女孩推开木门，门外有一只缩在台阶角落的小猫。'
    '小猫抬头看着靠近的红伞，爪子还留在原处。'
    '女孩弯腰把伞往台阶边放，纸花落在小猫身旁。'
    '小猫伸出爪子碰到纸花，女孩的手还搭在伞柄上。'
    '木门合上，红伞下的小猫抱住了纸花。'
)

# Fixed input to exercise the entire draft path, not a model-quality sample.
_LONG = (
    '伞柄上挂着的那枝纸花，恋恋本来还在想，下雨天带纸做的花出门，万一淋湿了多可惜。'
    '等木门推开，台阶角落里缩着一只小猫，我才开始担心伞底下的位置够不够。'
    '红伞那么显眼，可小猫只是抬头看它，爪子还留在原处。'
    '要是换我蹲在那儿，大概也得先看看这个红乎乎的大东西准备往哪儿落，才肯往前挪。'
    '我最喜欢的是女孩弯腰把伞往台阶边放的地方，伞柄往下一低，纸花正好挨到小猫身边。'
    '伸出去碰纸花的那只爪子和还搭在伞柄上的手，隔着这么点距离，怎么看都像偷偷打了个招呼。'
    '明明隔在中间的只是个小挂件，偏偏我特别想知道，要是纸花再挂高一点，小猫还会不会伸爪子。'
    '木门合上的时候，看见它在红伞底下抱着纸花，我连那点担心都忘了。'
    '那枝花还真给自己找了个好位置，伞能遮住的地方刚好也能把它藏好。'
    '其实只留一把伞和一只猫，我也会觉得很暖和，可多出来这么一枝纸花，我就舍不得把目光从那只小爪子上挪开了。'
    '现在要我给这把伞挑个挂件，我大概还会挑纸做的花，连颜色都想让小猫自己挑。'
)


class DepthTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.item = VideoItem('BV1TEST00011', 1, '门边的纸花', duration=202)
        self.a = MediaAnalysis(self.item.bvid, self.item.title,
            image_paths=[f'frames/frame_{i:03d}.jpg' for i in range(20)],
            described_frames=18, vision_text=_SCENES)

    def limit(self):
        return video_quality.evidence(self.item, self.a).limit

    def test_motion_without_transcript(self):
        self.assertEqual(self.limit(), 500)
        self.assertEqual(video_quality.evidence(self.item, self.a, 220).limit, 220)
        self.a.described_frames = 1
        self.assertEqual(self.limit(), 0)
        self.a.described_frames = 18
        self.item.duration = 12
        self.assertEqual(self.limit(), 80)
        self.item.duration = 202
        self.item.title = '玩梗整活'
        self.assertEqual(self.limit(), 120)

    def test_static_uncertain_or_repeated(self):
        for source in ('一把小红伞，紫色纸花。'*20, _SCENES.split('。')[0]+'。',
                       '。'.join('可能'+s for s in _SCENES.split('。')),
                       '小猫抬头看着靠近的红伞，爪子还留在原处。'*30):
            self.a.vision_text = source
            self.a.music_identify_text = '已识别到曲目'
            self.assertEqual(self.limit(), 180)
        self.a.vision_text = _SCENES
        self.assertFalse(video_quality.supported('我听见钢琴声了。', self.a,
            video_quality.evidence(self.item, self.a)))

    def test_non_names_still_require_same_clause(self):
        check = lambda text: scene_checks.visual_issue(text, self.a)
        self.assertFalse(check('等木门推开，台阶上有猫。'))
        self.assertTrue(check('等铁门推开，台阶上有猫。'))
        self.assertTrue(check('小红推开木门，台阶上有猫。'))
        self.assertFalse(check('看见它在红伞底下抱着纸花。'))
        self.assertTrue(check('看见它在红伞底下抱着纸船。'))
        self.assertTrue(check('看见小红在红伞底下抱着纸花。'))
        self.a.vision_text = '伞下的小猫抱住了纸花，另一边有红伞。'
        self.assertTrue(check('看见它在红伞底下抱着纸花。'))

    def test_independent_sampling(self):
        self.a.vision_text = '。'.join(_SCENES.split('。')[:3])+'。'
        self.item.duration = 100
        self.assertEqual(self.limit(), 350)
        self.a.premium_vision_text = self.a.vision_text
        self.assertEqual(self.limit(), 500)
        self.a.premium_vision_text = '一个少年推开铁窗，远处全是白云。'
        self.assertEqual(self.limit(), 350)

    def test_short_speech_requires_both_sources(self):
        a = self.a
        a.screen_lines = {'a':'你在哪儿？\n你在哪儿', 'b':'别的文字'}
        self.assertFalse(video_insight.corroborated_speech('你在哪儿', a))
        a.screen_lines['b'] = '你在哪儿'
        self.assertEqual(video_insight.corroborated_speech('你在哪儿', a), '你在哪儿')
        self.assertNotIn('你在哪儿', _compact_evidence(a))
        for bad in ('', '哒哒哒哒', '感谢观看', '你在哪', a.title):
            a.screen_lines = {'a':bad, 'b':bad}
            self.assertFalse(video_insight.corroborated_speech(bad, a))
        a.music_identify_text = '曲名'
        a.screen_lines = {'a':'你在哪儿', 'b':'你在哪儿'}
        self.assertFalse(video_insight.corroborated_speech('你在哪儿', a))

    def test_complete_sentences_and_optional_short(self):
        first = '这把红伞挂的纸花真好玩。'
        self.assertEqual(_comment_text(first+'墙上写着“慢点！别着急”。', len(first)+9), first)
        self.assertEqual(_comment_text(first, 4), '')
        self.assertEqual(_comment_text(first, 500), first)
        self.assertNotIn('400', _comment_length_guidance(120))
        self.assertIn('210～315', _comment_length_guidance(350))

    async def test_rich_comment_survives_generation_and_validation(self):
        self.assertTrue(400 <= len(_LONG) <= 500, len(_LONG))
        client = SimpleNamespace(available=lambda: True, premium_text_model='offline',
            chat=AsyncMock(return_value=json.dumps({'comment':_LONG})),
            chat_for_step=AsyncMock(return_value=_LONG))
        limit = self.limit()
        a = self.a
        result = await AIClient.analyze_video_text(client, a.title, _SCENES,
            want_summary=False, want_comment=True, comment_max_len=limit)
        self.assertEqual(result['comment'], _LONG)
        self.assertEqual(await AIClient.generate_comment(client, a.title, _SCENES, max_len=limit), _LONG)
        for mock in (client.chat, client.chat_for_step):
            mock.assert_awaited_once()
            prompt = mock.await_args.args[0][-1]['content']
            self.assertIn('400～500', prompt)
            self.assertNotIn('能用一句说清就停', prompt)
        ev = video_quality.evidence(self.item, a)
        a.comment_draft = video_quality.prepare_draft(_LONG, a, ev, self.item, ())
        self.assertEqual(a.comment_draft, _LONG)
        self.assertTrue(_comment_quality(a.comment_draft, a, limit))
        text = SocialBot.__new__(SocialBot)._render_comment_text(
            self.item, {'comment_strategy':'ai'}, [], a)
        self.assertEqual(text, _LONG)
        self.assertTrue(validate_comment(text, [], matched_details=video_quality.detail_hits(text,a))[0])
        self.assertTrue(video_quality.supported(text,a,ev))


class ReviewTests(unittest.TestCase):
    def test_dedup_identity_feedback_and_expiry(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'review.sqlite3'
            now = datetime(2026,1,1,16)
            post = dict(time=now.isoformat(), action='comment_sent', bvid='test-video',
                        result={'rpid_str':'test-identifier'}, text='原始发送正文',
                        comment_chars=422, draft_chars=407, comment_limit=500, detail_hits=3,
                        comment_signature={'start':'private-string'})
            answer = dict(time=now.isoformat(), action='comment_auto_reply', bvid=post['bvid'],
                          parent_id='test-identifier', incoming_signal='corrected',
                          incoming='原始收到正文', uid='private-identity')
            replies = [answer, dict(answer, parent_id='other'), dict(answer,bvid='other'),
                       dict(answer,incoming_signal='other'),dict(answer,action='dm_reply')]
            for _ in range(2):
                comment_review.update(path, [post, post, dict(post, action='comment_blocked')],
                                      replies, now=now)
            report = comment_review.report(path, now=now)
            self.assertEqual(report['events'], {'sent':1, 'blocked':1})
            self.assertEqual(report['long_400_500'], 1)
            self.assertEqual(report['direct_feedback'], {'corrected':1})
            self.assertEqual(report['mean_draft'], 407)
            for term in ['原始', 'private-', 'test-video', 'test-identifier']:
                self.assertNotIn(term.encode(), path.read_bytes())
            later = now + timedelta(days=90)
            comment_review.update(path, [post], replies, now=later)
            self.assertFalse(comment_review.report(path, 90, now=later)['events'])
