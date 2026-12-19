import base64
from io import BytesIO
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import desktop_roles as pc


class DesktopRoleAgentTests(unittest.TestCase):
    nonce = b"1" * 24 + b" "

    def test_frames_and_busy(self):
        with patch.object(pc, "available", return_value=False), patch.object(pc, "classify") as infer:
            for command, response in [(b"ping", b"pong"), (b"check", b"skip"),
                                      (b"image AA==", b"-"), (b"unknown", b"-")]:
                self.assertEqual(pc.respond(self.nonce + command + b"\n"), self.nonce + response + b"\n")
            infer.assert_not_called()
        with patch.object(pc, "available", return_value=True), patch.object(pc, "classify", return_value=b"-") as infer:
            self.assertEqual(pc.respond(self.nonce + b"check\n"), self.nonce + b"ready\n")
            self.assertEqual(pc.respond(self.nonce + b"image AA==\n"), self.nonce + b"-\n")
            infer.assert_called_once_with(b"AA==")
        for line in (b"oops\n", self.nonce + b"ping", self.nonce + b"x" * pc.MAX_IMAGE + b"image A\n"):
            with self.assertRaises(ValueError):
                pc.respond(line)

    def test_no_supervisor_manual_pause_and_game_skip(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(pc, "ROOT", Path(folder)), \
             patch("runtime_identity.process_matches", return_value=True) as owner, \
             patch("bili_social_bot.game_guard.gate.busy", return_value=False) as busy:
            self.assertFalse(pc.available())
            (pc.ROOT / ".supervisor.lock").write_text("123")
            self.assertTrue(pc.available())
            owner.return_value = None
            self.assertFalse(pc.available())
            owner.return_value = True
            busy.return_value = True
            self.assertFalse(pc.available())
            busy.return_value = False
            (pc.ROOT / ".supervisor_stop").touch()
            self.assertFalse(pc.available())

    def test_timeout_or_invalid_result(self):
        with patch.object(pc.subprocess, "run") as run:
            run.side_effect = subprocess.TimeoutExpired("test", 1)
            self.assertEqual(pc.classify(b"test"), b"-")
            run.side_effect = None
            run.return_value.returncode = 0
            run.return_value.stdout = b"arbitrary\noutput"
            self.assertEqual(pc.classify(b"test"), b"-")
            run.return_value.stdout = "古明地恋".encode()
            self.assertEqual(pc.classify(b"test"), run.return_value.stdout)
            self.assertNotIn("test", run.call_args.args[0])

    def test_bounded_jpeg_and_same_wd_rules(self):
        try:
            from PIL import Image
            from bili_social_bot.wd_tagger import WDTagger
        except ImportError:
            self.skipTest("optional local vision dependencies")
        def image(size):
            buf = BytesIO()
            Image.new("RGB", size).save(buf, format="JPEG")
            return base64.b64encode(buf.getvalue())
        with patch.object(pc, "role_settings", return_value=({"博丽灵梦": ["reimu"]}, .6)), \
             patch.object(WDTagger, "available", return_value=True), patch.object(WDTagger, "predict") as pred:
            for shape in [(769, 100), (100, 42)]:
                self.assertEqual(pc.recognize(image(shape)), "")
            pred.assert_not_called()
            for hits, expected in [([("reimu", .91)], "博丽灵梦"), ([("reimu", .89)], ""),
                                   ([("reimu", .96), ("other", .35)], ""), ([("unknown", 1)], "")]:
                pred.return_value = hits
                self.assertEqual(pc.recognize(image((72, 96))), expected)
                self.assertIsInstance(pred.call_args.args[0], BytesIO)
