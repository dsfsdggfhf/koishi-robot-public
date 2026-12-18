"""Local-only checks for ordinary comments and follow-up questions."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from bili_social_bot import frame_ocr, scene_checks as scenes, video_dialogue, video_quality as quality
from bili_social_bot.bili_client import VideoItem
from bili_social_bot.media import MediaAnalysis, _compact_evidence


class EvidenceTests(TestCase):
    def setUp(self):
        self.item = VideoItem('BV1TEST00011', 22, '漫画', duration=45)
        self.a = MediaAnalysis(self.item.bvid, self.item.title, vision_text='一只小猫走进门口，结果花盆打翻了。')
        self.a.image_paths = [f'frames/frame_{i}.jpg' for i in range(5)]
        self.ev = quality.evidence(self.item, self.a)

    def test_repeated_model_descriptions_are_not_independent(self):
        claim = '布欧举起光球。'
        self.a.vision_text = self.a.premium_vision_text = self.a.summary = claim
        self.a.ai_conclusion_text = self.a.metadata_text = claim
        self.assertFalse(quality.supported(claim, self.a, self.ev))
        self.a.subtitle_text = '布欧停下来，沙鲁举起光球。'
        self.assertTrue(scenes.visual_issue(claim, self.a))
        self.assertFalse(scenes.visual_issue('沙鲁举起光球。', self.a))
        self.assertTrue(scenes.visual_issue('沙鲁举起光球。', self.a, focused=True))
        self.a.subtitle_text = '布欧可能举起光球。'
        self.assertTrue(scenes.visual_issue(claim, self.a))

    def test_confirmed_role_still_needs_same_action(self):
        self.a.role_identity = dict(confirmed=['小蓝'], assertion_aliases={'小蓝':['小蓝','蓝蓝']})
        self.a.vision_text = '小蓝回头，旁边的人举起花盆。'
        self.assertTrue(scenes.visual_issue('蓝蓝举起花盆。', self.a))
        self.a.vision_text = '小蓝举起花盆。'
        self.assertFalse(scenes.visual_issue('蓝蓝举起花盆。', self.a))
        self.assertTrue(scenes.visual_issue('小蓝放出花瓣。', self.a))

    def test_skip_verb_phrases_and_keep_visible_changes(self):
        for part in ('冲出去放出一道光。','紫色圆球跟着甩出。','图鉴下一页换成了另一种配色。'):
            self.assertFalse(scenes.visual_issue(part,self.a))
            self.assertFalse(scenes.only_appearance(part,self.a))
        self.assertTrue(scenes.only_appearance('这幅画的配色很漂亮。',self.a))
        self.a.vision_text = '静止的插画。'
        self.assertFalse(scenes.only_appearance('这幅画的配色很漂亮。',self.a))

    def test_screen_letters_need_local_evidence(self):
        bad = '宣传单上写着“宠物医院”。'
        self.a.vision_text = self.a.premium_vision_text = bad
        self.a.subtitle_text = '宠物医院。'
        self.assertTrue(scenes.visual_issue(bad,self.a))
        self.assertTrue(scenes.visual_issue('宠物医院的宣传单。',self.a))
        self.a.screen_lines = {'frame_3':'永远亭\nBIGBANG\nWoWoW'}
        self.assertTrue(scenes.visual_issue('画面中有日文大字。',self.a))
        self.assertFalse(scenes.visual_issue('门口的招牌写着“永远亭”。',self.a))
        self.assertTrue(scenes.visual_issue('招牌写着“永远亭”。',self.a,focused=True))
        self.assertFalse(scenes.visual_issue('字幕是“宠物医院”。',self.a))
        self.assertTrue(scenes.visual_issue('字幕是“宠物乐园”。',self.a))
        self.assertNotIn('BIGBANG',_compact_evidence(self.a))
        self.assertNotIn('BIGBANG',self.a.evidence)

    def test_discard_dependent_reaction_only(self):
        text = '招牌写着“宠物医院”。这下小猫走进门口就说得通了。'
        self.assertFalse(quality.clean_draft(text,self.a,self.ev))
        self.assertEqual(quality.clean_draft(text+'小猫走进门口。',self.a,self.ev),'小猫走进门口。')
        for line in ('全程站在画面中央。','第5帧有只小猫。'):
            self.assertTrue(scenes.visual_issue(line,self.a))

    def test_observations_preserve_payoff_in_order(self):
        source = '布欧举起光球。' + '卡片上有花纹。'*20 + '小猫走进门口。结果花盆打翻了。'
        value = scenes.observations(source,self.a,28)
        self.assertIn('小猫走进门口。 结果花盆打翻了。',value)
        self.assertNotIn('布欧',value)
        self.assertLessEqual(len(value),28)

    def test_local_reader_uses_only_bounded_cached_video_frames(self):
        with TemporaryDirectory() as t:
            root = Path(t).resolve()/self.item.bvid/'frames'
            root.mkdir(parents=True)
            paths = [root/f'frame_{i}.jpg' for i in range(18)]+[root/'cover.jpg',root.parent/'frame_55.jpg']
            for p in paths:p.write_bytes(b'x')
            self.a.image_paths = list(map(str,paths))
            found = frame_ocr.inputs(self.a,t)
            self.assertEqual(len(found),12)
            self.assertTrue(set(found)<=set(self.a.image_paths[:-2]))
            self.a.bvid = '../something'
            self.assertFalse(frame_ocr.inputs(self.a,t))

    @patch('bili_social_bot.video_quality.current_morph',return_value='fumo')
    def test_limit_suffix_and_keep_actual_plush_references(self,_):
        cfg = dict(allow_fumo_suffix=True, fumo_sentence_probability=1)
        text = '花盆倒了！'
        self.assertEqual(quality.plain_style('花盆倒了fumofumo！',self.item,[]),text)
        self.assertEqual(quality.body_signature(text),quality.body_signature('花盆倒了fumo！'))
        with patch.object(quality.random,'random',return_value=0):
            self.assertEqual(quality.occasional_suffix(text,cfg,[]),'花盆倒了fumo！')
            history = [dict(action='comment_sent',fumo_suffix=True)]+[dict(action='comment_sent')]*3
            self.assertEqual(quality.occasional_suffix(text,cfg,history),text)
            self.assertEqual(quality.occasional_suffix('有点心疼。',cfg,[]),'有点心疼。')
        with patch.object(quality.random,'random',return_value=.13):
            self.assertEqual(quality.occasional_suffix(text,cfg,[]),text)
        self.item.title = '毛绒玩偶'
        self.assertEqual(quality.plain_style('怀里抱着fumo。',self.item,[]),'怀里抱着fumo。')

    def test_read_two_real_same_thread_turns_without_persisting_them(self):
        chat = SimpleNamespace(state=SimpleNamespace(data={'history':[]}))
        source = dict(uid='1',aid=2,root=3,parent=3,bvid=self.item.bvid,created_at='2020-01-01')
        for i in range(4,7):
            video_dialogue.remember_public(chat,'1',2,3,self.item.bvid,i,'问'+str(i),'答'+str(i))
        video_dialogue.remember_public(chat,'1',2,8,self.item.bvid,7,'别的楼','其他')
        chat.state.data['history'].append(dict(chat._video_turns[0],incoming='[文本已脱敏]',reply='旧占位'))
        self.assertEqual(video_dialogue._recent(chat,source),'追问 问5\n旧答 答5\n追问 问6\n旧答 答6\n')
        self.assertEqual(len(chat.state.data['history']),1)
        chat._video_turns = []
        self.assertEqual(video_dialogue._recent(chat,source),'')
