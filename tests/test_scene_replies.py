"""No network or live state. Exercise frame budgets, focus and follow-ups."""
import json
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, AsyncMock
from types import SimpleNamespace

from bili_social_bot import media, scene_selection as scenes, video_quality as quality, reply_style, operations
from bili_social_bot.bili_client import VideoItem
from bili_social_bot.state import _history_safe_item


class SceneTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.item=VideoItem('BV1TEST00012',1,'小剧场',duration=54)
        self.frames=[str(self.root/'frames'/f'frame_{i:03}.jpg') for i in range(14)]
        (self.root/'frames').mkdir()
        self.a=media.MediaAnalysis(self.item.bvid,self.item.title,image_paths=self.frames,
                                   vision_text='三只杯子摆在吧台上，下一幅只剩一只杯子，手指从吧台后面伸出来。')

    def test_change_pair_and_timeline_fit_existing_budget(self):
        from PIL import Image
        for i,p in enumerate(self.frames):
            Image.new('RGB',(64,48),'navy' if i<10 else 'yellow').save(p)
        picked=scenes.highlights(self.frames,6)
        self.assertEqual(len(picked),6)
        self.assertEqual(picked,sorted(picked))
        self.assertTrue(set(self.frames[i] for i in (0,9,10,13)).issubset(picked))
        cfg=dict(storyboard_enabled=True,storyboard_min_frames=8,storyboard_segments=2,
                 storyboard_frames_per_segment=4,storyboard_model_image_cap=8,storyboard_detail_images=6)
        analyzer=media.MediaAnalyzer(dict(cfg,cache_dir=str(self.root)),None)
        sources={}
        boards=analyzer._build_storyboards(self.item.bvid,self.frames,cfg,sources)
        selected=media._vision_images_for_model(['cover.jpg',*self.frames],boards,cfg)
        self.assertEqual(len(boards),2)
        self.assertEqual(len(selected),8)
        self.assertTrue(set(self.frames[9:11]).issubset(scenes.covered(selected,sources)))
        ordered=scenes.chronological(selected,self.frames,sources)
        self.assertLess(ordered.index(boards[0]),4)
        self.assertGreaterEqual(ordered.index(boards[1]),4)
        self.assertEqual(ordered[0],self.frames[0])
        self.assertEqual(ordered[-1],self.frames[-1])
        self.assertTrue(all(media._valid_jpeg(p) for p in self.frames))

    def test_missing_jpeg_or_vision_no_long_comment(self):
        for name in self.frames:
            Path(name).write_bytes(b'incomplete')
        self.assertFalse(media._valid_jpeg(self.frames[0]))
        self.a.described_frames=0
        self.assertFalse(quality.evidence(self.item,self.a).usable)
        self.a.subtitle_text='我们今天一起来收拾吧台上的杯子。'
        self.a.audio_text=self.a.subtitle_text
        ev=quality.evidence(self.item,self.a)
        self.assertEqual(ev.limit,100)
        self.assertLess(ev.words,20)
        self.assertFalse(quality.clean_draft('最后吧台上只剩一只杯子。',self.a,ev))
        self.a.described_frames=2
        self.assertEqual(quality.evidence(self.item,self.a).limit,100)
        self.a.described_frames=12
        self.a.vision_text=''
        self.assertEqual(quality.evidence(self.item,self.a).limit,100)

    def test_genre_and_uninformative_sentences(self):
        for title,topic,phrase in [('搞笑小剧场','comedy','笑点'),('游戏实况','game','操作'),
                                   ('演奏','music','歌词'),('手书','story','呼应'),('小动画','story','呼应'),('日常','other','细节')]:
            self.item.title=title
            ev=quality.evidence(self.item,self.a)
            self.assertEqual(ev.topic,topic)
            self.assertIn(phrase,ev.instruction())
        self.a.vision_text+='气氛特别好看。'
        self.assertFalse(quality.clean_draft('画面真的很用心，气氛特别好看。',self.a,ev))
        self.assertEqual(quality.clean_draft('♪\n歌词占位\n♪\n咦，这三只杯子怎么少了两只？',self.a,ev),
                         '这三只杯子怎么少了两只？')

    def test_focus_and_transcript(self):
        frames=[(210,'first'),(212,'target'),(214,'after')]
        self.assertEqual(media._focus_selection(frames,212,2),[frames[1]])
        self.assertEqual(media._focus_selection(frames,212,5),frames)
        self.assertEqual(quality.focus_seconds('第3分钟处谁来了'),180)
        self.assertIsNone(quality.focus_seconds('3分99秒'))
        self.a.subtitle_text='院子那棵樱花树已经开花了'
        self.assertTrue(quality.corroborated_speech('院子那棵樱花树',self.a))
        self.assertFalse(quality.corroborated_speech('院子那棵樱花树已经开花了还有很多小猫',self.a))

    def test_decoration_shares_one_budget(self):
        from bili_social_bot.emotes import EmoteSelector
        selector=EmoteSelector({'enabled':True})
        text='吧台上少了两只杯子，我低头数了一下，怎么连人都不见啦？'
        with patch.object(selector,'select',return_value=['[笑哭]','[微笑]']), \
             patch.object(selector,'_select_kaomoji',return_value=['QAQ','OwO']):
            self.assertEqual(selector.decorate_comment('谢谢啦。',self.item),'谢谢啦。')
            self.assertEqual(selector.decorate_comment(text+'[微笑]',self.item),text+'[微笑]')
            result=selector.decorate_comment(text,self.item)
            self.assertNotIn('QAQ',result)
            self.assertNotIn('[微笑]',result)

    def test_unusable_config_and_path_find_bundled_ffmpeg(self):
        files=[self.root/f'tool{i}.exe' for i in range(3)]
        for p in files:p.write_bytes(b'executable stub')
        with patch('shutil.which',return_value=str(files[1])),patch.dict('sys.modules',
                {'imageio_ffmpeg':SimpleNamespace(get_ffmpeg_exe=lambda:str(files[2]))}), \
                patch.object(media,'_ffmpeg_capable',side_effect=[False,False,True]) as probe:
            self.assertEqual(media._find_tool('ffmpeg',str(files[0])),str(files[2]))
            self.assertEqual(probe.call_count,3)
        with patch.object(media.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout=b'D.V... h264 abc\n')):
            self.assertFalse(media._ffmpeg_capable('stub',123,4))

    async def test_no_visual_result_means_no_comment_even_when_files_were_extracted(self):
        cfg={'enabled':True,'cache_dir':str(self.root),'generate_comment':True,'analyze_cover':False,
             'use_page_first_frames':False,'use_subtitles':False,'use_ai_conclusion':False,
             'use_video_tags_for_character_recognition':False,'analyze_images':True,'segmented_vision':False,
             'transcribe_audio':False,'extract_keyframes':True,'character_vote_enabled':False,
             'analysis_cache_enabled':False,'summarize':False,'generate_share_reason':False,
             'use_segment_download':False,'premium_vision_for_comment':False,'two_pass_recognition':False}
        ai=SimpleNamespace(model='mock',vision_model='mock',available=lambda:True,vision_available=lambda:True,
            describe_images=AsyncMock(return_value=''),analyze_video_text=AsyncMock(return_value={}))
        analyzer=media.MediaAnalyzer(cfg,ai)
        analyzer._find_jijidown_video=lambda *_:'mock.mp4'
        analyzer._extract_keyframes=AsyncMock(return_value=self.frames)
        analyzer._try_music_fingerprint=AsyncMock()
        analyzer._retry_keyframes_if_weak=AsyncMock(return_value=False)
        analyzer._run_character_premium_verify=AsyncMock()
        a=await analyzer.analyze(SimpleNamespace(),self.item)
        self.assertEqual(a.described_frames,0)
        self.assertEqual(a.comment_limit,0)
        ai.analyze_video_text.assert_not_awaited()

    def test_public_feedback_and_correction_scope(self):
        history=[]
        for minute,t in enumerate(('那是谁？','你认错人了','谢谢')):
            history.append(_history_safe_item(dict(action='comment_auto_reply',uid='101',aid=2,root_id=3,
                time=f'2026-12-10T12:0{minute}:00',incoming=t,reply='测试文字。')))
        self.assertTrue(reply_style.thread_correction(history,(2,3)))
        self.assertFalse(reply_style.thread_correction(history,(2,4)))
        self.assertFalse(reply_style.thread_correction(history,(1,3)))
        self.assertNotIn('你认错人了',json.dumps(history,ensure_ascii=False))
        path=self.root/'review.json'
        path.write_text(json.dumps({'history':history[:1]}),encoding='utf8')
        private=dict(history[0],action='dm_reply',reply='仅私信内容',incoming_signal='positive')
        (self.root/'chat_state.json').write_text(json.dumps({'history':history+[private]}),encoding='utf8')
        report=operations.quality_review({'state_file':str(path)},self.root/'review.md',
                                        now=datetime(2026,12,10,13)).read_text('utf8')
        self.assertIn('纠错 1',report)
        self.assertIn('公开回复 3 条',report)
        self.assertNotIn('仅私信内容',report)
        self.assertNotIn('测试文字',report)
