"""Only synthetic turns, a temporary SQLite database and a mocked relay."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock,patch
import json
import time

from bili_social_bot import reply_style as style
from . import consent, preferences
from .ai import RelayAI
from .store import Store
from .conversation import no_false_promises


class ConversationChecks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s=Store(Path(tmp.name)/'offline.db')
        self.addCleanup(self.s.db.close)
        self.ai=RelayAI({'providers':[{'id':'mock','base_url':'https://example.invalid',
                                      'key_name':'mock','model':'offline'}]}, {'mock':'example-test-value'},self.s)

    def test_ending_matches_conversation(self):
        from .ai import vary_ending
        self.assertEqual(vary_ending('好呀～','原来如此～','明天聊'),'好呀')
        self.assertEqual(vary_ending('好呀～','嗯。','明天聊'),'好呀～')
        self.assertEqual(vary_ending('好呀～','嗯～','照抄这句'),'好呀～')
        self.assertEqual(vary_ending('“好呀～”','嗯～','原句是什么'),'“好呀～”')
        self.assertEqual(vary_ending('好呀～','嗯～','多用波浪号'),'好呀～')

    def test_mixed_emotion(self):
        for value in ('[生气]','[生气][微笑]','💢','😡','[无语]','[委屈]','💔','[心碎]','[难过]'):
            result=style.small_reply(value)
            self.assertTrue(result)
            self.assertNotRegex(result,'嘿嘿|戳戳|比心|探头|哈哈')
        self.assertEqual(style.tone('[笑哭]'),'joke')
        self.assertEqual(style.tone('[心碎]'),'sad')
        self.assertEqual(style.intent('我今天很委屈[大哭]'),'support')
        self.assertTrue(style.small_reply('先这样吧[挥手]'))
        self.assertFalse(style.small_reply('能解释刚才说的是什么意思吗？[生气]'))
        self.assertFalse(style.small_reply('你认错了，她是谁？'))
        self.assertFalse(style.small_reply('为什么看错了？谢谢'))
        self.assertNotIn('？',style.small_reply('谢谢，先这样吧'))

    def test_scope_and_recent_tone(self):
        one=[{'role':'user','content':'你认错了。'},{'role':'assistant','content':'刚才没看清。'}]
        self.assertTrue(style.recent_context(one*3+[{'role':'user','content':'那她呢'}])['corrected'])
        self.assertNotEqual(style.guidance('好像是'),style.guidance('好像是',exchanges=3))
        self.assertNotIn('咦，这',style.finish_reply('咦，这次终于成了。','好了',previous='呀，这次不错。'))
        self.assertIn('不能确定',style.finish_reply('那她就是姐姐的式神。','那她呢？',corrected=True))
        self.assertNotIn('不能确定',style.finish_reply('我的姐姐。','那她呢？',corrected=False))
        self.assertNotIn('偷看',style.guidance('你刚才偷看了？',previous='偷看'))

    def test_role_mistake_cannot_be_reasserted_in_followup(self):
        for text in ('不是灵梦，是小伞','你把小伞认成灵梦了'):
            self.assertIn('小伞',style.small_reply(text))
            self.assertNotIn('灵梦',style.small_reply(text))
            veto=style.recent_veto([dict(role='user',content=text)])
            self.assertTrue(veto)
            self.assertNotIn('灵梦',veto)
            self.assertNotIn('灵梦',style.finish_reply('她是博丽灵梦。','那她叫什么？',corrected=True,veto=veto))
        self.assertFalse(style.corrected_pair('他告诉我不是灵梦，是小伞'))
        self.assertFalse(style.corrected_pair('不是灵梦，是小伞吗？'))
        self.assertNotIn('输出设置',style.small_reply('不是灵梦，是输出设置'))

    def test_natural_consent_and_short_preferences(self):
        for t in ('我不想再收到你发的消息了','恋恋，别再给我发消息了，谢谢你','请停止发送消息','拒收[微笑]'):
            self.assertEqual(consent.optout_command(t),'all_off',t)
        for t in ('如果我不想再收到消息了呢？','别人说别给我发消息','我没有说不要给我发消息','请别取消早安','别关闭早安','“拒收”','她说拒收[微笑]'):
            self.assertIsNone(consent.optout_command(t),t)
        for t in ('以后给我发的早晚安能不能写短一点？','恋恋，早晚安别太长，谢谢','早晚安换成短句就好'):
            self.assertTrue(preferences.command(t,self.s,'1'),t)
        self.assertEqual(self.s.preferences('1')['问候篇幅'],'简短')
        for t in ('为什么早晚安这么短','他说早晚安简短点','不想早晚安短一点','“早晚安短一点”'):
            self.assertFalse(preferences.command(t,self.s,'2'))
        self.assertFalse(self.s.preferences('2'))
        for text in ('我以后不发啦','给你换成短句了','我帮你关掉了'):
            self.assertIn('还没改',no_false_promises(text))

    async def test_final_sticker_cannot_hide_question(self):
        parts=['这个数字怎么算出来的？','[微笑]']
        messages=[dict(role='user',content=t) for t in parts]
        body=json.dumps({'choices':[{'message':{'content':'三加四等于七。'}}]})
        with patch('cloud_social.ai.relay_request',AsyncMock(return_value=(body,'200'))) as call:
            result,provider=await self.ai.reply('101',messages,{'turn_text':'\n'.join(parts)})
            self.assertEqual(provider,'mock')
            self.assertEqual(result,'三加四等于七。')
            self.assertEqual(call.await_args.args[2]['messages'][1:],messages)
            result,provider=await self.ai.reply('101',messages[-1:],{})
            self.assertIsNone(provider)
            call.assert_awaited_once()

    def test_only_explicit_first_followup_is_attributed(self):
        now=time.time()
        for i,(text,delay) in enumerate((('我明白了',4),('答非所问',2),('你认错人了',10),
                                         ('[微笑]',100),('答非所问',910),('我明白了',50))):
            uid=str(i+1)
            self.s.enqueue(uid,uid,'dm','d',body='模拟回复',payload={'reply_kind':'normal'})
            self.s.update_job(uid,status='sent',sent_at=now-1200)
            if i==5:
                self.s.enqueue('notice',uid,'nightly','d',body='模拟问候')
                self.s.update_job('notice',status='sent',sent_at=now-1190)
            for j,t in enumerate([text,'答非所问']):
                self.s.add_message(uid,dict(msg_seqno=j+1,sender_uid=uid,timestamp=now-1200+delay+j,content={'content':t}))
        report=self.s.dm_quality(now-1300)['followups']
        self.assertEqual(report,{'normal_short':dict(positive=1,negative=1,corrected=1,other=1)})
        self.assertNotIn('答非所问',str(report))
        self.s.expire_message_bodies(now+1)
        self.assertFalse(self.s.reply_followups(now-1300))
