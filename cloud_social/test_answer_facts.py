"""Synthetic conversations only. No external API, delivery or personal records."""
import json
import unittest
from unittest.mock import AsyncMock, patch

from bili_social_bot import answer_facts as facts
from . import birthdays, preferences
from .ai import RelayAI
from .conversation import no_false_promises
from .store import Store


class AnswerFactsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = Store(':memory:')
        self.addCleanup(self.store.db.close)
        provider = dict(id='local', base_url='https://example.invalid', key_name='k', model='offline')
        self.ai = RelayAI(dict(providers=[provider], vision_provider=provider), {'k': 'mock'}, self.store)
        mock = patch('cloud_social.ai.relay_request', new_callable=AsyncMock)
        self.request = mock.start()
        self.addCleanup(mock.stop)

    async def ask(self, text, *, uid='11', flags=None, history=(), vision=False, draft=''):
        content = [{'type': 'text', 'text': text}] if vision else text
        messages = [*history, {'role': 'user', 'content': content}]
        self.request.return_value = (json.dumps({'choices': [{'message': {'content': draft}}]}), '200')
        return await self.ai.reply(uid, messages, flags or {}, vision=vision)

    async def test_missing_tools_do_not_call_a_model(self):
        for q, expected in (
                ('明早七点提醒我带伞', facts.REMINDER), ('我的闹钟设好了吗？', facts.REMINDER),
                ('过半小时叫醒我', facts.REMINDER), ('请提醒我一个小时后出门', facts.REMINDER),
                ('我们之前一起看过多少个视频？', facts.STATS), ('咱们认识几天了？', facts.STATS),
                ('明天早上会下雨吗？', facts.WEATHER), ('北京明天天气如何？', facts.WEATHER),
                ('你还记得我们昨天一起去游乐园吗？', facts.MEMORY),
                ('你能打开这个视频链接吗', facts.VIDEO), ('给我推荐几条视频链接', facts.LINK)):
            with self.subTest(q=q):
                self.assertEqual(await self.ask(q), (expected, None))
        self.request.assert_not_awaited()
        self.assertIsNone(self.store.get('relay_day_attempts'))
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0], 0)

    async def test_merged_turn_and_suffix(self):
        result, via = await self.ask('[微笑]', flags={'turn_text': '明天九点提醒我喝水\n[微笑]',
                                                       'sentence_suffix': True})
        self.assertIn('没设提醒', result)
        self.assertIn('喵', result)
        self.assertIsNone(via)
        self.request.assert_not_awaited()

    async def test_unsolicited_false_claim_is_replaced_without_retry(self):
        for draft, expected in (
                ('闹钟设好啦，明早七点准时叫你！', facts.REMINDER),
                ('好呀，明早七点我来叫你带伞！', facts.REMINDER),
                ('明早七点肯定会下雨。', facts.WEATHER),
                ('我们一起看过86个视频啦！', facts.STATS),
                ('我们已经认识了三个月啦！', facts.STATS),
                ('还记得上次我们一起坐摩天轮呀。', facts.MEMORY),
                ('我帮你点赞了。', facts.ACTION),
                ('地址是 https://example.invalid/a', facts.LINK),
                ('看这个 BV1abcdefgh9', facts.LINK)):
            with self.subTest(draft=draft):
                self.assertEqual(await self.ask('今天聊点什么呢？', draft=draft), (expected, 'local'))
        self.assertEqual(self.request.await_count, 9)
        self.assertFalse(self.store.get('ai_pause:local'))

    async def test_vision_uses_same_postcheck(self):
        result, _ = await self.ask('这张图里有什么？', vision=True, draft='明天早上我来提醒你。')
        self.assertEqual(result, facts.REMINDER)
        self.request.assert_awaited_once()

    async def test_no_video_evidence_in_text_chat(self):
        for q in ('0:30她说了什么？', '这个视频里的人是谁？', '第24秒发生了什么？'):
            self.assertEqual(await self.ask(q), (facts.VIDEO, None))
        self.request.assert_not_awaited()
        self.assertFalse(facts.direct_answer('这个视频标题是什么意思？', private=True))
        self.assertFalse(facts.direct_answer('明早8:00吃什么？', private=True))

    async def test_unverified_account_actions_and_personal_date(self):
        for draft in ('我已经把你拉黑了。', '我帮你一键三连啦！', '已替你转发。'):
            self.assertEqual(await self.ask('你在干嘛？', draft=draft), (facts.ACTION, 'local'))
        reply, _ = await self.ask('你记得吗？', draft='你的生日是8月12日。')
        self.assertNotIn('8月12日', reply)
        self.assertIn('查看生日', reply)

    async def test_generated_receipts_and_specific_stats_need_a_source(self):
        for draft, expected in (
                ('提醒设置成功了！', facts.REMINDER), ('你的闹钟已经安排妥当啦！', facts.REMINDER),
                ('我已将你的生日记在小本本上。', facts.SETTINGS), ('以后每天八点给你发早安哦。', facts.SETTINGS),
                ('我们是在2020年1月2日认识的。', facts.STATS), ('你是我的第88个粉丝。', facts.STATS),
                ('你昨天说你喜欢喝奶茶。', facts.RECALL)):
            with self.subTest(draft=draft):
                self.assertEqual(await self.ask('说来听听。', draft=draft), (expected, 'local'))

    async def test_recalls_use_user_turns_only(self):
        claim = '你上次说过你喜欢看海。'
        for role in ('user', 'assistant'):
            history = [{'role': role, 'content': '我喜欢看海。'}]
            reply, _ = await self.ask('今天聊什么？', history=history, draft=claim)
            self.assertEqual(reply, claim if role == 'user' else facts.RECALL)
        history = [{'role': 'user', 'content': '我喜欢看海。'}, {'role': 'user', 'content': '我不喜欢看海。'}]
        self.assertEqual(await self.ask('今天聊什么？', history=history, draft=claim), (facts.RECALL, 'local'))

    async def test_read_personal_data_from_database_and_isolate_accounts(self):
        self.assertTrue(preferences.command('记住：称呼=小橘', self.store, '11'))
        self.assertTrue(preferences.command('记住：兴趣=折纸', self.store, '11'))
        self.assertTrue(birthdays.command('我的生日是公历6月8日，请记住', self.store, '11'))
        for q, value in [('你还记得我叫什么名字吗', '小橘'), ('我的兴趣是什么？', '折纸'),
                         ('我生日是哪天？', '6月8日'), ('你记得我的生日吗？', '6月8日')]:
            self.assertIn(value, (await self.ask(q))[0])
            self.assertNotIn(value, (await self.ask(q, uid='12'))[0])
        self.assertTrue(preferences.command('删除记忆：称呼', self.store, '11'))
        self.assertNotIn('小橘', (await self.ask('我叫什么？'))[0])
        self.assertTrue(birthdays.command('取消生日祝福', self.store, '11'))
        self.assertIn('已关闭', (await self.ask('我的生日是几月几号？'))[0])
        self.request.assert_not_awaited()

    async def test_subscription_is_not_a_delivery_receipt(self):
        self.store.update_user('11', no_morning=True)
        self.assertIn('已停用', (await self.ask('我的早安关闭了吗？'))[0])
        self.assertIn('互关', (await self.ask('晚安还开着吗？'))[0])
        self.store.update_user('11', no_proactive=True)
        self.assertIn('已停用', (await self.ask('晚安还开着吗？'))[0])
        self.request.assert_not_awaited()

    def test_write_failure_cannot_create_confirmation(self):
        self.assertTrue(preferences.command('早晚安简短一点', self.store, '11'))
        with patch.object(self.store, 'delete_preference'):
            with self.assertRaisesRegex(RuntimeError, 'preference_not_deleted'):
                preferences.command('清空偏好', self.store, '11')
        with patch.object(self.store, 'set_birthday'):
            with self.assertRaisesRegex(RuntimeError, 'birthday_not_saved'):
                birthdays.command('我的生日是公历5月8日，请记住', self.store, '11')
        birthdays.command('我的生日是公历5月8日，请记住', self.store, '11')
        with patch.object(self.store, 'cancel_birthday'):
            with self.assertRaisesRegex(RuntimeError, 'birthday_not_disabled'):
                birthdays.command('关闭生日祝福', self.store, '11')

    def test_discussion_is_not_an_operation(self):
        for q in ('为什么会下雨？', '你能教我怎么设闹钟吗？', '翻译“明早七点提醒我带伞”',
                  '我昨天梦见我们一起去游乐园了', '你姐姐喜欢吃什么？', '我查了天气预报，明天有雨',
                  '怎样统计互动次数？', '如果明天下雨的话该怎么办？', '他说“明天七点叫我起床”。',
                  '我设置了闹钟，明天八点能起来吗？'):
            with self.subTest(q=q):
                self.assertFalse(facts.direct_answer(q, private=True))
        for r in ('手机上打开时钟，点闹钟，再点加号。', '三加四等于七。', '要是明天下雨，记得带伞。',
                  '你说你那边今天下雨了，路上小心。', '我们一起想想办法。', '故事里，我们昨天一起去公园啦。',
                  '你说昨天下雨了。', '你自己看了86个视频呀？', '我喜欢收藏贴纸。'):
            with self.subTest(r=r):
                self.assertEqual(no_false_promises(r), r)

    async def test_ordinary_chat_and_false_premise(self):
        self.assertIn('不能', (await self.ask('你为什么能读心？'))[0])
        self.assertIn('妹妹', (await self.ask('古明地恋和古明地觉是什么关系？'))[0])
        self.assertIn('古明地觉是姐姐', (await self.ask('你不是觉的姐姐吗？'))[0])
        self.assertIn('同人', (await self.ask('帽子先生会说话是官方设定吗？'))[0])
        self.request.assert_not_awaited()
        self.assertEqual(await self.ask('聊聊变易吧。', draft='从有到无的变化。'), ('从有到无的变化。', 'local'))
        self.assertEqual(await self.ask('这种说法是官设吗？', draft='没错，这是原作设定。'), (facts.LORE, 'local'))
        self.assertEqual(self.request.await_count, 2)
