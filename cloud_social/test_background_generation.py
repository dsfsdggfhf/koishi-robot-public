"""Slow model work must leave the paced sender available for prepared messages."""
import asyncio
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch

from .service import Service, IMAGE_FALLBACK
from .store import Store


class BackgroundGenerationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.store=Store(Path(self.temp.name)/'state.sqlite3')
        self.svc=Service.__new__(Service)
        self.svc.store=self.store;self.svc.me='999';self.svc.credential=object()
        self.svc.cfg={'send_gap_seconds':[10,20],'sticker_probability':0,
                      'vision_provider':{'id':'test-vision'},'stickers_dir':self.temp.name}
        self.svc._draft_tasks={}
        self.svc.log=lambda *args,**kwargs:None
        self.svc.read_api=AsyncMock(return_value={'mid':'999','relation':{'attribute':2},'be_relation':{'attribute':4}})
        self.started=asyncio.Event();self.release=asyncio.Event()
        async def reply(*args,**kwargs):
            self.started.set()
            await self.release.wait()
            return '窗边的花盆很可爱。','test-provider'
        self.svc.ai=type('AI',(),{'reply':AsyncMock(side_effect=reply)})()
        for uid in ('101','102','103'):self.store.update_user(uid,greeting_member=True)

    async def asyncTearDown(self):
        tasks=list(self.svc._draft_tasks.values())
        for task in tasks:task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        self.store.db.close();self.temp.cleanup()

    def enqueue(self,key,uid='101',*,body='',image=False,kind='dm',priority=1):
        payload={'seq':1,'incoming':'窗边的花盆好看吗？'}
        if image:payload['image_url']='https://message.biliimg.com/bfs/im/test.jpg'
        self.store.enqueue(key,uid,kind,'test-day',payload=payload,body=body,priority=priority)

    async def start(self,key,uid='101',*,image=False):
        self.enqueue(key,uid,image=image)
        await self.svc.send_one(background_generation=True)
        await asyncio.wait_for(self.started.wait(),1)
        return self.svc._draft_tasks[uid]

    async def test_slow_picture_does_not_block_greeting_or_prepared_same_user_reply(self):
        with (patch('cloud_social.service.image_data_url',AsyncMock(return_value='data:image/jpeg;base64,test')),
              patch('cloud_social.service.session.send_msg',AsyncMock()) as send):
            task=await self.start('picture',image=True)
            self.enqueue('prepared',body='已经准备好的回复。',priority=0)
            self.enqueue('morning','102',body='早安呀～',kind='morning',priority=8)
            await self.svc.send_one(background_generation=True)
            self.store.set('outbound_after',0)
            await self.svc.send_one(background_generation=True)
            self.assertEqual(self.store.job('prepared')['status'],'sent')
            self.assertEqual(self.store.job('morning')['status'],'sent')
            self.assertEqual(send.await_count,2)
            self.assertFalse(task.done())
            self.assertEqual(self.store.job('picture')['status'],'generating')
            self.assertEqual(self.store.job('picture')['attempts'],1)

    async def test_two_worker_bound_skips_waiting_drafts_but_keeps_ready_messages(self):
        first=await self.start('first')
        self.enqueue('same-user-waiting')
        self.enqueue('second','102')
        await self.svc.send_one(background_generation=True)
        await asyncio.sleep(0)
        self.assertEqual(set(self.svc._draft_tasks),{'101','102'})
        self.assertEqual(self.store.job('same-user-waiting')['status'],'queued')
        self.enqueue('third','103')
        self.enqueue('ready','103',body='准备好了。',priority=8)
        with patch('cloud_social.service.session.send_msg',AsyncMock()) as send:
            await self.svc.send_one(background_generation=True)
            send.assert_awaited_once()
        self.assertEqual(self.store.job('third')['status'],'queued')
        self.assertEqual(self.store.job('ready')['status'],'sent')
        self.assertEqual(self.svc.ai.reply.await_count,2)
        self.assertFalse(first.done())

    async def test_completed_draft_is_sent_once_and_preserves_original_send_gap(self):
        task=await self.start('first')
        self.release.set();await task
        self.assertEqual(self.store.job('first')['status'],'queued')
        self.assertEqual(self.store.job('first')['body'],'窗边的花盆很可爱。')
        with patch('cloud_social.service.session.send_msg',AsyncMock()) as send:
            before=time.time()
            await self.svc.send_one(background_generation=True)
            await self.svc.send_one(background_generation=True)
            send.assert_awaited_once()
        self.assertEqual(self.store.job('first')['status'],'sent')
        self.assertGreaterEqual(self.store.get('outbound_after'),before+10)

    async def test_preference_change_discards_inflight_draft(self):
        task=await self.start('preference')
        self.store.set_preference('101','称呼','新称呼')
        self.release.set();await task
        self.assertEqual(self.store.job('preference')['status'],'queued')
        self.assertEqual(self.store.job('preference')['body'],'')

    async def test_new_inbound_discards_inflight_draft(self):
        task=await self.start('inbound')
        self.store.add_message('101',{'msg_key':'new','msg_seqno':2,'sender_uid':'101',
            'timestamp':time.time(),'content':json.dumps({'content':'再看看另外一盆。'})})
        self.release.set();await task
        self.assertEqual(self.store.job('inbound')['status'],'queued')
        self.assertEqual(self.store.job('inbound')['body'],'')

    async def test_optout_expiry_or_terminal_update_cannot_be_overwritten(self):
        for change in ('optout','expiry','blocked','unknown'):
            with self.subTest(change=change):
                self.started.clear();self.release.clear()
                task=await self.start(change)
                if change=='optout':self.store.update_user('101',hard_blocked=True)
                elif change=='expiry':
                    with self.store.db:self.store.db.execute('UPDATE jobs SET expires=? WHERE id=?',(time.time()-1,change))
                else:self.store.update_job(change,status=change)
                self.release.set();await task
                expected={'optout':'blocked','expiry':'expired'}.get(change,change)
                self.assertEqual(self.store.job(change)['status'],expected)
                self.assertEqual(self.store.job(change)['body'],'')
                self.store.update_user('101',hard_blocked=False)

    async def test_cancel_and_recover_never_repeats_picture_model_call(self):
        with patch('cloud_social.service.image_data_url',AsyncMock(return_value='data:image/jpeg;base64,test')):
            task=await self.start('picture',image=True)
            task.cancel();await asyncio.gather(task,return_exceptions=True)
            self.assertEqual(self.store.job('picture')['status'],'generating')
            self.store.recover()
            self.assertEqual(self.store.job('picture')['attempts'],1)
            with patch('cloud_social.service.session.send_msg',AsyncMock()) as send:
                await self.svc.send_one()
                send.assert_awaited_once()
        self.assertEqual(self.svc.ai.reply.await_count,1)
        self.assertEqual(self.store.job('picture')['body'],IMAGE_FALLBACK)
        self.assertEqual(len(self.store.get('request_window:101')),2)

    async def test_cancelled_text_keeps_user_request_budget_after_recovery(self):
        self.svc.cfg['user_request_limit']=1
        task=await self.start('text')
        task.cancel();await asyncio.gather(task,return_exceptions=True)
        self.store.recover()
        await self.svc.send_one(background_generation=True)
        self.assertEqual(self.svc.ai.reply.await_count,1)
        self.assertEqual(self.store.job('text')['status'],'queued')
        self.assertGreater(self.store.job('text')['available'],time.time())
        self.assertEqual(len(self.store.get('request_window:101')),1)

    async def test_cancel_before_worker_starts_does_not_leak_pool_slot(self):
        self.enqueue('cancel-before-start')
        await self.svc.send_one(background_generation=True)
        task=self.svc._draft_tasks['101']
        task.cancel();await asyncio.gather(task,return_exceptions=True)
        self.store.recover()
        self.enqueue('other','102')
        await self.svc.send_one(background_generation=True)
        await asyncio.sleep(0)
        self.assertEqual(set(self.svc._draft_tasks),{'102'})
        self.assertEqual(self.svc.ai.reply.await_count,1)

    async def test_run_uses_background_generation_and_cancels_workers_on_shutdown(self):
        self.enqueue('picture',image=True)
        self.svc.schedule=lambda:None
        self.svc.maintain_private_data=lambda:None
        async def poll():
            self.store.set('last_poll_ok',time.time())
            self.store.set('last_poll_uid:101',time.time())
        self.svc.poll=poll
        with (patch('cloud_social.service.image_data_url',AsyncMock(return_value='data:image/jpeg;base64,test')),
              patch('cloud_social.service.session.send_msg',AsyncMock()) as send):
            runner=asyncio.create_task(self.svc.run())
            try:
                await asyncio.wait_for(self.started.wait(),1)
                worker=self.svc._draft_tasks['101']
            finally:
                runner.cancel();await asyncio.gather(runner,return_exceptions=True)
            send.assert_not_awaited()
        self.assertTrue(worker.cancelled())
        self.assertEqual(self.svc._draft_tasks,{})
        self.assertEqual(self.store.job('picture')['attempts'],1)


if __name__=='__main__':unittest.main()
