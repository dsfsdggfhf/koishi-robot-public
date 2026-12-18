"""Role verification keeps its primary provider and falls back across relays."""
import copy
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from PIL import Image

from bili_social_bot.ai import AIClient, set_purpose


RIGHTCODE = "https://rightcode.invalid/v1"
TIANJI = "https://tianji.invalid/v1"
PROXY = "http://127.0.0.1:7890"
ANSWER = "复核结论：不确定｜无。画面只有测试色块。"


def response(text=ANSWER):
    return {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}


class RoleVisionFallbackTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(set_purpose, "")
        self.image = Path(self.temp.name) / "test.png"
        Image.new("RGB", (64, 64), "red").save(self.image)
        self.config = {
            "enabled": True,
            "model": "primary-model",
            "api_key": "fake-primary",
            "base_url": "https://primary.invalid/v1",
            "fallback_vision_model": "gpt-5.6-sol",
            "role_vision_model": "gpt-5.6-sol",
            "fallback_vision_providers": [
                {"name": "rightcode", "base_url": RIGHTCODE,
                 "api_key": "fake-rightcode", "model": "gpt-5.6-sol"},
                {"name": "tianji", "base_url": TIANJI,
                 "api_key": "fake-tianji", "model": "gpt-5.6-sol", "proxy": PROXY},
            ],
            "empty_response_retry_enabled": False,
        }

    def client(self, **changes):
        config = copy.deepcopy(self.config)
        config.update(changes)
        ai = AIClient(config)
        ai.record_usage = lambda *_args, **_kwargs: None
        ai.log_switch = lambda *_args, **_kwargs: None
        ai._post_chat = AsyncMock(return_value=response())
        return ai

    async def verify(self, ai):
        return await ai.describe_images_via_fallback_vision(
            [self.image], prompt="只根据图片判断。", model="gpt-5.6-sol",
        )

    async def test_balance_failure_uses_tianji_with_same_model_and_proxy(self):
        ai = self.client()
        ai._post_chat.side_effect = [RuntimeError("HTTP 403: insufficient balance"), response()]
        self.assertEqual(await self.verify(ai), ANSWER)
        self.assertEqual([c.args[:3] for c in ai._post_chat.call_args_list], [
            (RIGHTCODE, "fake-rightcode", "gpt-5.6-sol"),
            (TIANJI, "fake-tianji", "gpt-5.6-sol"),
        ])
        self.assertEqual(ai._post_chat.call_args.kwargs["proxy"], PROXY)
        first = ai._provider_id(ai.fallback_vision_providers[0])
        second = ai._provider_id(ai.fallback_vision_providers[1])
        self.assertGreater(ai._premium_provider_blocked_until[first], time.time())
        self.assertNotIn(second, ai._premium_provider_blocked_until)

    async def test_primary_success_keeps_configured_order_across_calls(self):
        ai = self.client()
        ai._provider_rotor = 1
        self.assertEqual(await self.verify(ai), ANSWER)
        self.assertEqual(await self.verify(ai), ANSWER)
        self.assertEqual([c.args[0] for c in ai._post_chat.call_args_list], [RIGHTCODE, RIGHTCODE])

    async def test_cooldown_skips_only_failed_primary(self):
        ai = self.client()
        first = ai._provider_id(ai.fallback_vision_providers[0])
        ai._premium_provider_blocked_until[first] = time.time() + 300
        self.assertEqual(await self.verify(ai), ANSWER)
        self.assertEqual(ai._post_chat.call_count, 1)
        self.assertEqual(ai._post_chat.call_args.args[0], TIANJI)

    async def test_exhausted_visual_chain_returns_empty(self):
        ai = self.client()
        ai._post_chat.side_effect = [RuntimeError("HTTP 403: insufficient balance"),
                                     RuntimeError("HTTP 503: temporary failure")]
        self.assertEqual(await self.verify(ai), "")
        self.assertEqual(ai._post_chat.call_count, 2)
        self.assertEqual(await self.verify(ai), "")
        self.assertEqual(ai._post_chat.call_count, 2)

    async def test_legacy_single_provider_fields_still_work(self):
        ai = self.client(fallback_vision_providers=[], fallback_vision_base_url=RIGHTCODE,
                         fallback_vision_api_key="fake-rightcode")
        self.assertEqual(await self.verify(ai), ANSWER)
        self.assertEqual(ai._post_chat.call_count, 1)
        self.assertEqual(ai._post_chat.call_args.args[0], RIGHTCODE)

    async def test_empty_primary_response_tries_tianji(self):
        ai = self.client()
        ai._post_chat.side_effect = [response(""), response()]
        self.assertEqual(await self.verify(ai), ANSWER)
        self.assertEqual([c.args[0] for c in ai._post_chat.call_args_list], [RIGHTCODE, TIANJI])


if __name__ == "__main__":
    unittest.main()
