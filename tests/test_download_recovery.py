import asyncio
import os
import tempfile
import time
import unittest
from contextlib import chdir
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx

from bili_social_bot.bili_client import BiliClient, VideoItem
from bili_social_bot.media import (
    MediaAnalysis, MediaAnalyzer, _BilidownPending, _BilidownRejected,
    _RiskControlBlocked, _probe_remote_duration_seconds, _resolve_media_cid,
)


class DownloadRecoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cfg = {
            "cache_dir": str(self.root / "media"), "enabled": True, "bilidown": {"enabled": True},
            "extract_keyframes": True, "use_segment_download": False, "analysis_cache_enabled": False,
            "use_subtitles": False, "use_page_first_frames": False, "use_ai_conclusion": False,
            "analyze_cover": False, "analyze_images": False, "use_video_tags_for_character_recognition": False,
            "summarize": False, "generate_share_reason": False,
        }
        self.analyzer = MediaAnalyzer(self.cfg, SimpleNamespace(model="offline", vision_model="offline"))
        self.analyzer._ensure_bilidown_api = AsyncMock(return_value=True)
        self.item = VideoItem("BV1TEST00001", 1, "test", url="https://www.bilibili.com/video/BV1TEST00001?p=2")
        self.analysis = MediaAnalysis(self.item.bvid, self.item.title)
        self.meta = VideoItem(self.item.bvid, 1, "test", cid=400, raw={
            "pages": [{"page": 1, "cid": 400}, {"page": 2, "cid": 500}],
        })
        self.client = SimpleNamespace(get_video_meta=AsyncMock(return_value=self.meta))

    async def test_resolves_requested_part_and_prefers_existing_cid(self):
        self.assertEqual(await _resolve_media_cid(self.client, self.item), 500)
        self.item.cid = 600
        self.assertEqual(await _resolve_media_cid(self.client, self.item), 600)
        self.client.get_video_meta.assert_awaited_once()

    async def test_unknown_part_and_zero_cid_cannot_submit(self):
        self.item.url += "0"
        with self.assertRaisesRegex(ValueError, "指定分P"):
            await self.analyzer.analyze(self.client, self.item)
        self.assertEqual(await self.analyzer._download_with_bilidown(self.item, self.cfg, self.analysis), "")
        self.analyzer._ensure_bilidown_api.assert_not_awaited()

    async def test_main_path_resolves_before_download_and_attempts_builtin_only_once(self):
        self.analyzer._download_with_bilidown = AsyncMock(return_value="")
        self.analyzer._download_video = AsyncMock(return_value="")
        self.analyzer._try_music_fingerprint = AsyncMock()
        finished = RuntimeError("completed download stage")
        self.analyzer.character_recognizer.full_reference_fallback = Mock(side_effect=finished)
        with self.assertRaisesRegex(RuntimeError, "completed download stage"):
            await self.analyzer.analyze(self.client, self.item)
        self.assertEqual(self.analyzer._download_with_bilidown.await_args.args[0].cid, 500)
        self.analyzer._download_video.assert_awaited_once()
        self.assertTrue((self.analyzer.cache_dir / "pages/p2").is_dir())

    def test_other_parts_local_files_are_excluded(self):
        self.item.cid = 500
        folder = self.root / "downloads"
        folder.mkdir()
        cfg = {"bilidown": {"enabled": True, "download_dir": str(folder)}}
        for name in (f"Robot_{self.item.bvid}_400 MA.mp4", f"{self.item.bvid}.mp4"):
            path = folder / name
            path.write_bytes(b"other part")
            old = time.time() - 180
            os.utime(path, (old, old))
        self.assertEqual(self.analyzer._find_jijidown_video(self.item, cfg, self.analysis), "")

    def prepare_queue(self, send):
        self.item.cid = 500
        self.analyzer._bilidown_tasks_for = AsyncMock(return_value=[])
        self.posts = 0

        async def api(_cfg, method, endpoint, payload=None, timeout=1):
            if method == "GET":
                self.assertIn("cid=500", endpoint)
                return {"data": {"dash": {"video": [{"id": 16, "baseUrl": "video"}],
                                          "audio": [{"id": 30216, "baseUrl": "audio"}]}}}
            self.posts += 1
            self.assertEqual(payload[0]["cid"], 500)
            return await send()

        self.analyzer._bilidown_json = api

    async def bilidown(self):
        return await self.analyzer._download_with_bilidown(self.item, self.cfg, self.analysis)

    async def test_lost_submit_response_and_simultaneous_workers_do_not_resubmit(self):
        entered, finished = asyncio.Event(), asyncio.Event()

        async def send():
            entered.set()
            await finished.wait()
            raise httpx.ReadTimeout("lost response")

        self.prepare_queue(send)
        first = asyncio.create_task(self.bilidown())
        await entered.wait()
        with self.assertRaises(_BilidownPending):
            await self.bilidown()
        finished.set()
        with self.assertRaises(_BilidownPending):
            await first
        with self.assertRaises(_BilidownPending):
            await self.bilidown()
        self.assertEqual(self.posts, 1)
        self.analyzer._bilidown_tasks_for.return_value = [{
            "id": 8, "bvid": self.item.bvid, "cid": 500, "downloadType": "merge", "status": "running"
        }]
        with patch("time.monotonic", side_effect=[0, 1000]), self.assertRaises(_BilidownPending):
            await self.bilidown()
        self.assertFalse(any(p.name.isdigit() for p in self.root.rglob("*")))

    async def test_definite_rejection_or_connection_failure_releases_claim(self):
        self.prepare_queue(AsyncMock(side_effect=[_BilidownRejected("no stream"), httpx.ConnectError("offline")]))
        self.assertEqual(await self.bilidown(), "")
        self.assertEqual(await self.bilidown(), "")
        self.assertEqual(self.posts, 2)
        self.assertFalse(any(p.name.isdigit() for p in self.root.rglob("*")))

    async def test_explicit_restrictions_stop_other_downloaders(self):
        self.prepare_queue(AsyncMock(side_effect=_BilidownRejected("请求被拦截")))
        with self.assertRaises(_RiskControlBlocked):
            await self.bilidown()
        with patch("bili_social_bot.media._find_tool", return_value="offline"), \
             patch("bili_social_bot.media._yt_cookie_args", return_value=[]), \
             patch("bili_social_bot.media._run_command", AsyncMock(side_effect=RuntimeError("HTTP Error 403"))):
            with self.assertRaises(_RiskControlBlocked):
                await self.analyzer._download_video(self.item, self.cfg, self.analysis)

    async def test_unreadable_queue_is_not_an_empty_queue(self):
        self.prepare_queue(AsyncMock())
        self.analyzer._bilidown_tasks_for.side_effect = httpx.ReadTimeout("temporarily offline")
        with self.assertRaises(_BilidownPending):
            await self.bilidown()
        self.analyzer._bilidown_tasks_for.side_effect = _BilidownRejected("HTTP 429")
        with self.assertRaises(_RiskControlBlocked):
            await self.bilidown()
        self.assertEqual(self.posts, 0)
        self.assertFalse(any(p.is_file() for p in self.root.rglob("*")))

    async def test_cancelling_preflight_leaves_no_submit_claim(self):
        self.prepare_queue(AsyncMock(side_effect=_BilidownRejected("no stream")))
        entered = asyncio.Event()

        async def second_read():
            entered.set()
            await asyncio.Event().wait()

        calls = 0
        async def read(*args):
            nonlocal calls
            calls += 1
            return await second_read() if calls == 2 else []

        self.analyzer._bilidown_tasks_for.side_effect = read
        attempt = asyncio.create_task(self.bilidown())
        await entered.wait()
        self.assertEqual(self.posts, 0)
        self.assertFalse(any(p.name.isdigit() for p in self.root.rglob("*")))
        attempt.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await attempt
        self.assertEqual(await self.bilidown(), "")
        self.assertEqual(self.posts, 1)

    async def test_dash_sdk_rejection_stops_audio_fallback(self):
        client = BiliClient.__new__(BiliClient)
        client.credential = object()
        client.throttle = AsyncMock()
        info = AsyncMock(side_effect=RuntimeError("HTTP Error 401: Unauthorized"))
        runner = AsyncMock()
        with patch("bili_social_bot.bili_client.video.Video", return_value=SimpleNamespace(get_download_url=info)), \
             patch("bili_social_bot.media._find_tool", return_value="offline"), \
             patch("bili_social_bot.media._run_command", runner):
            with self.assertRaises(_RiskControlBlocked):
                await self.analyzer._download_audio_and_transcribe(client, self.item, self.cfg, self.analysis)
        info.assert_awaited_once_with(page_index=1)
        runner.assert_not_awaited()

    async def test_segment_restriction_skips_retries_and_full_fallback(self):
        self.item.cid = 500
        self.cfg.update(use_segment_download=True, max_keyframes=1)
        self.analyzer._download_video = AsyncMock()
        runner = AsyncMock(side_effect=RuntimeError("HTTP Error 451: unavailable"))
        with patch("bili_social_bot.media._find_tool", return_value="offline"), \
             patch("bili_social_bot.media._probe_remote_duration_seconds", return_value=10), \
             patch("bili_social_bot.media._yt_cookie_args", return_value=[]), \
             patch("bili_social_bot.media._run_command", runner), self.assertRaises(_RiskControlBlocked):
            await self.analyzer.analyze(self.client, self.item)
        runner.assert_awaited_once()
        self.analyzer._download_video.assert_not_awaited()

    def test_remote_duration_probe_preserves_platform_restriction(self):
        def reject(_cmd, **kwargs):
            kwargs["stderr"].write(b"ERROR: HTTP Error 404: Not Found")
            return SimpleNamespace(returncode=1)

        with chdir(self.root), patch("subprocess.run", side_effect=reject), self.assertRaises(_RiskControlBlocked):
            _probe_remote_duration_seconds("offline", "https://example.invalid/video")
        self.assertFalse(any(p.is_file() for p in self.root.rglob("*")))

    async def test_full_download_uses_one_format_selection_and_skips_partial_files(self):
        out = self.analyzer.cache_dir / self.item.bvid
        out.mkdir()
        (out / "video.f100.mp4").write_bytes(b"unmerged")
        (out / "video.webm.part").write_bytes(b"partial")
        (out / "video.webm").touch()
        runner = AsyncMock()
        for video_only, selector in [(True, "bv/b"), (False, "bv+ba/b/bv")]:
            cfg = dict(self.cfg, video_only_download=video_only, download_timeout_seconds=45, download_max_height=360)
            with patch("bili_social_bot.media._find_tool", return_value="offline"), \
                 patch("bili_social_bot.media._yt_cookie_args", return_value=[]), \
                 patch("bili_social_bot.media._run_command", runner):
                self.assertEqual(await self.analyzer._download_video(self.item, cfg, self.analysis), "")
            cmd = runner.await_args.args[0]
            self.assertEqual(cmd[cmd.index("-f") + 1], selector)
            self.assertEqual(cmd[cmd.index("-S") + 1], "res:360,+size")
            self.assertIn("--max-filesize", cmd)
            self.assertEqual(runner.await_args.kwargs["timeout"], 45)
            self.assertIs(runner.await_args.kwargs["resource_config"], cfg)
        self.assertEqual(runner.await_count, 2)

        # Exercise yt-dlp's own selection, including a genuinely silent work.
        try:
            from yt_dlp import YoutubeDL
        except ImportError:
            self.skipTest("optional yt-dlp Python module unavailable")
        options = {"quiet": True, "no_warnings": True, "format": selector,
                   "format_sort": cmd[cmd.index("-S") + 1].split(",")}
        video = {"format_id": "720", "height": 720, "width": 1280, "vcodec": "avc1", "acodec": "none",
                 "url": "https://example.invalid/video.mp4", "ext": "mp4"}
        audio = {"format_id": "audio", "acodec": "aac", "vcodec": "none",
                 "url": "https://example.invalid/audio.m4a", "ext": "m4a"}
        for formats, expected in (([video], "720"), ([video, audio], "720+audio")):
            with YoutubeDL(options) as dl:
                result = dl.process_ie_result({
                    "id": "fixture", "title": "fixture", "extractor": "generic", "extractor_key": "Generic",
                    "webpage_url": "https://example.invalid/fixture", "formats": formats,
                }, download=False)
            self.assertEqual(result["format_id"], expected)
