"""Synthetic conversation and video style checks. No network or real messages."""
import unittest
from types import SimpleNamespace

from bili_social_bot import reply_style as chat, video_quality as video
from bili_social_bot.ai import _comment_length_guidance
from bili_social_bot.media import MediaAnalysis, _comment_quality
from bili_social_bot.safety import validate_comment
from bili_social_bot.state import _history_safe_item


class NaturalStyleTests(unittest.TestCase):
    def test_no_quota(self):
        for n in (80, 180, 500):
            hint = _comment_length_guidance(n)
            self.assertIn(f'最长{n}字', hint)
            self.assertNotRegex(hint, r'建议\d+|至少\d+|不少于\d+')

    def test_grounded_short_line(self):
        text = '帽子上都画了问号，还用得着举手吗？'
        obs = MediaAnalysis(bvid='BV1TEST00001', title='测试')
        obs.vision_text = '帽子上有问号，角色举手。'
        hits = video.detail_hits(text, obs)
        self.assertTrue(_comment_quality(text, obs, 80))
        self.assertTrue(validate_comment(text, [], matched_details=hits)[0])
        self.assertFalse(validate_comment(text, [], matched_details=1)[0])
        self.assertFalse(validate_comment(text, ['帽子'], matched_details=hits)[0])
        self.assertFalse(validate_comment('问号[微笑]'*4, [], matched_details=3)[0])
        obs.vision_text = ''
        self.assertFalse(_comment_quality(text, obs, 80))

    def test_recurrent_voice(self):
        item = SimpleNamespace(title='图',tags=[])
        for first, second in [('镜头也跟着拉近。','统计条也随之变化。'),
                              ('这个转折好突然。','这处反差真有趣。'),
                              ('视线又落回画上。','注意力都在画上。')]:
            history=[dict(action='comment_sent',style_marks=video.style_marks(first))]
            self.assertTrue(video.repeated(second, history))
            self.assertFalse(video.repeated('“'+second+'”', history))
        text = '她也跟着跑了。镜头也跟着拉近。'
        self.assertEqual(video.plain_style(text,item,[]),'她也跟着跑了。镜头也拉近。')
        self.assertEqual(video.style_marks('她跟着灵梦走了。这个帽子真好看。'), [])

    def test_public_cadence(self):
        self.assertEqual(video.community_rhythm(['随便看看呀']*20), '')
        self.assertEqual(video.community_rhythm([f'事情好有趣啊{i}' for i in range(8)]),'short')
        self.assertEqual(video.community_rhythm([f'https://example.invalid/{i}' for i in range(8)]),'')

    def test_feedback_scope(self):
        turn = dict(action='comment_auto_reply',incoming='你说得太长了',reply='下次只说重点。',aid=1,root_id=2)
        row = _history_safe_item(turn)
        self.assertEqual(chat.thread_feedback([row],(1,2)), 'brief')
        self.assertEqual(chat.thread_feedback([row],(1,3)), '')
        self.assertNotIn('你说得太长了',str(row))
        self.assertFalse(chat.explicit_style('他说你说得太长了'))
        self.assertNotIn('对方嫌长', chat.guidance('详细讲讲过程',feedback='brief'))
        self.assertIn('对方不想被反问', chat.guidance('你别总问我了'))

    def test_same_conversation_only(self):
        msgs = [dict(role='user',content='别像客服啦'),dict(role='assistant',content='哦？'),
                dict(role='user',content='嗯'),dict(role='assistant',content='这样？'),
                dict(role='user',content='就是这个')]
        ctx = chat.recent_context(msgs)
        hint = chat.guidance('就是这个',**ctx)
        self.assertIn('别另起一段',hint)
        self.assertIn('不要连续盘问',hint)
        self.assertIn('去掉客套',hint)
        self.assertNotIn('去掉客套',chat.guidance('就是这个',**chat.recent_context(msgs[-1:])))

    def test_tone(self):
        self.assertIn('反话', chat.guidance('可真幸运又翻车了'))
        self.assertIn('别回骂',chat.guidance('恋恋是笨蛋',exchanges=4))
        self.assertNotIn('别回骂',chat.guidance('恋恋是笨蛋',exchanges=0))
        self.assertIn('没有求建议时别',chat.guidance('这次好累',exchanges=8))
        self.assertFalse(chat.small_reply('这关怎么过？'))

    def test_trim_only_detachable_parts(self):
        reply = '收到啦，帽子上的问号好抢戏。你觉得呢？'
        self.assertEqual(chat.finish_reply(reply,'注意看帽子'),'帽子上的问号好抢戏。')
        self.assertEqual(chat.finish_reply(reply,'你看到了什么？'),reply)
        self.assertEqual(chat.finish_reply('收到啦！','刚给你的'),'收到啦！')
        self.assertEqual(chat.finish_reply('她说“你觉得呢？”','看最后一句'),'她说“你觉得呢？”')
