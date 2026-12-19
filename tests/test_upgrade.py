import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace as NS

from bili_social_bot import media_work, video_insight as insight, scene_checks


class ScratchTests(unittest.TestCase):
    def test_isolated_cleanup_including_error(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            old = base / "example" / "video.mp4"
            old.parent.mkdir()
            old.write_bytes(b"original")
            with self.assertRaises(RuntimeError):
                with media_work.analysis_job(base, "example"):
                    task = media_work.folder(base, "example")
                    (task / "video.mp4").write_bytes(b"recording")
                    (task / "segs").mkdir()
                    (task / "segs" / "seg_2.mp4").write_bytes(b"cut")
                    with self.assertRaises(ValueError):
                        media_work.folder(base, "other")
                    raise RuntimeError()
            self.assertFalse(task.exists())
            self.assertEqual(b"original", old.read_bytes())
            self.assertEqual(old.parent, media_work.folder(base, "example"))

    def test_unknown_or_untrusted_contents_survive(self):
        with tempfile.TemporaryDirectory() as folder:
            for invalid in (True, False):
                with media_work.analysis_job(folder, "example"):
                    task = media_work.folder(folder, "example")
                    (task / "video.mp4").write_bytes(b"sample")
                    (task / "result.jpg").write_bytes(b"keep")
                    if invalid:
                        (task / ".owner").write_bytes(b"replaced")
                self.assertEqual(invalid, (task / "video.mp4").exists())
                self.assertTrue((task / "result.jpg").is_file())

    def test_invalid_item(self):
        with tempfile.TemporaryDirectory() as root:
            with media_work.analysis_job(root, "../escape"):
                with self.assertRaises(ValueError):
                    media_work.folder(root, "../escape")


class UnderstandingTests(unittest.TestCase):
    def test_audio_never_promotes_silence_or_guesswork(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "clip.wav"
            for tail, silent in ((b"\0\0", True), (b"\0\x10", False)):
                with wave.open(str(p), "wb") as stream:
                    stream.setparams((1, 2, 16000, 0, "NONE", ""))
                    stream.writeframes(b"\0\0" * 9000 + tail)
                self.assertEqual(insight.silent_wav(p), silent)
            p.write_bytes(b"partial")
            self.assertFalse(insight.silent_wav(p))
        lines = [NS(text="上车"), {"text": "上车", "avg_logprob": -2},
                 {"text": "噪音", "avg_logprob": -2, "no_speech_prob": .9}]
        self.assertEqual(insight.speech_lines(lines), "上车")
        self.assertEqual(insight.audio_source(NS()), "unverified")
        self.assertEqual(insight.audio_source(NS(music_identify_text="曲名")), "music")

    def test_previous_episode_needs_owner_number_and_sent(self):
        item = NS(title="森林故事 第3话", bvid="third", author="A")
        row = dict(action="comment_sent", bvid="two", **insight.series(NS(title="森林故事 第2话", author="A")))
        self.assertIs(insight.continuity(item, [row]), row)
        self.assertNotIn("森林故事", str(row))
        for edit in (dict(action="unknown"), dict(episode=1), dict(bvid="third")):
            self.assertIsNone(insight.continuity(item, [dict(row, **edit)]))
        item.author = "B"
        self.assertIsNone(insight.continuity(item, [row]))

    def test_feedback_minimum_and_independence(self):
        def pair(uid, signal):
            common = dict(action="comment_auto_reply", uid=uid, aid=7, root_id=2, reply_chars=66)
            return [dict(common, time="2026-01-01T08:00:00"),
                    dict(common, time="2026-01-01T08:03:00", incoming_signal=signal)]
        self.assertEqual(insight.explicit_feedback(pair(8, "corrected") * 8), "")
        for signal, action in [("corrected", "cautious"), ("negative", "brief"), ("new", "")]:
            self.assertEqual(insight.explicit_feedback(sum((pair(i, signal) for i in range(1, 5)), [])), action)

    def test_quote_and_relation_need_explicit_evidence(self):
        a = NS(role_identity={"confirmed": ["小青"]}, subtitle_text="等我回来", audio_text="")
        self.assertTrue(scene_checks._speaker_issue("小青说“等我回来”。", a, False))
        self.assertTrue(scene_checks._speaker_issue("小青是小红的妹妹。", a, False))
        a.subtitle_text = "小青：等我回来"
        self.assertFalse(scene_checks._speaker_issue("小青说“等我回来”。", a, False))
        self.assertTrue(scene_checks._speaker_issue("小青说“等我回来”。", a, True))
