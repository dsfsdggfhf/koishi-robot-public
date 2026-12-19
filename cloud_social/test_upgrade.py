import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from . import dialogue, panel, preferences
from .ai import vary_ending
from .service import Service, poll_delay
from .store import Store


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        root=TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.store=Store(Path(root.name)/'queue.sqlite3')
        self.addCleanup(self.store.db.close)
        self.now=int(time.time())

    def test_poll_follows_activity_and_honors_risk(self):
        now=self.now
        self.assertEqual([poll_delay({},now-age,now) for age in (60,360,901)], [30,45,60])
        self.assertEqual(poll_delay({'adaptive_polling':False},now,now),90)
        self.assertEqual(poll_delay({'poll_seconds':180},now,now),180)
        self.assertEqual(poll_delay({},now,now,3),360)
        self.assertEqual(poll_delay({},now,now,3,now+1200),1200)

    def unknown(self,key='a',kind='text',**extra):
        data=dict(seq=1,dispatch_type=kind,dispatch_at=self.now-10,received=self.now-18,**extra)
        self.store.enqueue(key,'1','dm','d',payload=data,body='一只小鸟。')
        self.store.update_job(key,status='unknown')

    def echo(self,sender='2',age=4,seq=2):
        self.store.add_message('1',dict(msg_seqno=seq,sender_uid=sender,timestamp=self.now-age,
                                        content=dict(content='一只小鸟。')))

    def test_matching_echo_confirms_once_and_merged_child_follows(self):
        self.store.enqueue('b','1','dm','d',payload={'seq':1})
        self.store.update_job('b',status='coalesced')
        self.unknown(merged_ids=['b'])
        self.store.update_job('a',status='dispatching')
        self.store.recover()
        self.echo()
        self.assertEqual(self.store.confirm_echoes('1','2',self.now),1)
        self.assertEqual(self.store.confirm_echoes('1','2',self.now),0)
        self.assertEqual(self.store.stats(),{'sent':2})
        self.assertEqual(self.store.dm_performance(self.now-60)['echo_confirmed'],1)

    def test_old_picture_wrong_sender_duplicate_and_uncertain_are_never_replayed(self):
        self.unknown()
        self.echo('1')
        self.echo(age=25,seq=3)
        self.assertEqual(self.store.confirm_echoes('1','2',self.now),0)
        self.echo(seq=4)
        self.unknown('b')
        self.assertEqual(self.store.confirm_echoes('1','2',self.now),0)
        self.store.update_job('b',status='blocked')
        self.echo(seq=5)
        self.assertEqual(self.store.confirm_echoes('1','2',self.now),0)
        self.store.update_job('a',status='blocked')
        self.unknown('image','picture')
        self.store.enqueue('legacy','1','dm','d',body='一只小鸟。')
        self.store.update_job('legacy',status='unknown')
        self.assertEqual(self.store.confirm_echoes('1','2',self.now),0)
        self.assertIsNone(self.store.next_job(self.now+10))

    def test_confirmed_duplicate_is_not_a_new_receipt(self):
        self.unknown()
        self.unknown('b')
        self.store.update_job('a',status='sent',sent_at=self.now-4)
        self.echo()
        self.assertFalse(self.store.confirm_echoes('1','2',self.now))
        self.assertEqual(self.store.job('b')['status'],'unknown')

    def test_cloud_control_can_narrow_but_not_override_consent(self):
        svc=Service.__new__(Service)
        svc.store=self.store
        self.assertEqual(len(panel.controls(self.store.db)),10)
        self.assertTrue(panel.controls(self.store.db,'cloud.stickers',False)['changed'])
        self.assertFalse(svc.allowed('1','sticker'))
        self.store.update_user('1',no_stickers=True)
        self.assertTrue(panel.controls(self.store.db,'cloud.stickers',True)['changed'])
        self.assertFalse(svc.allowed('1','sticker'))
        self.assertTrue(svc.allowed('2','sticker'))
        for key,value in [('other',True),(panel.DM,1)]:
            with self.assertRaises(ValueError):panel.controls(self.store.db,key,value)
        panel.controls(self.store.db,'birthday_reminder',False)
        self.assertFalse(panel.permits(self.store,'birthday_card'))

    def test_paused_dm_honors_consent_and_blocks_queued_responses(self):
        svc=Service.__new__(Service)
        svc.store=self.store
        svc.cfg={}
        self.store.enqueue('a','1','dm','d',payload={'seq':1,'received':self.now},body='已生成')
        panel.controls(self.store.db,panel.DM,False)
        self.assertTrue(svc.allowed('1','dm'))
        self.assertFalse(svc.ready_for_dispatch(self.store.job('a'),self.now))
        self.assertEqual(self.store.job('a')['status'],'blocked')
        self.assertFalse(panel.controls(self.store.db,panel.DM,False)['changed'])

    def test_latency_and_style_do_not_export_content(self):
        self.store.enqueue('a','1','dm','d',payload={'seq':1,'received':self.now-20},body='小鸟呀～')
        self.store.update_job('a',status='sent',sent_at=self.now+10,provider='example')
        result=self.store.dm_quality(self.now-30)['performance']
        self.assertEqual(result['total_p50_s'],30)
        self.assertEqual(result['ya'],1)
        self.assertNotIn('小鸟',json.dumps(result,ensure_ascii=False))

    def test_only_explicit_preferences_and_no_leak_after_deletion(self):
        command=lambda t:preferences.command(t,self.store,'1')
        self.assertIsNone(command('最近在学钢琴'))
        self.assertIn('已更新',command('记住：近况=学钢琴'))
        self.assertIn('学钢琴',preferences.preference_answer('我的近况是什么',self.store,'1'))
        self.assertNotIn('学钢琴',preferences.preference_answer('我的近况是什么',self.store,'2'))
        self.assertTrue(dialogue.private_turn(dict(role='user',content='记住：近况=学钢琴')))
        self.assertTrue(dialogue.private_turn(dict(role='assistant',content=command('查看记忆'))))
        command('删除记忆：近况')
        command('记住：近况=真实姓名')
        self.assertEqual(preferences.context(self.store,'1'),{})

    def test_greeting_uses_style_only_and_short_has_priority(self):
        svc=Service.__new__(Service)
        svc.store=self.store
        svc.pools={'morning':[dict(msg='{nickname}，树叶闪着光。'),dict(msg='今天怎么样？')]}
        for key,value in [('近况','学钢琴'),('问候风格','自然风景')]:
            self.store.set_preference('1',key,value)
        self.assertEqual(svc.greeting('morning','1','2026-01-01'),'朋友，树叶闪着光。')
        self.store.set_preference('1','问候风格','安静')
        self.assertNotIn('？',svc.greeting('morning','1','2026-01-01'))
        self.store.set_preference('1','问候篇幅','简短')
        self.assertNotIn('树叶',svc.greeting('morning','1','2026-01-01'))

    def test_literal_and_emotion_exceptions(self):
        self.assertEqual(vary_ending('那只猫呀～','小鸟呀～','猫在哪儿'),'那只猫')
        for question in ('照抄','翻译','保留语气词'):
            self.assertEqual(vary_ending('那只猫呀～','小鸟呀～',question),'那只猫呀～')
        self.assertNotIn('？',dialogue.smooth('太好了。还想聊什么？','','解决了'))
        self.assertIn('上轮被指出',dialogue.advice([dict(role='assistant',content='猫'),
            dict(role='user',content='不对啊'),dict(role='user',content='后来呢')],'后来呢'))
        library={'开心':[1],'可爱':[2]}
        self.assertEqual(dialogue.reaction('哈哈',2,library)[1],'开心')
        for text in ('别闹','今天难过','生气','住院了'):
            self.assertFalse(dialogue.reaction(text,2,library)[1])
        self.assertFalse(dialogue.reaction('',2,{'生气':[1]})[1])
