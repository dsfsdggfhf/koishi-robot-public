"""No network or live queue. Verify the same worker used for @ invitations."""
import tempfile
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from bili_social_bot import video_dialogue as d, at_video as av
from bili_social_bot.media import MediaAnalysis
from bili_social_bot.bili_client import VideoItem
from bili_social_bot.state import BotState


class DialogueTests(IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cfg = SimpleNamespace(state_file=str(Path(temp.name)/'state.json'), dry_run=False)
        self.q = av.AtVideoQueue(self.cfg)
        video = VideoItem('BV1TEST00011', 22, '窗台', duration=65)
        obs = MediaAnalysis(video.bvid, video.title, vision_text='窗台放着花盆，还有一只小猫。')
        self.src = dict(id='first', key='at:first', canon='reply:1', root=33, parent=33,
                        uid='11', nickname='测试', aid=22, bvid=video.bvid, incoming='只回复我，详细评价一下',
                        video=asdict(video), analysis=asdict(obs), row={'id':'first'}, rule={})
        self.chat = SimpleNamespace(
            config=self.cfg, state=BotState(str(Path(temp.name)/'chat.json')),
            _uid_blocked=Mock(return_value=False), ai=SimpleNamespace(available=lambda: True),
            _generate_chat_reply=AsyncMock(return_value='窗台放着花盆。'),
            _comment_image_context=AsyncMock(return_value=''),
            _finalize_reply=lambda text, **kw: (True, 'ok', text),
            client=SimpleNamespace(send_comment_reply_guarded=AsyncMock(return_value=({},False)),
                                   like_comment=AsyncMock(), get_video_meta=AsyncMock(), uid=1000),
            log=Mock(), _is_interactive_done=lambda key:False,
            _send_admin_command_comment_reply=AsyncMock(return_value=False),
            _comment_answered_key=lambda aid,parent:f'{aid}:{parent}')
        self.publisher = SimpleNamespace(_execute_comment_rule=AsyncMock(), _analyze_if_needed=AsyncMock())
        hook = patch.object(av,'publisher_for',return_value=self.publisher)
        hook.start()
        self.addCleanup(hook.stop)

    async def initial(self):
        self.q.enqueue(self.src)
        j=self.q.claim()
        await av._run_job(self.chat, self.q, j, {})
        return j

    async def test_reply_only_actual_worker_and_recovery(self):
        job=await self.initial()
        self.assertEqual(job['status'],'done')
        self.assertIn('详细评价',self.chat._generate_chat_reply.await_args.kwargs['context'])
        await av._run_job(self.chat,self.q,job,{})
        self.chat.client.send_comment_reply_guarded.assert_awaited_once()
        self.chat.client.like_comment.assert_not_awaited()
        self.publisher._execute_comment_rule.assert_not_awaited()

    async def test_thread_reuse_and_scope(self):
        job=await self.initial()
        self.chat._generate_chat_reply.reset_mock()
        result=await av.thread_reply(self.chat,'11',22,33,job['bvid'],'那窗台上有什么？',160)
        self.assertEqual(result,'窗台放着花盆。')
        self.assertIn('一只小猫', self.chat._generate_chat_reply.await_args.kwargs['context'])
        for u,a,r,b in [('12',22,33,job['bvid']),('11',12,33,job['bvid']),
                        ('11',22,34,job['bvid']),('11',22,33,'BV1TEST00022')]:
            self.assertEqual(await av.thread_reply(self.chat,u,a,r,b,'追问，窗台上有什么？',160),d.MISSING)
        self.assertIn('没听清',await av.thread_reply(self.chat,'11',22,33,job['bvid'],'0:20 说了什么？',160))
        self.chat._generate_chat_reply.assert_awaited_once()
        self.publisher._analyze_if_needed.assert_not_awaited()

    async def test_repeated_question_gets_public_turns_in_this_thread_only(self):
        source=await self.initial()
        row=dict(action='comment_auto_reply',aid=22,root_id=33,uid='11',parent_id=44,
                 bvid=source['bvid'],time=source['created_at'],incoming='说说窗边那只',reply='有一只小猫')
        self.chat.state.data['history']=[row,dict(row,uid='22',incoming='另一用户'),
            dict(row,action='dm_auto_reply',incoming='私人聊天'),dict(row,root_id=70,incoming='隔壁楼')]
        await d.answer_again(self.chat,source,'那它呢？',160)
        context=self.chat._generate_chat_reply.await_args.kwargs['context']
        self.assertIn('说说窗边那只',context)
        for word in ('另一用户','私人聊天','隔壁楼'):self.assertNotIn(word,context)
        self.assertIsNotNone(d.previous({'a':dict(source,status='working')},'11',22,33,source['bvid']))

    async def test_at_followup_not_another_download_or_top_level_comment(self):
        job=await self.initial()
        row={'id':'second','user':{'mid':'11'},'item':{'type':'video','subject_id':22,
             'root_id':33,'source_id':44,'uri':'https://www.bilibili.com/video/'+job['bvid'],
             'source_content':'追问，窗台上有什么？'}}
        await av.enqueue_invitation(self.chat,row,{})
        follow=self.q.claim()
        self.assertEqual(follow['follow_source'],'first')
        await av._run_job(self.chat,self.q,follow,{})
        self.assertEqual(follow['status'],'done')
        self.assertEqual(self.chat.client.send_comment_reply_guarded.await_count,2)
        self.publisher._analyze_if_needed.assert_not_awaited()
        self.publisher._execute_comment_rule.assert_not_awaited()
        self.chat.client.get_video_meta.assert_not_awaited()

    async def test_expired_unconfirmed_wrong_video_or_no_evidence(self):
        j=await self.initial()
        self.assertIsNotNone(d.previous({'a':j},'11',22,33,j['bvid']))
        for bad in [dict(status='unknown'),dict(phase='prepared'),dict(analysis={}),
                    dict(created_at=(datetime.now()-timedelta(days=8)).isoformat()),
                    dict(video={'bvid':'BV1TEST00022','aid':22})]:
            self.assertIsNone(d.previous({'a':dict(j,**bad)},'11',22,33,j['bvid']))
        j['analysis']['vision_text']=''
        self.assertIn('没有足够',await d.answer_again(self.chat,j,'后来呢',160))

    async def test_modes_and_unsubstantiated_easter_egg(self):
        flags=d.modes('只回原楼，详细说说彩蛋')
        self.assertTrue(all(flags[k] for k in ('only','detail','egg')))
        self.assertFalse(d.modes('他说“只回复我”')['only'])
        self.assertFalse(d.modes('来看一下')['only'])
        obs=d.unpack(self.src['analysis'])
        self.assertIn('不能确认',d.checked_answer('找彩蛋','花盆肯定是作者故意埋的彩蛋！',obs,flags))
        self.assertEqual(d.checked_answer('找彩蛋','我留意到花盆。',obs,flags),'我留意到花盆。')

    async def test_followup_does_not_recycle_a_single_vision_error(self):
        source=await self.initial()
        source['analysis'].update(vision_text='绿衣人手里有一个球，旁边是一块广告牌。',
                                  premium_vision_text='小白托起能量球，镜头里是月光医院宣传单。',
                                  summary='小白托起能量球，旁边是月光医院宣传单。')
        for question,draft,boundary in [('谁托起能量球？','小白托起能量球。','没认准'),
                  ('上面写着什么？','是月光医院宣传单。','没看清'),
                  ('那里的大字呢？','日文字符很醒目。','没看清')]:
            self.chat._generate_chat_reply.return_value=draft
            self.assertIn(boundary,await d.answer_again(self.chat,source,question,160))
        source['analysis']['vision_text']='小白托起能量球。'
        self.chat._generate_chat_reply.return_value='小白托起能量球。'
        self.assertIn('没认准',await d.answer_again(self.chat,source,'谁托起能量球？',160))
        source['analysis']['subtitle_text']='小白托起能量球。'
        self.assertEqual(await d.answer_again(self.chat,source,'谁托起能量球？',160),'小白托起能量球。')

    async def test_sampling_ordinals_are_not_source_video_frames(self):
        obs=d.unpack(self.src['analysis'])
        obs.vision_text='第10帧出现漩涡。'
        reply=d.checked_answer('详细评价','第10帧出现漩涡。',obs,d.modes('详细评价'))
        self.assertIn('抽样画面',reply)
        self.assertNotIn('第10帧',reply)
