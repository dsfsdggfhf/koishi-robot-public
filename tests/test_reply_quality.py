"""Offline regression cases. No user messages, remote calls or production state."""
from pathlib import Path
import json
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from bili_social_bot import media, operations, video_quality as quality
from bili_social_bot.ai import _comment_length_guidance
from bili_social_bot.bili_client import VideoItem
from bili_social_bot.bot import SocialBot
from bili_social_bot.chat_bot import InteractiveChatBot
from bili_social_bot.media import MediaAnalysis, MediaAnalyzer
from bili_social_bot.state import _history_safe_item


class VideoChecks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.item=VideoItem("BV1TEST00011",1,"小剧场",duration=38)
        self.a=MediaAnalysis(self.item.bvid,self.item.title,
                             image_paths=['cover.jpg','page_first_frames/page_001.jpg'])
        self.frames=[f'frames/frame_{i:03d}.jpg' for i in range(12)]
        self.a.vision_text="吧台上原本有三只杯子，桌面只剩一只杯子和一只手。"
        self.line="最后我还在数吧台上到底少了几只杯子，怎么桌面上只剩一只手啦？"

    def test_real_frame_budget_and_floor(self):
        self.assertFalse(quality.evidence(self.item,self.a).usable)
        self.a.image_paths.extend(self.frames)
        for title in ('MMD', '弹幕游戏攻略', '音乐演奏'):
            self.item.title=title
            self.assertEqual(quality.evidence(self.item,self.a).limit,150)
        self.a.vision_text += '吧台边的女孩拿起纸花放在桌面上。窗前的小猫伸出爪子碰了碰纸花。'
        for title, limit in [('MMD',650), ('弹幕游戏攻略',700), ('音乐演奏',550)]:
            self.item.title=title
            self.assertEqual(quality.evidence(self.item,self.a).limit,limit)
        self.item.duration=12
        self.assertEqual(quality.evidence(self.item,self.a).limit,150)
        self.item.duration=800
        self.a.subtitle_text='有一段重复的对话。'*80
        self.assertEqual(quality.evidence(self.item,self.a).limit,650)
        self.item.duration=1200
        self.a.subtitle_text=''.join(f'杯子放在第{i}个格子里。' for i in range(200))
        self.assertEqual(quality.evidence(self.item,self.a).limit,700)
        self.assertEqual(quality.evidence(self.item,self.a,110).limit,110)
        self.assertNotIn('260',_comment_length_guidance(80))
        self.assertIn('80',_comment_length_guidance(80))

    def test_no_cover_only_comment_or_unsupported_sound(self):
        ev=quality.evidence(self.item,self.a)
        self.assertFalse(quality.clean_draft(self.line,self.a,ev))
        self.a.subtitle_text='吧台边这几只杯子是我今天买回来的。'
        ev=quality.evidence(self.item,self.a)
        self.assertFalse(quality.supported(self.line,self.a,ev))
        self.a.image_paths.extend(self.frames)
        ev=quality.evidence(self.item,self.a)
        self.assertFalse(quality.supported('听见钢琴声了。',self.a,ev))
        self.assertFalse(quality.supported('角色识别结论显示这是谁。',self.a,ev))
        self.assertEqual(quality.clean_draft('咦，这几只杯子怎么不见了？',self.a,ev),'这几只杯子怎么不见了？')

    def test_role_veto_keeps_independent_grounded_sentence(self):
        self.a.role_identity={'blocked_aliases':['灵梦']}
        self.a.image_paths.extend(self.frames)
        ev=quality.evidence(self.item,self.a)
        self.assertEqual(quality.clean_draft('灵梦在倒茶。'+self.line,self.a,ev),self.line)
        self.assertFalse(quality.clean_draft('灵梦在吧台倒茶。',self.a,ev))
        self.assertTrue(media._comment_quality(self.line,self.a,ev.limit))
        bot=SocialBot.__new__(SocialBot)
        bot.config=SimpleNamespace(data={'koishi_lyrics':{'enabled':True,'force_for_comments':True}})
        rule={'comment_strategy':'ai_or_template'}
        self.assertFalse(bot._render_comment_text(self.item,rule,['随便夸夸'],self.a))
        self.a.comment_draft=self.line
        final=bot._render_comment_text(self.item,rule,[],self.a)
        self.assertEqual(final,self.line)
        self.assertTrue(quality.repeated(final+'[微笑]',[{'action':'comment_sent','comment_signature':quality.body_signature(self.line)}]))

    def test_concrete_operation_does_not_need_a_stock_keyword(self):
        from bili_social_bot.safety import validate_comment
        text="这三只杯子我明明一只一只数过了，怎么吧台上只剩一只手啦？"
        hits=quality.detail_hits(text,self.a)
        self.assertGreaterEqual(hits,2)
        self.assertTrue(validate_comment(text,[],require_marker=False,matched_details=hits)[0])
        self.assertFalse(validate_comment(text,['吧台'],require_marker=False,matched_details=hits)[0])
        self.assertFalse(validate_comment('三只杯子',[],require_marker=False,matched_details=hits)[0])

    def test_question_and_missing_evidence(self):
        for question in ('3:32','3：32','3分32秒','03:32','212秒','00:03:32'):
            self.assertEqual(quality.focus_seconds(question),212)
        self.assertIsNone(quality.focus_seconds('看第3集了吗？'))
        self.assertIsNone(quality.focus_seconds('3:93'))
        q='3分32秒说了什么'
        self.assertIn('没到',quality.question_context(q,self.a,38)[1])
        self.a.audio_text="开头别的台词，不是这段话。"
        self.assertIn('没听清',quality.question_context(q,self.a,254)[1])
        self.assertFalse(quality.corroborated_speech('识别凭空多出一句话',self.a))
        self.a.focus_audio=quality.corroborated_speech('开头别的台词',self.a)
        self.a.focus_seconds=212
        self.assertIn('开头别的台词',quality.question_context(q,self.a,254)[0])
        self.assertIn('没找到',quality.question_context('出自哪一集？',self.a,254)[1])
        self.a.metadata_text='改编自某书'
        self.assertIn('先回答出处',quality.question_context('原作是什么？',self.a,254)[0])

    def test_ffmpeg_fallback_and_cache_partition(self):
        tool=self.root/'ffmpeg-bundled.exe'
        tool.touch()
        with patch('shutil.which',return_value=None),patch.object(media,'_ffmpeg_capable',return_value=True),patch.dict('sys.modules',
                {'imageio_ffmpeg':SimpleNamespace(get_ffmpeg_exe=lambda:str(tool))}):
            self.assertEqual(media._find_tool('ffmpeg',str(self.root/'missing.exe')),str(tool))
            self.assertFalse(media._find_tool('ffprobe'))
            with patch.object(media.subprocess,'run',return_value=SimpleNamespace(stderr=b'Duration: 00:15:05.80,')):
                self.assertAlmostEqual(media._probe_duration_seconds(str(tool),'test.mp4'),905.8)
            key=lambda cfg:media._analysis_cache_key(self.item,cfg,"text","vision")
            self.assertNotEqual(key({}),key({'focus_seconds':12}))
            self.assertNotEqual(key({'focus_seconds':12}),key({'focus_seconds':31}))

    async def test_actual_pipeline_no_generic_or_extra_calls(self):
        cfg={'enabled':True,'cache_dir':str(self.root),'generate_comment':True,'analyze_cover':False,
             'use_page_first_frames':False,'use_subtitles':True,'use_ai_conclusion':False,
             'use_video_tags_for_character_recognition':False,'analyze_images':False,
             'transcribe_audio':False,'extract_keyframes':False,'character_vote_enabled':False,
             'analysis_cache_enabled':False,'summarize':False,'generate_share_reason':False,
             'comment_max_length':700,'adaptive_comment_length_enabled':True,'max_keyframes':60}
        ai=SimpleNamespace(model='offline',vision_model='offline',available=lambda:True,
            generate_comment=AsyncMock(return_value=''),analyze_video_text=AsyncMock(return_value={}))
        analyzer=MediaAnalyzer(cfg,ai)
        analyzer._try_music_fingerprint=AsyncMock()
        client=SimpleNamespace(get_subtitle_text=AsyncMock(return_value=''))
        a=await analyzer.analyze(client,self.item)
        self.assertFalse(a.comment_draft)
        ai.analyze_video_text.assert_not_awaited()
        ai.generate_comment.assert_not_awaited()
        line='字幕里那句把这几只杯子都送你了，怎么读着像在把自己的小秘密也交出去呀？'
        client.get_subtitle_text.return_value='把这几只杯子都送你了，里面藏着我的小秘密。'
        ai.analyze_video_text.return_value={'comment':line}
        a=await analyzer.analyze(client,self.item)
        self.assertEqual(a.comment_limit,100)
        self.assertEqual(ai.analyze_video_text.await_args.kwargs['comment_max_len'],100)
        self.assertEqual(a.comment_draft,line)
        ai.generate_comment.assert_not_awaited()

    async def test_chat_does_not_decorate_corrections_or_emotes(self):
        chat=InteractiveChatBot.__new__(InteractiveChatBot)
        chat.ai=SimpleNamespace(available=Mock(side_effect=AssertionError('no generation expected')))
        chat.config=SimpleNamespace(forbidden_words=[],ai_marker='',require_ai_marker=False)
        chat.touhou=SimpleNamespace(review_outbound_text=lambda reply,item: SimpleNamespace(ok=True,text=reply))
        chat._strip_blocked_text_emotes=lambda s:s
        chat._maybe_lyric_opener=Mock(side_effect=AssertionError('no lyrics expected'))
        for text in ('[微笑]'*3,'你又认错人了。','简短一点','谢谢啦'):
            answer=await chat._generate_chat_reply(text,'现场',100)
            self.assertTrue(0<len(answer)<35)
            self.assertNotIn('？',answer)
            self.item.desc=text
            ok,_,safe=chat._finalize_reply(answer,channel='reply',fake_item=self.item,max_len=100,is_comment=True)
            self.assertTrue(ok)
            self.assertEqual(safe,answer)

    def test_metrics_survive_redaction_without_bodies(self):
        event={'action':'comment_auto_reply','incoming':'[微笑]','reply':'嘿嘿～'}
        safe=_history_safe_item(event)
        self.assertEqual(_history_safe_item(safe),safe)
        self.assertEqual(safe['reply_intent'],'emote')
        self.assertNotIn('嘿嘿',json.dumps(safe,ensure_ascii=False))
        state=self.root/'state.json'
        state.write_text(json.dumps({'history':[dict(action='comment_sent',time='2026-12-14T10:00:00',
            text='不该写入的内容',comment_chars=37,comment_limit=80,video_frames=7)]}),encoding='utf8')
        from datetime import datetime
        report=operations.quality_review({'state_file':str(state)},self.root/'sample.md',now=datetime(2026,12,14,12))
        data=report.read_text('utf8')
        self.assertIn('正文 37 字',data)
        self.assertNotIn('不该写入',data)
