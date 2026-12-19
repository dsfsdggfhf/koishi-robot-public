import base64
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

PANEL = Path(__file__).resolve().parents[1] / "手机控制台"
with patch.object(sys, "path", [str(PANEL)] + sys.path):
    import phone_link as link
    import phone_relay as relay
    import public_activity as activity


def rpc(path, body=None):
    data = json.dumps(dict(path=path, body=body)).encode()
    return "panel:" + base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class PanelTests(unittest.TestCase):
    def test_rpc_closed_set(self):
        self.assertEqual(relay.unpack(rpc("comments")), ("comments", None))
        for args in (("comments", {"file": "private"}), ("feature", {"path": "x", "enabled": 1}),
                     ("robot", {"action": "shell"}), ("setting", {"key": "target", "value": 1}),
                     ("logs", None), ("snapshot", {})):
            with self.assertRaises(ValueError):
                relay.unpack(rpc(*args))
        with self.assertRaises(ValueError):
            relay.receive(BytesIO(b" " * 98304 + b"\n"))

    def test_pc_settings_use_actual_validation_and_restore_in_sandbox(self):
        with tempfile.TemporaryDirectory() as d:
            c = link.ControlCore(root=Path(d), app=Path(d))
            original = {"dry_run": True, "daily_comment_limit": 10, "video": {"enabled": True},
                        "nightly_greeting": {"enabled": False}}
            c.config_path.write_text(json.dumps(original), encoding="utf8")
            for toggle, limit in ((False, 11), (True, 10)):
                link.controls(c, rpc("feature", {"path": "video", "enabled": toggle}))
                link.controls(c, rpc("setting", {"key": "daily_comment_limit", "value": limit}))
                self.assertEqual(c.config()["video"]["enabled"], toggle)
                self.assertEqual(c.config()["daily_comment_limit"], limit)
            for path in ("nightly_greeting", "nonexistent"):
                with self.assertRaises(ValueError):
                    link.controls(c, rpc("feature", {"path": path, "enabled": True}))
            self.assertEqual(c.config(), original)

    def test_no_operation_when_busy_or_pid_unconfirmed(self):
        c = Mock()
        with patch.object(link, "snapshot", return_value={"state": "running", "controllable": False}):
            self.assertEqual(link.dispatch(c, "pc_stop")["result"], "busy")
            self.assertIn("error", link.controls(c, rpc("robot", {"action": "restart"})))
            c.operate.assert_not_called()
        with patch.object(link, "snapshot", return_value={"state": "stopped", "controllable": True}):
            self.assertEqual(link.dispatch(c, "pc_start")["result"], "accepted")
            c.operate.assert_called_once_with("start")
        self.assertTrue(link.delivery_busy({"interactive_replied": {"a": "sending:90"}}, 100))
        self.assertFalse(link.delivery_busy({"interactive_replied": {"a": "sent"}}, 100))

    def test_public_only_and_ambiguous_data_excluded(self):
        with tempfile.TemporaryDirectory() as folder:
            d = Path(folder)
            (d / "data").mkdir()
            (d / "logs").mkdir()
            t = "2026-12-01T10:10:10"
            bvid = "BV" + "y" * 10
            rows = [
                dict(action="comment_sent", time=t, bvid=bvid, comment_chars=5),
                dict(action="comment_auto_reply", time=t, aid=3, root_id=4, parent_id=5,
                     reply_chars=2, source_comment="原话 https://example.invalid/link"),
                dict(action="dm_reply", time=t, reply="private", source_comment="secret"),
            ]
            p = d / "data" / "state.json"
            p.write_text(json.dumps(dict(history=rows)), "utf8")
            data = [f"已评论 {bvid}《花开》：下雨\n天晴", "已回复评论 aid=3 root=4 parent=5：收到",
                    "已回复私信 private", "已回复评论 aid=3 root=4 parent=6：错配"]
            (d / "logs" / "supervised_run.log").write_text(
                "".join(f"[{t}] [SUCCESS] {line}\n" for line in data), encoding="utf8")
            with patch.object(link, "ROOT", d):
                result = link.controls(None, rpc("comments"))
            self.assertEqual({r["text"] for r in result["items"]}, {"收到", "下雨\n天晴"})
            text = json.dumps(result, ensure_ascii=False)
            for banned in ("private", "secret", "example.invalid", "错配"):
                self.assertNotIn(banned, text)
            self.assertIn("原话", text)
            p.write_text(json.dumps(dict(history=rows + rows)), "utf8")
            self.assertEqual(activity.public_activity(d), {"items": []})

    def test_chat_delivery_blocks_maintenance(self):
        with tempfile.TemporaryDirectory() as folder:
            c = Mock(root=Path(folder))
            c.processes.return_value = {"chat-run": {"pid": 42, "running": True}}
            data = c.root / "data"
            data.mkdir()
            (data / "state.json").write_text("{}", "utf8")
            (data / "chat_state.json").write_text(
                json.dumps({"interactive_replied": {"x": "sending:90"}}), "utf8")
            with patch.object(link, "process_matches", return_value=True), patch.object(link.time, "time", return_value=100):
                self.assertFalse(link.snapshot(c)["controllable"])

    def test_offline_returns_no_history(self):
        with patch.object(relay, "computer", side_effect=OSError):
            answer = relay.panel_request(rpc("comments"))
            self.assertEqual(set(answer), {"error"})
