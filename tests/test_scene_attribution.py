"""Offline checks for scene attribution, direct quotations and repeated reactions."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from bili_social_bot import frame_ocr as ocr, scene_checks as scene, video_quality as quality
from bili_social_bot.bili_client import VideoItem
from bili_social_bot.media import MediaAnalysis
from bili_social_bot.video_dialogue import checked_answer


class SceneAttribution(TestCase):
    def setUp(self):
        self.item = VideoItem('BV1TEST00011', 1, '关卡排行')
        self.a = MediaAnalysis(self.item.bvid, self.item.title, vision_text='绿色光点突然散开，出现提示。')
        self.a.image_paths = ['frames/frame_1.jpg', 'frames/frame_2.jpg']
        self.ev = quality.evidence(self.item, self.a)
        self.a.screen_lines = {'frame_001_01': '第一关花园\n准备开始',
                               'frame_002_01': '第二关山谷\n还有6秒结束'}

    def test_numbered_burst_frames_are_bounded_and_local(self):
        with TemporaryDirectory() as d:
            root = Path(d).resolve() / self.item.bvid / 'frames'
            root.mkdir(parents=True)
            valid = [root/'frame_001.jpg', root/'frame_001_01.jpg', root/'frame_001_02.jpg']
            invalid = [root/'frame_001_1.jpg', root/'frame_001_01_02.jpg', root/'frame_001_ab.jpg',
                       root/'frame_001_01.jpg.txt', root.parent/'frame_002_01.jpg']
            for path in valid + invalid:
                path.write_bytes(b'x')
            self.a.image_paths = [str(p) for p in valid + invalid]
            self.a.vision_text = '字幕'
            self.assertEqual(ocr.inputs(self.a,d), list(map(str,valid)))
            found = ocr._merge_lines([p.stem for p in valid],['"88"','"77"','"66"'])
            self.assertEqual(found['frame_001_02'],'66')
            self.assertEqual(found['frame_001_01'],'77')

    def test_section_and_prompt_must_share_frame(self):
        for label in ('花园那段', '在《花园》这段', '花园那一关', '《花园》里'):
            bad = label+'，光点散开，配上“还有6秒结束”的提示。'
            self.assertTrue(scene.visual_issue(bad,self.a))
            self.assertFalse(scene.visual_issue(bad.replace('花园','山谷'),self.a))
            self.assertFalse(quality.clean_draft(bad+'绿色光点突然散开。',self.a,self.ev))
        self.assertTrue(scene.visual_issue('花园那段，光点散开。提示还有6秒结束。', self.a))
        self.assertTrue(scene.visual_issue('6秒。', self.a, question='花园那段还剩多久？'))
        self.assertFalse(scene.visual_issue('花园那段，绿色光点散开。',self.a))
        self.assertTrue(scene.visual_issue('山谷那段，配上“还有16秒结束”的提示。',self.a))
        self.assertTrue(scene.visual_issue('山谷那段，配上“还有6秒结束”的提示。',self.a,focused=True))

    def test_trade_contradiction_rejects_entire_story(self):
        self.a.screen_lines = {'a':'用一个\n苹果跟你换'}
        bad = '绿色光点突然散开。从一张钱谈到两张。绿色光点又出现了。'
        self.a.vision_text += bad
        self.assertFalse(quality.clean_draft(bad,self.a,self.ev))
        self.assertTrue(scene.visual_issue('用香蕉跟你换。',self.a))
        self.assertFalse(scene.visual_issue('用一个苹果跟你换。',self.a))
        self.assertTrue(scene.visual_issue('用一个苹果跟你换。',self.a,focused=True))
        self.a.subtitle_text = '用一张钱来换。'
        self.assertFalse(scene.visual_issue('用一张钱来换。',self.a))
        self.assertTrue(scene.visual_issue('用两张钱来换。',self.a))
        self.assertFalse(scene.visual_issue('镜头切换成了金色。',self.a))

    def test_same_action_different_props(self):
        self.a.role_identity = dict(confirmed=['小红','小蓝'],assertion_aliases={'小红':['小红'],'小蓝':['小蓝','蓝蓝']})
        self.a.vision_text = '小蓝握着纸伞。小红握着一根长竹竿。'
        self.a.premium_vision_text = '金发少女握着长竹竿。'
        self.a.screen_lines = {'a':'不好啦'}
        bad = '蓝蓝握着长竹竿慌张冒出一句“不好啦”。'
        self.assertTrue(scene.visual_issue(bad,self.a))
        self.assertNotEqual(checked_answer('谁握着长竹竿？',bad,self.a,{}),bad)
        self.assertFalse(scene.visual_issue(bad.replace('蓝蓝','小红'),self.a))
        self.assertFalse(scene.visual_issue('蓝蓝握着纸伞。',self.a))
        self.assertTrue(scene.visual_issue('小蓝握着纸伞。',self.a,focused=True))

    def test_exact_quotes_and_paraphrases(self):
        self.a.subtitle_text = '好像正在上课呢\n时间过得真快'
        for bad in ('听到“上课啦”。','从“正在上课”到“时间过得好快”。',
                    '这首歌把“快要结束”和“还有6秒”连在一起。','读到“还有6秒完毕”。'):
            self.assertTrue(scene.visual_issue(bad,self.a),bad)
        self.assertFalse(scene.visual_issue('从“正在上课”到“时间过得真快”。',self.a))
        self.assertFalse(scene.visual_issue('读到“还有6秒结束”。',self.a))
        self.assertFalse(scene.visual_issue('像在上课一样，时间却过得很快。',self.a))
        self.assertFalse(scene.visual_issue('这趟车有点“手动挡”的意思。',self.a))

    def test_sentence_edges_preserve_stickers_and_quotes(self):
        self.assertEqual(list(scene.sentences('光点散开。[猫_啊！]写着“Hello!!”呢。')),
                         ['光点散开。','[猫_啊！]写着“Hello!!”呢。'])
        text = '绿色光点突然散开。[猫_啊！]那句“错误的台词”很好笑。'
        self.assertEqual(quality.clean_draft(text,self.a,self.ev),'绿色光点突然散开。')

    def test_recent_reaction_variants(self):
        for first,second in [('忍不住想多看一遍','忍不住多看了几眼'),
                             ('忍不住跟着看','忍不住专门看'),('很抓眼','特别抢眼'),
                             ('吸引眼球','抓眼睛'),('想多看一次','多看两眼')]:
            history = [dict(action='comment_sent',style_marks=quality.style_marks(first))]
            self.assertTrue(quality.repeated(second,history))
            self.assertFalse(quality.repeated('他说“'+second+'”。[猫_'+second+']',history))
            self.assertFalse(quality.repeated(second,history+[dict(action='comment_sent')]*6))

    def test_removal_keeps_grammar(self):
        history = [dict(action='comment_sent',style_marks=['attention','urge'])]
        self.assertEqual(quality.plain_style('光点散开，特别抢眼，猫却没动。',self.item,history),'光点散开，猫却没动。')
        self.assertEqual(quality.plain_style('我忍不住了。',self.item,history),'我忍不住了。')
        self.assertEqual(quality.plain_style('裙子很抢眼。',self.item,history),'裙子很抢眼。')

    def test_style_checked_before_rewrite(self):
        def prepare(text):
            return quality.prepare_draft(text,self.a,self.ev,self.item,['glance','attention'])
        self.assertFalse(prepare('绿色光点突然散开，忍不住想多看一遍。'))
        self.assertFalse(prepare('绿色光点突然散开，这个动作真抓眼。'))
        self.assertEqual(prepare('绿色光点突然散开，特别抢眼，猫却没动。'),'绿色光点突然散开，猫却没动。')
        self.assertFalse(scene.visual_issue('用键盘切换画面。',self.a))
        self.assertTrue(scene.visual_issue('花园那段，提示还有6秒。',self.a))
        self.a.screen_lines = {'a':'花园\n得分6'}
        self.assertTrue(scene.visual_issue('花园那段，提示还有6秒。',self.a))

    def test_conflicting_actor_in_second_view(self):
        self.a.role_identity = dict(confirmed=['小红','小蓝'])
        self.a.vision_text = '小红握着长竹竿。'
        self.a.premium_vision_text = '小蓝握着长竹竿。'
        self.assertTrue(scene.visual_issue('小红握着长竹竿。',self.a))
        self.a.subtitle_text = '小红握着长竹竿。'
        self.assertFalse(scene.visual_issue('小红握着长竹竿。',self.a))
        self.a.premium_vision_text = ''
        self.a.subtitle_text = '小蓝握着长竹竿。'
        self.assertTrue(scene.visual_issue('小红握着长竹竿。',self.a))
