"""Synthetic tests for public replies and evidence-bounded video answers."""
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock

from bili_social_bot import answer_facts as facts
from bili_social_bot import video_quality as quality
from bili_social_bot.at_video import _actual_evidence
from bili_social_bot.chat_bot import InteractiveChatBot
from bili_social_bot.media import MediaAnalysis


class PublicChatTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.chat = InteractiveChatBot.__new__(InteractiveChatBot)
        self.chat.ai = SimpleNamespace(available=Mock(return_value=True), cheap_model='fake',
                                       premium_text_model='fake', chat_for_step=AsyncMock())
        self.chat.config = SimpleNamespace(data={})
        self.chat.persona_prompt = self.chat.knowledge_text = ''
        self.chat._knowledge_assist_context = AsyncMock(return_value='')
        self.chat.log = Mock()

    async def test_known_answers_dont_generate(self):
        for question, expected in (
                ('@恋恋 明天早上七点叫醒我', facts.REMINDER),
                ('我们认识多少天啦？', facts.STATS),
                ('明天会不会下雨？', facts.WEATHER),
                ('还记得我们昨天一起去海边吗？', facts.MEMORY)):
            self.assertEqual(await self.chat._generate_chat_reply(question, '评论', 120), expected)
        self.chat.ai.available.assert_not_called()

    async def test_no_unverified_text_in_public_reply(self):
        for draft, expected in (('我们已经聊过99次了。', facts.STATS),
                                ('我给你收藏好了。', facts.ACTION),
                                ('你上次说你喜欢滑雪。', facts.RECALL),
                                ('那几只小猫好奇地凑了过来。', '那几只小猫好奇地凑了过来。')):
            with self.subTest(draft=draft):
                self.chat.ai.chat_for_step.return_value = draft
                result = await self.chat._generate_chat_reply('你觉得怎么样？', '评论', 120, uid='12')
                self.assertEqual(result, expected)

    async def test_ocr_quote_can_still_be_read(self):
        self.chat.ai.chat_for_step.return_value = '闹钟设置好了。'
        reply = await self.chat._generate_chat_reply('抄一下这句话。', '读字', 120, visual_task='ocr')
        self.assertEqual(reply, '闹钟设置好了。')


class EvidenceTests(TestCase):
    def setUp(self):
        self.a = MediaAnalysis('BV1TEST00011', '换盆记录')
        self.a.subtitle_text = '小猫偷偷把花盆推到窗边，后来大家决定搬家。'
        self.a.vision_text = '绿色的杯子在桌上，小猫随后蹲到花盆旁边。'
        self.a.focus_seconds = 30
        self.a.focus_audio = '小猫偷偷把花盆推到窗边'
        self.a.focus_vision = '小猫在窗台上看花盆。'

    def test_generated_summary_is_not_observation(self):
        empty = MediaAnalysis('BV1TEST00011', '片名', summary='搬家', ai_conclusion_text='可能是去旅行')
        self.assertFalse(_actual_evidence(empty))
        self.assertTrue(_actual_evidence(self.a))
        self.assertTrue(quality.question_context('为什么她搬家了？', empty, 60)[1])
        self.assertTrue(quality.question_context('她到底说了什么？', empty, 60)[1])

    def test_reject_false_premise_and_invented_motive(self):
        self.assertTrue(quality.question_context('她为什么结婚了？', self.a, 60)[1])
        self.assertFalse(quality.question_context('她为什么搬家了？', self.a, 60)[1])
        bogus = '她是为了躲避追债才搬家的。'
        self.assertNotEqual(quality.check_answer('她为什么搬家了？', bogus, self.a), bogus)

    def test_cover_and_summary_do_not_prove_scene(self):
        self.a.image_paths = ['cover.jpg']
        self.a.subtitle_text = ''
        self.a.metadata_text = '标题：桌上有杯子\n简介：花盆搬家'
        for q in ('杯子是什么颜色？', '最后的结局呢？', '画面里她拿着什么？'):
            self.assertTrue(quality.question_context(q, self.a, 90)[1])
        self.assertFalse(quality.question_context('片子标题是什么意思？', self.a, 90)[1])
        reply = '镜头里的杯子是绿色。'
        self.assertNotEqual(quality.check_answer('你看见了什么？', reply, self.a), reply)

    def test_speech_alone_does_not_identify_speaker(self):
        q = '0:30这句话是谁说的？'
        self.assertTrue(quality.question_context(q, self.a, 90)[1])
        self.a.focus_audio = '小猫：今天搬家啦。'
        self.assertFalse(quality.question_context(q, self.a, 90)[1])
        self.assertEqual(quality.check_answer(q, '是小猫说的。', self.a), '是小猫说的。')

    def test_time_and_transcript_are_local_to_fragment(self):
        q = '0:30 她说了什么？'
        ok = '她说的是“小猫偷偷把花盆推到窗边”。'
        self.assertEqual(quality.check_answer(q, ok, self.a), ok)
        for bad in ('她说“小猫偷偷买了一盆花”。', '她说“后来大家决定搬家”。'):
            self.assertNotEqual(quality.check_answer(q, bad, self.a), bad)
        good = '小猫在看窗台上的花盆。'
        self.assertEqual(quality.check_answer('0:30 拍到了什么？', good, self.a), good)
        elsewhere = '绿色的杯子在桌上。'
        self.assertNotEqual(quality.check_answer('0:30 拍到了什么？', elsewhere, self.a), elsewhere)
        invented = '小猫正在喝牛奶。'
        self.assertNotEqual(quality.check_answer('0:30 拍到了什么？', invented, self.a), invented)
        self.assertTrue(quality.question_context('0:31 拍到了什么？', self.a, 60)[1])

    def test_credit_not_taken_from_title_or_uploader(self):
        self.a.metadata_text = '标题：原作是什么？\nUP主：小猫\n标签：来源\n简介：求出处？'
        self.assertTrue(quality.question_context('这段是什么番？', self.a, 60)[1])
        self.a.metadata_text = '标题：预告\nUP主：小猫\n简介：改编自《森林晚风》第三集'
        self.assertFalse(quality.question_context('这段出自哪里？', self.a, 60)[1])
        good = '这段改编自《森林晚风》第三集。'
        self.assertEqual(quality.check_answer('出自哪里？', good, self.a), good)
        for bad in ('改编自《森林晚风》第四集。', '改编自《森林风铃》第三集。', '原作者是小猫。',
                    '改编自《森林晚风》，作者是小猫。'):
            self.assertNotEqual(quality.check_answer('出自哪里？', bad, self.a), bad)

    def test_numeric_detail_cannot_match_part_of_a_number(self):
        self.a.vision_text = '桌上有11个花盆。'
        good = '桌上有11个花盆。'
        self.assertEqual(quality.check_answer('有几个花盆？', good, self.a), good)
        bad = '桌上有1个花盆。'
        self.assertNotEqual(quality.check_answer('有几个花盆？', bad, self.a), bad)

    def test_wrong_names_links_and_precise_numbers_are_not_published(self):
        self.a.role_identity = {'blocked_aliases': ['灵梦']}
        ev = quality.Evidence(4, 20, 160, False)
        for bad in ('灵梦在看花盆。', '小猫带了17个花盆。', '花盆在 https://example.invalid/b 。'):
            self.assertFalse(quality.supported(bad, self.a, ev))
        good = '小猫蹲在花盆旁边。'
        self.assertEqual(quality.clean_draft('灵梦在看花盆。' + good, self.a, ev), good)
