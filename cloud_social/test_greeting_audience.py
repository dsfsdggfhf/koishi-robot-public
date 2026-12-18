"""New mutuals learn about greetings once before any scheduled greeting."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch

from . import audience
from .service import Service, TZ
from .store import Store


class GreetingAudienceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.store=Store(Path(self.temp.name)/'state.sqlite3');self.addCleanup(self.store.db.close)
        self.svc=Service.__new__(Service)
        self.svc.store=self.store;self.svc.me='999';self.svc.credential=object()
        self.svc.cfg={'forbidden_words':[],'scheduled_start_date':'2026-01-01',
            'morning':{'start_hour':6,'end_hour':10},'nightly':{'start_hour':20,'end_hour':24},
            'birthdays':{'enabled':False},'send_gap_seconds':[10,20],'poll_seconds':90,'listen_since':0}
        self.svc.pools={'morning':[{'msg':'{nickname}，早安呀～'}],'nightly':[{'msg':'{nickname}，晚安呀～'}]}
        self.svc.log=lambda *args,**kwargs:None
        self.svc.ai=type('AI',(),{'reply':AsyncMock()})()
        self.svc.read_api=AsyncMock(return_value={'relation':{'attribute':2},'be_relation':{'attribute':4}})
        self.now=time.time();self.day=datetime.now(TZ).date().isoformat()

    def sync(self,mutual=None):
        return self.store.sync_greeting_audience(mutual or {'101':'朋友'},now=self.now,day=self.day,notice=audience.NOTICE)

    def notice(self,uid='101'):
        return self.store.job(self.store.user(uid)['flags']['greeting_notice_id'])

    def test_snapshot_adds_only_unprotected_new_members_and_preserves_preferences(self):
        self.store.update_user('100','旧成员',greeting_member=True)
        self.store.update_user('102','拒收者',no_proactive=True)
        self.store.update_user('103','屏蔽者',hard_blocked=True)
        self.store.update_user('104','晚安关闭',no_nightly=True,no_events=False)
        self.store.update_user('105','全部问候关闭',no_morning=True,no_nightly=True)
        self.store.set_preference('101','称呼','小名')
        stats=self.sync({str(uid):'朋友' for uid in range(100,106)})
        self.assertEqual(stats['added_count'],2)
        self.assertEqual(stats['notices_created'],2)
        self.assertEqual(stats['protected_count'],3)
        self.assertNotIn('greeting_notice_id',self.store.user('100')['flags'])
        self.assertNotIn('greeting_member',self.store.user('102')['flags'])
        self.assertTrue(self.store.user('103')['flags']['hard_blocked'])
        self.assertTrue(self.store.user('104')['flags']['no_nightly'])
        self.assertFalse(self.store.user('104')['flags']['no_events'])
        self.assertTrue(self.store.user('101')['flags']['no_events'])
        self.assertEqual(self.store.preferences('101'),{'称呼':'小名'})
        self.assertIn('回复「拒收」',self.notice()['body'])
        self.assertEqual(self.notice()['kind'],'greeting_notice')

    async def test_first_notice_is_sent_once_before_a_future_greeting(self):
        self.sync()
        self.assertFalse(self.svc.allowed('101','morning'))
        self.assertFalse(self.svc.allowed('101','nightly'))
        self.svc.schedule(datetime.now(TZ).replace(hour=8,minute=0))
        self.assertIsNone(self.store.job(f'morning:{self.day}:101'))
        with patch('cloud_social.service.session.send_msg',AsyncMock()) as send:
            await self.svc.send_one()
            send.assert_awaited_once()
            self.assertEqual(send.call_args.args[-1],audience.NOTICE)
            self.assertGreater(self.store.get('outbound_after'),time.time())
            await self.svc.send_one()
            send.assert_awaited_once()
        self.assertEqual(self.notice()['status'],'sent')
        self.assertTrue(self.svc.allowed('101','morning'))
        self.assertTrue(self.svc.allowed('101','nightly'))
        tomorrow=datetime.now(TZ)+timedelta(days=1)
        self.svc.schedule(tomorrow.replace(hour=8,minute=0))
        self.assertIsNotNone(self.store.job(f"morning:{tomorrow.date().isoformat()}:101"))
        self.svc.ai.reply.assert_not_awaited()

    def test_finished_current_campaign_is_not_backfilled(self):
        self.store.create_campaign('morning',self.day,[])
        self.store.finish_campaign('morning',self.day,self.now)
        self.sync()
        self.store.update_job(self.notice()['id'],status='sent',sent_at=self.now)
        self.svc.schedule(datetime.now(TZ).replace(hour=8,minute=0))
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM jobs WHERE kind='morning'").fetchone()[0],0)

    def test_repeat_and_restart_keep_one_durable_notice(self):
        self.sync();self.store.recover();self.sync()
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM jobs WHERE kind='greeting_notice'").fetchone()[0],1)
        self.assertEqual(self.notice()['status'],'queued')

    def test_unfollow_and_refollow_preserve_success_and_unknown_receipts(self):
        for status in ('sent','unknown'):
            uid='201' if status=='sent' else '202'
            self.sync({uid:'朋友'})
            original=self.notice(uid)
            self.store.update_job(original['id'],status=status)
            self.store.sync_greeting_audience({},now=self.now,day=self.day,notice=audience.NOTICE)
            self.assertFalse(self.store.user(uid)['flags']['greeting_member'])
            self.sync({uid:'朋友'})
            self.assertEqual(self.notice(uid)['id'],original['id'])
            self.assertEqual(self.notice(uid)['status'],status)
            self.assertEqual(self.svc.allowed(uid,'morning'),status=='sent')

    def test_definite_rejection_gets_a_new_job_only_after_refollow_or_explicit_optin(self):
        self.sync();original=self.notice()['id']
        self.store.update_job(original,status='blocked')
        self.sync()
        self.assertEqual(self.notice()['id'],original)
        self.store.update_user('101',no_proactive=True)
        audience.request_notice_retry(self.store,'101')
        self.sync()
        self.assertEqual(self.notice()['id'],original)
        self.store.update_user('101',no_proactive=False)
        self.sync()
        self.assertNotEqual(self.notice()['id'],original)
        self.assertEqual(self.store.job(original)['status'],'blocked')
        newer=self.notice()['id'];self.store.update_job(newer,status='failed')
        self.store.sync_greeting_audience({},now=self.now,day=self.day,notice=audience.NOTICE)
        self.sync()
        self.assertNotEqual(self.notice()['id'],newer)
        self.assertEqual(self.store.job(newer)['status'],'failed')

    def test_expired_notice_renews_without_reviving_the_original(self):
        self.sync();original=self.notice()['id']
        self.store.update_job(original,status='expired')
        self.sync()
        self.assertNotEqual(self.notice()['id'],original)
        self.assertEqual(self.store.job(original)['status'],'expired')
        self.assertEqual(self.notice()['status'],'queued')

    async def test_ambiguous_send_blocks_greetings_and_is_not_retried(self):
        self.sync()
        with patch('cloud_social.service.session.send_msg',AsyncMock(side_effect=TimeoutError())) as send:
            await self.svc.send_one()
            self.store.set('outbound_after',0)
            self.store.recover();self.sync()
            await self.svc.send_one()
            send.assert_awaited_once()
        self.assertEqual(self.notice()['status'],'unknown')
        self.assertFalse(self.svc.allowed('101','morning'))

    async def test_notice_waits_for_recipient_poll_without_querying_relation(self):
        self.sync()
        self.store.set('authentication_verified_at',self.now-10)
        self.store.set('last_poll_ok',self.now)
        with patch('cloud_social.service.session.send_msg',AsyncMock()) as send:
            await self.svc.send_one()
            self.svc.read_api.assert_not_awaited()
            send.assert_not_awaited()
            self.assertEqual(self.notice()['status'],'queued')
            self.assertGreater(self.notice()['available'],self.now)
            self.store.set('last_poll_uid:101',time.time())
            self.store.update_job(self.notice()['id'],available=0)
            await self.svc.send_one()
            self.svc.read_api.assert_awaited_once()
            send.assert_awaited_once()
        self.assertEqual(self.notice()['status'],'sent')

    async def test_notice_rechecks_inbox_freshness_after_relation_read(self):
        self.sync()
        self.store.set('authentication_verified_at',self.now-10)
        self.store.set('last_poll_ok',self.now)
        self.store.set('last_poll_uid:101',self.now)
        async def relation(_fn):
            self.store.set('last_poll_uid:101',0)
            return {'relation':{'attribute':2},'be_relation':{'attribute':4}}
        self.svc.read_api=AsyncMock(side_effect=relation)
        with patch('cloud_social.service.session.send_msg',AsyncMock()) as send:
            await self.svc.send_one()
            self.svc.read_api.assert_awaited_once()
            send.assert_not_awaited()
        self.assertEqual(self.notice()['status'],'queued')

    async def test_recipient_optout_during_relation_read_prevents_notice(self):
        self.sync()
        async def relation(_fn):
            self.store.update_user('101',no_proactive=True)
            return {'relation':{'attribute':2},'be_relation':{'attribute':4}}
        self.svc.read_api=relation
        with patch('cloud_social.service.session.send_msg',AsyncMock()) as send:
            await self.svc.send_one()
            send.assert_not_awaited()
        self.assertEqual(self.notice()['status'],'blocked')
        self.assertFalse(self.svc.allowed('101','nightly'))

    async def test_notice_rechecks_mutual_relation_before_sending(self):
        self.sync()
        self.svc.read_api=AsyncMock(return_value={'relation':{'attribute':2},'be_relation':{'attribute':0}})
        with patch('cloud_social.service.session.send_msg',AsyncMock()) as send:
            await self.svc.send_one()
            send.assert_not_awaited()
        self.svc.read_api.assert_awaited_once()
        self.assertEqual(self.notice()['status'],'blocked')

    async def test_bulk_notice_yields_to_an_already_prepared_chat(self):
        self.sync()
        self.store.enqueue('ready-chat','201','dm',self.day,body='这条普通聊天先发呀。')
        with patch('cloud_social.service.session.send_msg',AsyncMock()) as send:
            await self.svc.send_one()
            self.assertEqual(send.call_args.args[1],201)
        self.assertEqual(self.store.job('ready-chat')['status'],'sent')
        self.assertEqual(self.notice()['status'],'queued')

    def test_snapshot_is_atomic_when_enqueue_fails(self):
        self.store.update_user('100','旧成员',greeting_member=True)
        with patch.object(self.store,'_enqueue',side_effect=OSError('fixture')):
            with self.assertRaises(OSError):self.sync()
        self.assertTrue(self.store.user('100')['flags']['greeting_member'])
        self.assertNotIn('greeting_member',self.store.user('101')['flags'])
        self.assertIsNone(self.store.get('audience_sync_status'))

    async def test_hourly_complete_sync_and_failed_scan_preserve_membership(self):
        async def snapshot(_svc):return {'101':'朋友'}
        with patch('cloud_social.announcement.mutual_followings',AsyncMock(side_effect=snapshot)) as scan:
            result=await audience.sync(self.svc,now=self.now)
            self.assertEqual(result['added_count'],1)
            self.assertIsNone(await audience.sync(self.svc,now=self.now+60))
            self.assertEqual(scan.await_count,1)
        with patch('cloud_social.announcement.mutual_followings',AsyncMock(side_effect=ValueError('incomplete'))):
            self.assertIsNone(await audience.sync(self.svc,now=self.now+3601))
        self.assertTrue(self.store.user('101')['flags']['greeting_member'])
        status=self.store.get('audience_sync_status')
        self.assertEqual(status['mutual_count'],1)
        self.assertEqual(status['error']['type'],'ValueError')
        self.assertNotIn('朋友',json.dumps(status,ensure_ascii=False))
        self.assertNotIn('uid',json.dumps(status))

    async def test_platform_pause_and_send_hold_skip_scans(self):
        with patch('cloud_social.announcement.mutual_followings',AsyncMock()) as scan:
            self.store.set('pause_until',self.now+600)
            await audience.sync(self.svc,now=self.now)
            self.store.set('pause_until',0);self.store.set('emergency_send_hold',True)
            await audience.sync(self.svc,now=self.now+1000)
            scan.assert_not_awaited()
        self.assertIsNone(self.store.get('audience_sync_attempt_at'))

    async def test_poll_prefetch_budget_preserves_recent_and_rotating_sessions(self):
        for uid in range(301,321):
            self.store.enqueue(f'notice:{uid}',str(uid),'greeting_notice',self.day,body=audience.NOTICE)
        sessions=[{'talker_id':str(uid),'session_type':1} for uid in (101,102,103,104,201,202,203,204,205)]
        calls=0
        async def read(_fn):
            nonlocal calls
            calls+=1
            return {'session_list':sessions} if calls==1 else {'messages':[]}
        self.svc.read_api=AsyncMock(side_effect=read)
        with patch.object(self.store,'pending_recipients',wraps=self.store.pending_recipients) as pending:
            await self.svc.poll()
            self.assertEqual(pending.call_args.kwargs['limit'],8)
        for uid in (101,102,103,104,201,202,203,204,301,302,303,304,305,306,307,308):
            self.assertGreater(self.store.get('last_poll_uid:'+str(uid),0),0)
        self.assertEqual(self.store.get('session_cursor'),4)
        self.svc.ai.reply.assert_not_awaited()

    async def test_poll_prefetch_is_bounded_and_respects_platform_pause(self):
        self.svc.cfg['poll_seconds']=3600
        self.svc.read_api=AsyncMock(return_value={'session_list':[]})
        with patch.object(self.store,'pending_recipients',return_value=[]) as pending:
            await self.svc.poll()
            self.assertEqual(pending.call_args.kwargs['limit'],12)
        self.store.set('pause_until',time.time()+600)
        self.svc.read_api.reset_mock()
        await self.svc.poll()
        self.svc.read_api.assert_not_awaited()
