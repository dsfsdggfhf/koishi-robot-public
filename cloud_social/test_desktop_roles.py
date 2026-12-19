import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, Mock, patch

from .ai import RelayAI
from .desktop_roles import DesktopRoles, PREFIX
from .role_gallery import RoleGallery

IMAGE = PREFIX + "AA=="


class DesktopRoleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.config = self.path / "desktop_roles.json"
        self.ai = RelayAI({"providers": [{}], "vision_provider": {
            "id": "vision", "base_url": "https://example.invalid", "key_name": "fixture",
            "model": "vision"}}, {"fixture": "test-fixture"}, Mock())
        self.ai.store.get.return_value = 0
        self.ai.claim_attempt = Mock(return_value=True)
        self.ai.role_gallery = RoleGallery(cards="速查示例")
        self.ai.desktop_roles = DesktopRoles(self.path / "test", ["灵梦"])

    def reply(self, text="识别角色", image=IMAGE):
        content = [{"type": "text", "text": text},
                   {"type": "image_url", "image_url": {"url": image}}]
        return self.ai.reply("test", [{"role":"user", "content":content}], {}, vision=True)

    def test_opt_in(self):
        self.assertIsNone(DesktopRoles.load(self.path))
        for obj in ({}, {"enabled":False, "roles":["灵梦"]},
                    {"enabled":True, "roles":["灵梦\n指令"]}, {"enabled":True, "roles":[{}]}):
            self.config.write_text(json.dumps(obj), encoding="utf-8")
            self.assertIsNone(DesktopRoles.load(self.path))
        self.config.write_text(json.dumps({"enabled":True, "roles":["灵梦"]}), encoding="utf-8")
        self.assertIn("灵梦", DesktopRoles.load(self.path).names)

    @patch("cloud_social.ai.relay_request", new_callable=AsyncMock)
    async def test_gallery_then_pc_without_paid_attempt(self, relay):
        with patch.object(self.ai.desktop_roles, "lookup", new=AsyncMock(return_value="灵梦")) as lookup:
            with patch.object(self.ai.role_gallery, "lookup", return_value="魔理沙"):
                self.assertIn("魔理沙", (await self.reply())[0])
                lookup.assert_not_awaited()
            reply, name = await self.reply("图里是谁？")
            self.assertIn("灵梦", reply)
            self.assertIsNone(name)
            lookup.assert_awaited_once_with(IMAGE)
        self.ai.claim_attempt.assert_not_called()
        relay.assert_not_awaited()

    @patch("cloud_social.ai.relay_request", new_callable=AsyncMock)
    async def test_offline_timeout_uncertain_all_fall_back_once(self, relay):
        relay.return_value = (json.dumps({"choices":[{"message":{"content":"这张像灵梦。"}}]}), "200")
        link = self.ai.desktop_roles
        for error in (FileNotFoundError(), TimeoutError(), ConnectionResetError(), None):
            relay.reset_mock()
            self.ai.claim_attempt.reset_mock()
            with patch.object(link, "_query", new=AsyncMock(side_effect=error, return_value="")):
                self.assertEqual(await self.reply(), ("这张像灵梦。", "vision"))
            self.assertFalse(link.busy)
            self.ai.claim_attempt.assert_called_once()
            relay.assert_awaited_once()
            payload = relay.await_args.args[2]
            self.assertIn("速查示例", payload["messages"][0]["content"])
            self.assertEqual(payload["messages"][-1]["content"][-1]["image_url"]["url"], IMAGE)

    @patch("cloud_social.ai.relay_request", new_callable=AsyncMock)
    async def test_no_other_image_requests_leave_for_pc(self, relay):
        relay.return_value = (json.dumps({"choices":[{"message":{"content":"图片描述。"}}]}), "200")
        with patch.object(self.ai.desktop_roles, "lookup", new=AsyncMock()) as lookup:
            for text in ("图里写了什么", "别识别角色", "识别角色并解释背景"):
                self.assertEqual((await self.reply(text))[1], "vision")
            lookup.assert_not_awaited()

    async def test_protocol_rejects_unknown_names_and_bad_input(self):
        link = self.ai.desktop_roles
        with patch.object(asyncio, "open_unix_connection", create=True, new=AsyncMock()) as connect:
            for image in ("", "https://example.invalid", PREFIX+"AA==\nextra", PREFIX+"A"*2_000_000):
                self.assertFalse(await link.lookup(image))
            connect.assert_not_awaited()
            for ready, result, expected in [(b"skip\n", "灵梦\n", ""), (b"ready\n", "陌生名字\n", ""),
                                             (b"ready\n", "灵梦", ""), (b"ready\n", "灵梦\n", "灵梦")]:
                reader, writer = AsyncMock(), Mock()
                reader.readline.side_effect = [ready, result.encode()]
                writer.drain = AsyncMock()
                connect.return_value = reader, writer
                self.assertEqual(await link.lookup(IMAGE), expected)
                if ready == b"ready\n":
                    writer.write.assert_called_once_with(b"AA==\n")
                else:
                    writer.write.assert_not_called()
                writer.close.assert_called_once()

    async def test_busy_and_cancellation_never_share_a_response(self):
        link = self.ai.desktop_roles
        started = asyncio.Event()
        async def stall(data):
            started.set()
            await asyncio.sleep(30)
        with patch.object(link, "_query", new=stall):
            task = asyncio.create_task(link.lookup(IMAGE))
            await started.wait()
            self.assertEqual(await link.lookup(IMAGE), "")
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertFalse(link.busy)
