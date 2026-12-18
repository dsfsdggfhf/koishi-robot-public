"""Public comments and video answers only. No live platform or model requests."""
import json
from types import SimpleNamespace
from unittest import TestCase

from bili_social_bot import frame_ocr as ocr, scene_checks as scene, video_quality as quality
from bili_social_bot.video_dialogue import checked_answer
from bili_social_bot.media import MediaAnalysis, _compact_evidence
from bili_social_bot.bili_client import VideoItem
from bili_social_bot.state import _history_safe_item


class ScreenReadings(TestCase):
    def setUp(self):
        self.item = VideoItem('BV1TEST00011',1,'窗边的花盆',duration=50)
        self.a = MediaAnalysis(self.item.bvid,self.item.title,vision_text='花盆左边竖着一行小字。')
        self.a.image_paths = ['frames/frame_1.jpg','frames/frame_2.jpg']
        self.ev = quality.evidence(self.item,self.a)

    def test_vertical_wording_must_survive_local_reading(self):
        bad = '中央树干上竖着「东方幻想郷」，像是刻进去的一样。'
        self.a.vision_text = self.a.premium_vision_text = self.a.summary = bad
        self.a.subtitle_text = '东方幻想郷'
        self.a.title = '东方幻想郷'
        self.assertFalse(quality.supported(bad,self.a,self.ev))
        self.assertNotIn('东方幻想郷',_compact_evidence(self.a).partition('【字幕摘录】')[0])
        self.a.screen_lines = {'frame_2':'東方蓬萊居'}
        self.assertTrue(scene.visual_issue('「东方幻想郷」真有气势呀。',self.a))
        self.assertTrue(scene.visual_issue(bad,self.a))
        self.assertFalse(scene.visual_issue('中央竖着「东方蓬莱居」。',self.a))
        self.assertTrue(scene.visual_issue('竖着东方幻想郷。',self.a))
        self.assertFalse(scene.visual_issue('小猫竖着耳朵听。',self.a))

    def test_number_not_inferred_from_visual_votes(self):
        bad = '橙色的“837”也一直留在人物腿边。'
        self.a.vision_text = self.a.premium_vision_text = self.a.summary = bad
        for text in (bad,'橙色的837留在腿边。','那个837有点显眼。','是837。','“837”','画面里有８３７。'):
            self.assertTrue(scene.visual_issue(text,self.a),text)
        self.a.screen_lines={'frame_1':'37'}
        self.assertFalse(scene.visual_issue('角落里的“３７”。',self.a))
        self.assertTrue(scene.visual_issue(bad,self.a))
        self.assertNotEqual(checked_answer('是什么数字？','837',self.a,{}),'837')
        self.assertEqual(checked_answer('是什么数字？','37',self.a,{}),'37')

    def test_numbers_have_strict_boundaries(self):
        for source in ('837','370','3.7','3  7','37.1','03:37','37³','3\n7'):
            self.a.screen_lines={'frame_1':source}
            self.assertTrue(scene.visual_issue('画面数字是37。',self.a),source)
        self.a.screen_lines={'a':'93'}
        self.assertTrue(scene.visual_issue('数量标到9³。',self.a))
        self.a.screen_lines={'a':'9³'}
        self.assertFalse(scene.visual_issue('数量标到9³。',self.a))

    def test_time_and_score_on_same_frame(self):
        claim='结算停在02:33.4、73650分。'
        self.a.screen_lines={'frame_1':'02：33．4','frame_2':'得分73650'}
        self.assertTrue(scene.visual_issue(claim,self.a))
        self.a.screen_lines={'frame_3':'用时02：33·4\n得分73650'}
        self.assertFalse(scene.visual_issue(claim,self.a))
        self.assertTrue(scene.visual_issue('结算停在02:33.5、73650分。',self.a))
        self.assertTrue(scene.visual_issue('得分是736。',self.a))
        self.assertTrue(scene.visual_issue(claim,self.a,focused=True))

    def test_title_can_name_grid_but_not_printed_words(self):
        self.a.title='黑白动画 10x10'
        self.assertFalse(scene.visual_issue('10×10套娃这个点子挺有意思。',self.a))
        self.assertTrue(scene.visual_issue('屏幕上写着“10×10”。',self.a))
        self.assertTrue(scene.visual_issue('封面上竖着「黑白动画」。',self.a))

    def test_speech_not_used_for_printed_words(self):
        self.a.audio_text='小猫说今天下雨了。'
        self.assertFalse(scene.visual_issue('画面里小猫说“今天下雨了”。',self.a))
        self.assertTrue(scene.visual_issue('画面里小猫说“明天下雨”。',self.a))
        self.assertTrue(scene.visual_issue('门牌上印着“今天下雨了”。',self.a))

    def test_title_and_duration_in_other_sentences(self):
        self.assertFalse(scene.visual_issue('右下角闪过一只猫。标题里的“花盆”原来在这儿。',self.a))
        self.assertTrue(scene.visual_issue('标题里的“茶壶”很有意思。',self.a))
        self.assertFalse(scene.visual_issue('画面停了几秒。38秒就把故事讲完了。',self.a))
        self.assertTrue(scene.visual_issue('结算得分有八位数，12345678。',self.a))

    def test_unrelated_sentence_survives_but_not_dangling_reference(self):
        source='右下角标着「神秘花园」。几组画面都停在这里。花盆左边有雨滴。'
        self.assertEqual(quality.clean_draft(source,self.a,self.ev),'花盆左边有雨滴。')

    def test_ocr_passes_combine_within_the_same_frame_only(self):
        buf=[json.dumps(v) for v in ('花 盆|37|3 7|@name','02:33.4','37|73650|1234567')]
        merged=ocr._merge_lines(['a','b','a'],buf)
        self.assertEqual(merged,{'a':'花盆\n37\n3 7\n73650','b':'02:33.4'})
        self.assertEqual(ocr._merge_lines(['a'],buf),{})
        self.assertFalse(ocr._layers(SimpleNamespace(vision_text='普通风景',premium_vision_text=''),['unneeded']))


