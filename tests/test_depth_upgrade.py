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
        self.item = VideoItem('BV1TEST00011', 1, '门边的纸花', tags=['手书'], duration=202)
        self.a = MediaAnalysis(self.item.bvid, self.item.title,
            image_paths=[f'frames/frame_{i:03d}.jpg' for i in range(20)],
            described_frames=18, vision_text=_SCENES)

    def limit(self):
        return video_quality.evidence(self.item, self.a).limit

    def test_motion_without_transcript(self):
        self.assertEqual(self.limit(), 650)
        self.assertEqual(video_quality.evidence(self.item, self.a, 220).limit, 220)
        self.a.described_frames = 1
        self.assertEqual(self.limit(), 0)
        self.a.described_frames = 18
        self.item.duration = 12
        self.assertEqual(self.limit(), 150)
        self.item.duration = 202
        self.item.title = '玩梗整活'
        self.assertEqual(self.limit(), 550)

    def test_static_uncertain_or_repeated(self):
        for source in ('一把小红伞，紫色纸花。'*20, _SCENES.split('。')[0]+'。',
                       '。'.join('可能'+s for s in _SCENES.split('。')),
                       '小猫抬头看着靠近的红伞，爪子还留在原处。'*30):
            self.a.vision_text = source
            self.a.music_identify_text = '已识别到曲目'
            self.assertEqual(self.limit(), 150)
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
        self.a.vision_text = _SCENES.split('。')[0]+'。'
        self.item.duration = 100
        self.assertEqual(self.limit(), 150)
        self.a.premium_vision_text = self.a.vision_text
        self.assertEqual(scene_checks.visual_depth(self.a), (1, 1))
        self.assertEqual(self.limit(), 150)
        self.a.premium_vision_text = '一个少年推开铁窗，远处全是白云。'
        self.assertEqual(scene_checks.visual_depth(self.a)[1], 0)
        self.assertEqual(self.limit(), 150)
        self.a.subtitle_text = _SCENES
        self.assertEqual(self.limit(), 650)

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
        self.item.duration = 85
        self.item.tags = []
        self.assertEqual(self.limit(), 550)
        self.assertTrue(400 <= len(_LONG) <= 550, len(_LONG))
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
            self.assertIn('500～550', prompt)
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

    async def test_long_material_preserves_comment_task_after_budgeting(self):
        from bili_social_bot.ai import _budget_chat_messages, VIDEO_EVIDENCE_BOUNDARY, CHAT_INPUT_BUDGET_CHARS
        ai = SimpleNamespace(available=lambda: True, premium_text_model='offline',
                             chat=AsyncMock(return_value='{}'), chat_for_step=AsyncMock(return_value=''))
        options = dict(persona_prompt='设定'*4000, knowledge_text='知识'*1600)
        material = _SCENES * 100
        await AIClient.analyze_video_text(ai, '视频', material, want_summary=True,
                                          want_comment=True, comment_max_len=700, **options)
        await AIClient.generate_comment(ai, '视频', material, style='请重写', max_len=700, **options)
        for call, field in ((ai.chat, '只输出JSON'), (ai.chat_for_step, '请重写')):
            messages = call.await_args.args[0]
            messages[0]['content'] = VIDEO_EVIDENCE_BOUNDARY + '\n' + messages[0]['content']
            result = _budget_chat_messages(messages)
            self.assertLessEqual(sum(len(x['content']) for x in result), CHAT_INPUT_BUDGET_CHARS)
            self.assertTrue(result[0]['content'].startswith(VIDEO_EVIDENCE_BOUNDARY))
            self.assertIn(_SCENES, result[-1]['content'])
            self.assertIn('650～700字', result[-1]['content'])
            self.assertIn(field, result[-1]['content'])

    def test_classic_ranges_and_requested_override(self):
        cases = [
            ('简单玩梗', 15, 70, 150), ('游戏实况', 30, 70, 150),
            ('普通日常', 180, 500, 550), ('钢琴演奏', 120, 500, 550),
            ('绘画过程', 140, 600, 650), ('普通MMD', 112, 600, 650),
            ('原创手书', 75, 600, 650), ('小动画', 68, 600, 650),
            ('剧情向MMD', 72, 600, 650), ('技术展示', 220, 600, 650),
            ('游戏实况', 240, 650, 700), ('STG', 310, 650, 700),
            ('日常', 479, 500, 550), ('日常', 480, 600, 650),
            ('剧情', 1199, 600, 650), ('剧情', 1200, 650, 700),
        ]
        self.item.tags = []
        for title, seconds, start, ceiling in cases:
            with self.subTest(title=title, seconds=seconds):
                self.item.title, self.item.duration = title, seconds
                self.assertEqual(self.limit(), ceiling)
                hint = _comment_length_guidance(ceiling)
                self.assertIn(f'{start}～{ceiling}字', hint)
                self.assertEqual('完整长评' in hint, ceiling >= 550)
                self.assertEqual(video_quality.evidence(self.item, self.a, 90).limit, 90)
        self.assertEqual(video_quality.evidence(self.item, self.a, 260).limit, 260)
        self.assertNotIn('700', _comment_length_guidance(260))

    def test_body_floor_excludes_decoration_and_applies_after_cleaning(self):
        self.assertEqual(video_quality.minimum_body_length(260), 0)
        self.assertEqual(video_quality.minimum_body_length(150), 0)
        for cap, minimum in ((550, 357), (650, 422), (700, 455)):
            with self.subTest(cap=cap):
                full = (_LONG + _LONG)[:minimum]
                short = full[:-1] + ' [妙啊]\n[喜欢]'
                self.assertTrue(_comment_quality(full, self.a, cap))
                self.assertEqual(video_quality.body_length(short), minimum-1)
                self.assertFalse(_comment_quality(short, self.a, cap))
        self.a.comment_draft = _LONG[:_LONG.index('。')+1]
        self.assertTrue(video_quality.clean_draft(self.a.comment_draft, self.a,
                                                 video_quality.evidence(self.item, self.a)))
        bot = SocialBot.__new__(SocialBot)
        self.assertEqual(bot._render_comment_text(self.item, {'comment_strategy':'ai'}, [], self.a), '')

    def test_long_duration_and_duplicates_do_not_create_richness(self):
        self.item.title, self.item.duration = '游戏实况', 1800
        self.a.music_identify_text = '只有一首曲目'
        self.a.vision_text = '窗前的女孩拿起一把红色的小伞，伞柄上挂着一枝纸花。' * 30
        self.a.audio_text = self.a.subtitle_text = '不断重复同一句话。' * 250
        self.assertEqual(self.limit(), 150)
        self.a.described_frames = 2
        self.assertLessEqual(self.limit(), 150)
        self.a.image_paths = ['cover.jpg']
        self.a.audio_text = self.a.subtitle_text = ''
        self.assertEqual(self.limit(), 0)

    def test_cache_keys_depend_on_comment_tags_only_when_used(self):
        from bili_social_bot.media import _analysis_cache_key
        def key(tags, comment=True):
            self.item.tags = tags
            return _analysis_cache_key(self.item, {'generate_comment':comment}, 'local', 'local')
        self.assertEqual(key(['绘画','日常']), key(['日常','绘画','绘画']))
        self.assertNotEqual(key(['绘画']), key(['手书']))
        self.assertEqual(key(['绘画'],False), key(['手书'],False))

    async def test_rich_media_to_text_transport_and_final_checks(self):
        from bili_social_bot.media import MediaAnalyzer
        self.item.duration = 1200
        draft = _LONG + (
            '还有个小地方，台阶角落本来就窄，伞沿挪过去，猫就有了个显眼的红屋顶。'
            '假如能钻到那么低的伞底下，我还想从小猫的位置往外瞧瞧，看看先瞧见的是门，还是那只搭在伞柄上的手。'
            '我猜自己也会跟它一样，遇上那枝在爪子旁边的纸花，先伸手去碰一碰。'
            '至于要不要把纸花还给挂伞的人嘛，抱得这么紧，还是让小猫自己决定吧。'
        )
        self.assertTrue(550 <= len(draft) <= 700, len(draft))

        async def observations(item, cfg, analysis, **kwargs):
            analysis.vision_text = _SCENES
            analysis.image_paths = self.a.image_paths
            analysis.described_frames = 18

        with tempfile.TemporaryDirectory() as cache:
            cfg = dict(enabled=True, cache_dir=cache, generate_comment=True, summarize=False,
                       generate_share_reason=False, use_subtitles=False, use_ai_conclusion=False,
                       analyze_images=False, analyze_cover=False, use_page_first_frames=False,
                       use_video_tags_for_character_recognition=False, transcribe_audio=False,
                       extract_keyframes=False, premium_vision_for_comment=False, screen_ocr=False,
                       analysis_cache_enabled=False, character_vote_enabled=False, comment_max_length=700)
            ai = SimpleNamespace(available=lambda: True, model='offline', vision_model='offline',
                                 premium_text_model='offline',
                                 chat=AsyncMock(return_value=json.dumps({'comment':draft})),
                                 chat_for_step=AsyncMock(return_value=draft))
            ai.analyze_video_text = AIClient.analyze_video_text.__get__(ai)
            ai.generate_comment = AIClient.generate_comment.__get__(ai)
            analyzer = MediaAnalyzer(cfg,ai)
            analyzer._try_music_fingerprint = AsyncMock()
            analyzer._run_character_premium_verify = observations
            for combined, transport in ((True,ai.chat),(False,ai.chat_for_step)):
                rule = {'media_understanding':{'combine_ai_tasks':combined}, '_short_rhythm':True}
                a = await analyzer.analyze(SimpleNamespace(), self.item, rule)
                self.assertEqual(a.comment_limit, 700)
                self.assertEqual(a.comment_draft, draft)
                transport.assert_awaited_once()
                self.assertGreaterEqual(transport.await_args.kwargs['max_tokens'], 2000)
                prompt = transport.await_args.args[0][-1]['content']
                self.assertIn('650～700字', prompt)
                self.assertNotIn('直接接一句', prompt)
                text = SocialBot.__new__(SocialBot)._render_comment_text(
                    self.item, {'comment_strategy':'ai'}, [], a)
                self.assertEqual(text, draft)
                self.assertTrue(validate_comment(text, [], matched_details=video_quality.detail_hits(text,a))[0])
                self.assertTrue(video_quality.supported(text,a,video_quality.evidence(self.item,a,700)))
            ai.chat.assert_awaited_once()
            ai.chat_for_step.assert_awaited_once()

            # A grounded but short draft can use the one existing rewrite.
            short = _LONG[:_LONG.index('。')+1]
            ai.chat.return_value = json.dumps({'comment':short})
            for retry, expected in ((draft, draft), (short, '')):
                ai.chat.reset_mock()
                ai.chat_for_step.reset_mock()
                ai.chat_for_step.return_value = retry
                rule = {'media_understanding':{'combine_ai_tasks':True}}
                result = await analyzer.analyze(SimpleNamespace(), self.item, rule)
                ai.chat.assert_awaited_once()
                ai.chat_for_step.assert_awaited_once()
                prompt = ai.chat_for_step.await_args.args[0][-1]['content']
                self.assertIn('最低455字', prompt)
                self.assertEqual(result.comment_draft, expected)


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
            self.assertEqual(report['by_limit'], {500:1})
            self.assertEqual(report['over_500'], 0)
            self.assertEqual(report['direct_feedback'], {'corrected':1})
            self.assertEqual(report['mean_draft'], 407)
            for term in ['原始', 'private-', 'test-video', 'test-identifier']:
                self.assertNotIn(term.encode(), path.read_bytes())
            extra = dict(post, result={'rpid':42}, comment_chars=560, comment_limit=700)
            comment_review.update(path, [extra, extra], now=now)
            updated = comment_review.report(path, now=now)
            self.assertEqual(updated['by_limit'], {500:1, 700:1})
            self.assertEqual(updated['over_500'], 1)
            later = now + timedelta(days=90)
            comment_review.update(path, [post], replies, now=later)
            self.assertFalse(comment_review.report(path, 90, now=later)['events'])
