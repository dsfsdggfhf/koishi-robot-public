import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

from bili_social_bot.character_recognition import vision_reference
from bili_social_bot.media import MediaAnalyzer
from bili_social_bot.role_names import canonical_role, role_alias_map


class RoleLibraryTests(unittest.TestCase):
    def test_exact_wd_names(self):
        aliases = role_alias_map({})
        for tag, name in (("kicchou_yachie", "吉吊八千慧"), ("yatadera_narumi", "矢田寺成美"),
                          ("himemushi_momoyo", "姬虫百百世"), ("wakasagihime", "若鹭姬")):
            self.assertEqual(canonical_role(tag, aliases), name)
            self.assertFalse(canonical_role(tag + "_cosplay", aliases))

    def test_card_budget_preserves_leading_evidence_and_end_of_table(self):
        long = "样本线索" + "参考" * 2200 + "\n## 常见识别卡\n| 角色 | 描述 |\n|---|---|\n"
        long += "".join(f"| 甲{i} | 圆帽、长发、花纹、背包、浅色上衣、白色围巾。 |\n" for i in range(140))
        short = vision_reference(long, 4000)
        self.assertTrue(short.startswith("样本线索"))
        self.assertIn("甲139 圆帽", short)
        self.assertLessEqual(len(short), 4000)
        self.assertEqual(vision_reference("其他资料", 3), "其他资")

    @patch("bili_social_bot.game_guard.detected", return_value=False)
    def test_weak_unknown_and_multiple_characters_go_to_review(self, game):
        media = MediaAnalyzer.__new__(MediaAnalyzer)
        media.config = {}
        media.character_recognizer = Mock()
        media.character_recognizer.aliases.return_value = {}
        wd = Mock()
        with patch("bili_social_bot.media._borrow_wd_tagger", return_value=nullcontext(wd)):
            for hits, want in [
                ([("yatadera_narumi", .97), ("other", .02)], "矢田寺成美"),
                ([("yatadera_narumi", .89)], ""),
                ([("wakasagihime", .96), ("other", .55)], ""),
                ([("unknown", .98)], ""), ([], ""),
            ]:
                wd.predict.return_value = hits
                self.assertEqual(media.local_single_role("test.jpg"), want)
            game.return_value = True
            wd.predict.reset_mock()
            self.assertFalse(media.local_single_role("test.jpg"))
            wd.predict.assert_not_called()
