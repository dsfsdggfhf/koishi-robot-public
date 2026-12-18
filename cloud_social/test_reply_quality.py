import json
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path

from bili_social_bot.reply_style import small_reply, clock_context, fingerprint, similar
from . import consent, preferences
from .store import Store
from .service import Service, TZ
from .conversation import expired_greeting, auto_notice, no_false_promises


class ReplyQualityTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s=Service.__new__(Service)
        self.store=self.s.store=Store(Path(tmp.name)/'state.sqlite3')
        self.addCleanup(self.store.db.close)
        self.s.cfg={}
        self.store.update_user('101','test',greeting_member=True)

    def test_direct_requests_only(self):
        for text in ('以后别再给我发消息了','请不要主动给我发信息了','喂别给我发消息了','拒收'):
            self.assertEqual(consent.optout_command(text),'all_off',text)
        for text in ('先别给我发消息是什么意思','他说别给我发消息了','我跟朋友说，请不要再给我发消息',
                     '不是让你别给我发消息','“别给我发消息”','早安别停','你不要关闭晚安','不想取消早安','不要再关闭晚安','你别说早安了是什么意思','如果我说拒收呢','别忘了发早安'):
            self.assertIsNone(consent.optout_command(text),text)
        self.assertEqual(consent.optout_command('不要联系我了'),'hard_off')
        self.assertEqual(consent.optout_command('别发早安，保留晚安'),'morning_off')

    def test_consent_is_durable_and_stale_resume_is_ignored(self):
        for key in ('pending','sent','unknown'):
            self.store.enqueue(key,'101','morning','d')
            if key!='pending':self.store.update_job(key,status=key)
        self.assertTrue(consent.save(self.s,'101','all_off',7))
        self.assertEqual([self.store.job(key)['status'] for key in ('pending','sent','unknown')],['blocked','sent','unknown'])
        other=Store(self.store.path)
        self.addCleanup(other.db.close)
        other.update_user('101',greeting_member=False)
        other.update_user('101',greeting_member=True)
        self.assertFalse(consent.save(self.s,'101','all_on',6))
        self.assertTrue(other.user('101')['flags']['no_proactive'])
        self.assertTrue(consent.save(self.s,'101','all_on',8))
        self.assertFalse(other.user('101')['flags']['no_proactive'])
        self.assertFalse(consent.save(self.s,'101','hard_off',9))
        self.assertFalse(self.s.allowed('101','dm'))

    def test_recheck_short_scheduled_before_sending(self):
        day='2026-12-14'
        self.s.pools={'morning':[{'msg':'{nickname}，'+'平常的早安。'*20}]}
        key='morning:'+day+':101'
        original=self.s.greeting('morning','101',day)
        self.store.enqueue(key,'101','morning',day,body=original,payload={'nickname_template':self.s.pools['morning'][0]['msg']})
        self.assertTrue(preferences.command('早晚安简短一点',self.store,'101'))
        self.assertLess(len(self.s.refresh_nickname(self.store.job(key))),40)
        self.assertGreater(len(self.s.greeting('morning','102',day)),80)
        preferences.command('清空记忆',self.store,'101')
        self.assertEqual(self.s.refresh_nickname(self.store.job(key)),original)

    def test_requested_short_and_pictures_does_not_enable_extra_sends(self):
        reply=preferences.command('早晚安简短一点，可以多配点图吗？',self.store,'101')
        self.assertIn('只发文字',reply)
        self.assertEqual(self.store.preferences('101'),{'问候篇幅':'简短'})
        self.assertFalse(self.store.stats())
        self.assertEqual(no_false_promises('以后有空，我会主动回答这个问题。'),'以后有空，我会主动回答这个问题。')

    def test_fairness_with_batch_and_chat_burst(self):
        start=time.time()+5
        with self.store.db:
            for i in range(642):
                self.store._enqueue('morning'+str(i),str(i+100),'morning','d',priority=8,body='早安')
            self.store.db.execute("UPDATE jobs SET created=?",(start-600,))
            for i in range(12):
                self.store._enqueue('dm'+str(i),str(i+900),'dm','d',priority=1,body='你好',expires=start+7200)
        self.assertIn('900',self.store.pending_recipients(start,8))
        sent=[]
        for i in range(18):
            job=self.store.next_job(start+20*i)
            sent.append(job['kind'])
            self.store.update_job(job['id'],status='sent')
        self.assertEqual(sent.count('dm'),12)
        self.assertEqual(sent.count('morning'),6)
        self.assertFalse(self.store.stats().get('expired'))

    def test_no_stale_or_superseded_greeting(self):
        at=lambda hour:datetime(2026,12,11,hour,tzinfo=TZ).timestamp()
        p={'seq':1,'incoming':'晚安！','received':at(23)}
        self.assertFalse(expired_greeting(p,at(23)+10))
        self.assertTrue(expired_greeting(p,at(23)+10,2))
        self.assertTrue(expired_greeting(p,at(23)+3700))
        self.assertTrue(expired_greeting(p,at(23)+36000))
        self.assertFalse(expired_greeting(dict(p,incoming='晚安，明天还有活动吗？'),at(23)+3700))
        self.assertIn('星期五',clock_context(now=at(23)))

    def test_short_turns_and_no_inferred_intent(self):
        self.assertLess(len(small_reply('[微笑]'*3)),10)
        self.assertEqual(small_reply('[1,2]'),'')
        self.assertEqual(small_reply('我喜欢的不是动画，是音乐'),'')
        self.assertTrue(small_reply('以后简短一点'))
        self.assertNotIn('？',small_reply('以后简短一点'))
        self.assertNotIn('式神',small_reply('你认错人了'))
        self.assertEqual(small_reply('简短点解释这个公式好吗？'),'')
        self.assertIn('还没改',no_false_promises('我以后不再主动发消息了。'))
        self.assertTrue(auto_notice(dict(msg_type=1,msg_source=17,content=dict(content='我们已互相关注，开始聊天吧～'))))
        self.assertFalse(auto_notice(dict(msg_type=1,msg_source=17,content=dict(content='我们已互相关注，开始聊天吧，我有问题。'))))
        a='桌上原本摆着三只杯子，灯一暗，吧台后面只剩一只手了。'
        self.assertTrue(similar(fingerprint(a),fingerprint(a+'[笑]')))
        self.assertFalse(similar(fingerprint(a),fingerprint('不客气呀')))