class CommentStyle(TestCase):
    def setUp(self):
        self.item=VideoItem('BV1TEST00011',1,'花盆')
        self.recent=[dict(action='comment_sent',style_marks=['interjection','glance','sweat'])]

    def style(self,text,prev=None):
        return quality.plain_style(text,self.item,self.recent if prev is None else prev)

    def test_cooldown_uses_successful_comments_only(self):
        text='花盆一歪，咦，猫爪从底下冒了出来。'
        skipped=[dict(action='comment_blocked')]*10
        sent=[dict(action='comment_sent')]*6
        self.assertNotIn('咦',self.style(text,self.recent+skipped+sent[:-1]))
        self.assertEqual(self.style(text,self.recent+sent),text)
        self.assertEqual(self.style('咦，花盆一歪，欸，猫跳开了。',[]),'咦，花盆一歪，猫跳开了。')

    def test_keep_verbatim_quotes_and_sticker_names(self):
        text='小猫说“咦，我忍不住多看了两眼。”[咦，惊讶]咦，它又回头了。'
        self.assertEqual(self.style(text),'小猫说“咦，我忍不住多看了两眼。”[咦，惊讶]它又回头了。')
        self.assertEqual(quality.style_marks(self.style(text)),[])

    def test_remove_detachable_reactions_preserving_content(self):
        self.assertEqual(self.style('猫爪露出来时，我都替小猫捏了把汗。花盆没掉下去。'),
                         '猫爪露出来。花盆没掉下去。')
        self.assertEqual(self.style('猫爪旁边有朵花。我会忍不住多看两眼这朵花！'),'猫爪旁边有朵花。')
        self.assertEqual(self.style('小猫不见了，恋恋忍不住多看了两眼，桌上只剩花盆。'),
                         '小猫不见了，桌上只剩花盆。')
        self.assertEqual(self.style('小猫不见了，我注意到，桌上只剩花盆。'),'小猫不见了，我注意到，桌上只剩花盆。')

    def test_second_gate_and_private_history(self):
        self.assertIn('glance',quality.style_marks('忍不住多看了那颗小爱心一眼。'))
        text='我替小猫捏把汗。'
        self.assertTrue(quality.repeated(text,self.recent))
        self.assertFalse(quality.repeated('他说“我替小猫捏把汗。”',self.recent))
        self.assertFalse(quality.repeated(text,[{'action':'comment_sent'}]))
        row=_history_safe_item(dict(action='comment_sent',text=text,style_marks=quality.style_marks(text)))
        self.assertEqual(row['style_marks'],['sweat'])
        self.assertNotIn(text,str(row))
        self.assertNotIn('小猫',quality.style_hint(quality.recent_marks([row])))
