"""Simulated inbox, two distinct recipients and a real SQLite outbox. No live sends."""
import json
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from . import features, play, watched, personal
from .service import Service, TZ, validate_text, session
from .store import Store


class InteractionTests(IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.s=Service.__new__(Service)
        self.s.private=self.root
        self.s.store=Store(self.root/'state.sqlite3')
        self.addCleanup(lambda:self.s.store.db.close())
        self.s.cfg={'morning':{'start_hour':6,'end_hour':10},'nightly':{'start_hour':20,'end_hour':24},
                    'scheduled_start_date':'2026-01-01','stickers_dir':str(self.root),'sticker_probability':0,
                    'listen_since':1,'send_gap_seconds':[10,20]}
        self.now=datetime(2026,12,16,7,0,tzinfo=TZ)
        self.s.watched={}
        self.s.me='999'
        self.s.log=lambda *a,**kwargs:None
        self.s.credential=object()
        self.s.ai=SimpleNamespace(reply=AsyncMock(return_value=('正常聊天',None)))
        self.s.pools={'morning':[{'msg':'早安，{nickname}。'}],'nightly':[{'msg':'晚安，{nickname}。'}]}
        self.s.calendar=SimpleNamespace(choose=lambda *args:None)
        self.s.upload_picture=AsyncMock(return_value='mock-image')
        async def read(fn):return await fn()
        self.s.read_api=read
        for uid in ('11','22'):
            self.db.update_user(uid,'测试',greeting_member=True)
        self.seq=0
        self.relation=AsyncMock(return_value={'relation':{'attribute':2},'be_relation':{'attribute':4}})
        self.send=AsyncMock()
        for hook in [
                patch('cloud_social.service.time.time',lambda:self.now.timestamp()),
                patch('cloud_social.service.user.User',return_value=SimpleNamespace(get_relation=self.relation)),
                patch('cloud_social.service.session.send_msg',self.send)]:
            hook.start()
            self.addCleanup(hook.stop)

    @property
    def db(self):
        return self.s.store

    async def ask(self,text,uid='11',again=False,age=0):
        if not again:self.seq+=1
        msg={'msg_seqno':self.seq,'msg_key':str(self.seq),'sender_uid':uid,'msg_type':'1',
             'timestamp':self.now.timestamp()-age,'content':json.dumps({'content':text})}
        with patch('cloud_social.service.session.get_sessions',AsyncMock(return_value={'session_list':[{'talker_id':uid}]})), \
             patch('cloud_social.service.session.fetch_session_msgs',AsyncMock(return_value={'messages':[msg]})):
            await self.s.poll()
        self.now+=timedelta(seconds=1)
        return self.db.job('dm:'+uid+':'+str(self.seq))

    async def dispatch(self):
        self.send.reset_mock()
        self.db.set('outbound_after',0)
        await self.s.send_one()
        return self.send.await_args.args[-1] if self.send.await_count else None

    def restart(self):
        self.db.db.close()
        self.s.store=Store(self.root/'state.sqlite3',recover=True)

    async def test_help_and_all_chapters_fit_transport(self):
        job=await self.ask('功能菜单')
        self.assertEqual(await self.dispatch(),job['body'])
        for name in ('表情','建议','猜谜','纪念册','问候','故事','提醒','推荐','只回复我','追问'):
            self.assertIn(name,job['body'])
        for text in (features.MENU,personal.HELP,*['晚安呀～\n'+play.chapter(k) for k in play.STORY]):
            self.assertTrue(validate_text(text))
        self.s.ai.reply.assert_not_awaited()

    async def test_real_sticker_path_selection_and_dedup(self):
        for filename in ('开心.png','难过.jpg','other.txt'):
            (self.root/filename).write_bytes(b'mock')
        self.s.sticker_library=features.library(self.root,self.root)
        await self.ask('发个开心的表情包')
        self.assertEqual(await self.dispatch(),'mock-image')
        self.assertEqual(self.send.await_args.args[2],session.EventType.PICTURE)
        self.s.upload_picture.assert_awaited_once_with(self.root/'开心.png')
        await self.ask('发个开心的表情包',again=True)
        self.assertIsNone(await self.dispatch())
        self.assertEqual(self.db.stats(),{'sent':1})
        self.s.ai.reply.assert_not_awaited()

    async def test_sticker_upload_failure_and_exclusion_never_switch_mood(self):
        path=self.root/'抱抱.png'
        path.write_bytes(b'mock')
        self.s.sticker_library={'抱抱':[path]}
        self.assertIn('抱抱',(await self.ask('表情包仓库'))['body'])
        await self.dispatch()
        self.s.upload_picture.side_effect=OSError('offline')
        await self.ask('表情 抱抱')
        self.assertIn('发不出来',await self.dispatch())
        await self.ask('表情 抱抱')
        self.db.update_user('11',no_stickers=True)
        await self.dispatch()
        self.assertEqual(self.s.upload_picture.await_count,1)
        self.assertIn('停用',(await self.ask('发张抱抱表情包'))['body'])

    async def test_suggestions_are_private_and_retractable(self):
        text='希望机器人能增加视频收藏功能'
        job=await self.ask(text)
        self.assertIn('视频',job['body'])
        await self.ask(text,again=True)
        self.assertEqual(len(self.db.get('ideas:11')),1)
        self.assertIn('没有',(await self.ask('我的建议','22'))['body'])
        self.assertIn('没有找到',(await self.ask('撤回建议 1','22'))['body'])
        self.assertIn('已从',(await self.ask('撤回建议 1'))['body'])
        self.assertFalse(self.db.get('ideas:11'))
        self.assertIn('没收录',(await self.ask('建议 https://example.invalid'))['body'])
        self.assertNotIn('收藏功能',str(self.db.context('11',self.seq,'999')))

    async def test_quiz_hint_choice_restart_and_other_conversation(self):
        for topic in ('角色','符卡','原曲','作品'):
            self.assertIn(topic,(await self.ask('东方猜谜 '+topic))['body'])
        await self.ask('东方猜谜 角色','22')
        self.restart()
        self.assertIn('线索',(await self.ask('提示','22'))['body'])
        self.assertIn('猜对',(await self.ask('恋恋','22'))['body'])
        self.assertIn('地灵殿',(await self.ask('揭晓答案'))['body'])
        await self.ask('下一题')
        self.assertIn('还差',(await self.ask('我猜 其他'))['body'])
        self.assertFalse((await self.ask('我今天很开心'))['body'])
        self.assertIn('猜对了1题',(await self.ask('退出猜谜','22'))['body'])

    async def test_album_per_user_only_counts_confirmed_turns(self):
        index={'as_of':'2026-12-15','seed':'private','videos':{'BV1TEST00011':{'title':'小猫打滚'}},'shared':{}}
        index['shared'][watched.key_for(index,'11')]={'BV1TEST00011':'2026-12-10'}
        self.s.watched=index
        for i,status in enumerate(('sent','unknown','blocked','failed')):
            self.db.enqueue(str(i),'11','dm','d')
            self.db.update_job(str(i),status=status)
        result=(await self.ask('个人互动纪念册'))['body']
        self.assertIn('第 7 天',result)
        self.assertIn('私信 1 次',result)
        self.assertIn('小猫打滚',result)
        self.assertNotIn('小猫打滚',(await self.ask('个人互动纪念册','22'))['body'])

    async def test_hours_day_filter_and_pending_change(self):
        await self.ask('工作日早安 08:05')
        await self.ask('只在周末问候','22')
        self.s.schedule(self.now)
        key='morning:2026-12-16:11'
        self.assertIsNone(self.db.job('morning:2026-12-16:22'))
        self.assertEqual(datetime.fromtimestamp(self.db.job(key)['available'],TZ).strftime('%H:%M'),'08:05')
        self.assertIn('没改',(await self.ask('早安时间 28:00'))['body'])
        await self.ask('早安时间 09:15')
        self.assertEqual(datetime.fromtimestamp(self.db.job(key)['available'],TZ).strftime('%H:%M'),'09:15')
        self.assertFalse(self.s.ready_for_dispatch(self.db.job(key),self.now.replace(hour=9,minute=10).timestamp()))
        self.assertTrue(self.s.ready_for_dispatch(self.db.job(key),self.now.replace(hour=9,minute=16).timestamp()))
        self.assertTrue(validate_text((await self.ask('问候设置'))['body']))

    async def test_mute_does_not_clear_existing_optout(self):
        self.s.schedule(self.now)
        await self.ask('免打扰 2天')
        key='morning:2026-12-16:11'
        self.assertFalse(self.s.ready_for_dispatch(self.db.job(key),self.now.timestamp()))
        self.assertEqual(self.db.job(key)['status'],'blocked')
        await self.ask('拒收')
        await self.ask('取消免打扰')
        self.assertFalse(self.s.allowed('11','nightly'))
        self.assertFalse(self.s.allowed('11','reminder'))

    async def test_story_branches_replace_future_greeting_and_keep_progress(self):
        self.assertIn('雨声邮局',(await self.ask('开启晚安故事'))['body'])
        await self.dispatch()
        await self.ask('故事选B')
        await self.dispatch()
        self.restart()
        for delta, expected in [(0,None),(1,'B')]:
            self.now=self.now.replace(hour=21)+timedelta(days=delta)
            day=self.now.date().isoformat()
            self.db.enqueue('nightly:'+day+':11','11','nightly',day,body='晚安，测试。')
            sent=await self.dispatch()
            if expected:self.assertIn(play.STORY[expected],sent)
            else:self.assertNotIn('雨声邮局',sent)
            self.send.assert_awaited_once()
        self.assertEqual(self.db.get('story:11'),{'node':'B'})
        self.assertIsNone(self.db.get('story:22'))
        await self.ask('关闭晚安故事')
        self.assertFalse(self.db.get('story:11'))

    async def test_story_unknown_does_not_advance_or_auto_repeat(self):
        await self.ask('开启晚安故事')
        await self.dispatch()
        await self.ask('故事选A')
        await self.dispatch()
        self.send.side_effect=TimeoutError('unknown')
        self.now+=timedelta(days=1)
        self.db.enqueue('nightly:2026-12-17:11','11','nightly','2026-12-17',body='晚安呀。')
        await self.dispatch()
        self.assertEqual(self.db.get('story:11')['node'],'')
        self.restart()
        self.assertIsNone(play.nightly_story(self.db,dict(kind='nightly',day='2026-12-18',uid='11',id='nightly:2026-12-18:11')))

    async def test_reminder_lifecycle_and_delayed_poll(self):
        job=await self.ask('30分钟后提醒我复习',age=600)
        self.assertIn('07:20',job['body'])
        self.assertEqual(await self.dispatch(),job['body'])
        self.restart()
        self.assertIsNone(await self.dispatch())
        self.now+=timedelta(minutes=20)
        self.assertEqual(await self.dispatch(),'你预约的提醒｜复习')
        self.assertIsNone(await self.dispatch())
        self.assertEqual(self.db.job('reminder:11:1')['status'],'sent')

    async def test_reminder_cancel_owner_dedup_and_refusal(self):
        text='提醒我 明天 08:00 考试'
        await self.ask(text)
        await self.ask(text,again=True)
        self.assertIn('不重复',(await self.ask(text))['body'])
        self.assertIn('考试',(await self.ask('查看提醒'))['body'])
        self.assertNotIn('考试',(await self.ask('查看提醒','22'))['body'])
        self.assertIn('没有找到',(await self.ask('取消提醒 1','22'))['body'])
        self.assertIn('已取消',(await self.ask('取消提醒 1'))['body'])
        self.assertFalse(self.db.job('reminder:11:1')['body'])
        await self.ask('明天8点提醒我带伞')
        await self.ask('拒收')
        self.assertEqual(self.db.job('reminder:11:2')['status'],'blocked')
        self.assertIn('没有安排',(await self.ask(text))['body'])

    async def test_reminder_malformed_stale_and_nonmutual(self):
        for q in ('提醒我 2027-02-30 08:00 考试','提醒我 明天 25:00 复习','提醒我 今天 05:00 复习',
                  '提醒我 5分钟后 https://example.invalid'):
            self.assertNotIn('已加入',(await self.ask(q))['body'])
        self.assertIsNone(self.db.job('reminder:11:1'))
        await self.ask('10分钟后提醒我复习',age=8000)
        self.assertIsNone(self.db.job('reminder:11:1'))
        self.db.update_user('22',greeting_member=False)
        self.assertIn('互关',(await self.ask('提醒我 2027-05-16 08:00 考试','22'))['body'])

    async def test_time_phrases_do_not_change_note_or_schedule_quotes(self):
        for i,(text,stamp,note) in enumerate([
                ('明早七点提醒我带伞','12-17 07:00','带伞'),
                ('过半小时提醒我看书','12-16 07:30','看书'),
                ('设置提醒 明晚八点半 记得明早十点集合','12-17 20:30','记得明早十点集合'),
                ('十分钟后提醒我喝水','12-16 07:10','喝水')],1):
            receipt=await self.ask(text)
            self.assertIn(stamp,receipt['body'])
            self.assertEqual(self.db.job('reminder:11:'+str(i))['body'],'你预约的提醒｜'+note)
        await self.ask('“明天八点提醒我看书”是什么意思？')
        self.assertIsNone(self.db.job('reminder:11:5'))
        await self.ask('取消全部提醒')
        self.assertIn('没有待发送',(await self.ask('查看提醒'))['body'])

    async def test_mute_defers_notice_but_never_replays_reminders(self):
        await self.ask('半小时后提醒我看书')
        self.db.enqueue('notice','11','greeting_notice','2026-12-16',body='互关提醒')
        await self.ask('免打扰 10天')
        self.assertEqual(self.db.job('reminder:11:1')['status'],'blocked')
        saved=self.db.job('notice')
        self.assertGreater(saved['expires'],saved['available'])
        self.assertGreater(saved['available'],(self.now+timedelta(days=9)).timestamp())
        self.assertIn('免打扰',(await self.ask('明早七点提醒我看书'))['body'])
        await self.ask('取消免打扰')
        self.assertTrue(self.s.ready_for_dispatch(self.db.job('notice'),self.now.timestamp()))
        self.assertIn('没有待发送',(await self.ask('查看提醒'))['body'])

    async def test_reminder_rechecks_relation_immediately_before_send(self):
        await self.ask('10分钟后提醒我复习')
        await self.dispatch()
        self.relation.return_value={'relation':{'attribute':2},'be_relation':{'attribute':0}}
        self.now+=timedelta(minutes=11)
        self.assertIsNone(await self.dispatch())
        self.assertEqual(self.db.job('reminder:11:1')['status'],'blocked')

    async def test_feature_notes_do_not_go_to_next_model_turn(self):
        await self.ask('明天8点提醒我带绘画本')
        await self.dispatch()
        self.seq+=1
        self.db.add_message('11',dict(msg_key=str(self.seq),msg_seqno=self.seq,sender_uid='999',
                                      content={'content':'你预约的提醒｜带绘画本'}))
        await self.ask('今天想一起去公园玩吗')
        await self.dispatch()
        self.s.ai.reply.assert_awaited_once()
        self.assertNotIn('绘画本',str(self.s.ai.reply.await_args))

    async def test_command_and_receipt_roll_back_together(self):
        with patch.object(self.db,'_enqueue',return_value=False):
            with self.assertRaises(RuntimeError):await self.ask('建议 增加晚安句子')
        self.assertIsNone(self.db.get('ideas:11'))

    def videos(self):
        self.s.watched={'as_of':'2026-12-16','seed':'salt','shared':{},'videos':{
            'BV1TEST00011':{'title':'小猫打滚','tags':['日常']},
            'BV1TEST00022':{'title':'竹笛独奏','tags':['音乐']}}}

    async def test_recommend_prefers_interest_checked_link_only(self):
        self.videos()
        self.assertEqual(watched.query('你能给我推荐一个视频吗'),'')
        self.assertEqual(watched.query('推荐一个你看过的视频'),'')
        self.assertEqual(watched.candidates(self.db,'11',self.s.watched,'猫'),['BV1TEST00011'])
        self.db.set_preference('11','兴趣','音乐')
        await self.ask('推荐视频')
        with patch('cloud_social.watched.video.Video') as sdk:
            sdk.return_value.get_info=AsyncMock(return_value=dict(bvid='BV1TEST00022',state=0,title='竹笛独奏'))
            body=await self.dispatch()
        self.assertEqual(body,'推荐你看看《竹笛独奏》\nhttps://www.bilibili.com/video/BV1TEST00022')
        sdk.assert_called_once_with(bvid='BV1TEST00022')
        self.s.ai.reply.assert_not_awaited()
        self.assertFalse(watched.approved(body+'?other','BV1TEST00022',self.s.watched,[]))
        self.assertFalse(watched.approved(body.replace('竹笛','其他'),'BV1TEST00022',self.s.watched,[]))
        self.assertEqual(self.db.get('recommended:11'),['BV1TEST00022'])

    async def test_missing_video_or_mismatched_id_never_sends_link(self):
        self.videos()
        for info in (None,dict(bvid='BV1TEST00011',title='小猫打滚',state=-2),
                     dict(bvid='BV1TEST00022',title='小猫打滚',state=0)):
            await self.ask('推荐一个小猫视频')
            with patch('cloud_social.watched.video.Video') as sdk:
                sdk.return_value.get_info=AsyncMock(return_value=info)
                self.assertEqual(await self.dispatch(),watched.NO_RESULT)
        self.assertIsNone(self.db.get('recommended:11'))
