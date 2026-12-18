import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import httpx
from bilibili_api import video
from bilibili_api.exceptions import ResponseCodeException

from bili_social_bot.bili_client import BiliClient, FavoriteFolderLimit, OutboundDeliveryUnknown, VideoItem
from bili_social_bot.bot import SocialBot


BASE = "测试收藏"
BVID = "BV1xx411c7mD"


def folder(title, media_id, *, attr=54, member=0, count=0):
    return {"title": title, "id": media_id, "attr": attr, "fav_state": member, "media_count": count}


class FavoriteRolloverTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.first = BiliClient("unused", min_gap_seconds=0)
        self.first.uid = 101
        self.first.credential = object()
        self.first._outbound = lambda send: send()
        self.item = VideoItem(BVID, 0, "测试")
        self.rows = [folder(BASE, 10, count=1000)]
        self.full = {10}
        self.writes = []
        self.privacy = []
        self.enterContext(patch("bili_social_bot.bili_client.resolve_path", return_value=Path(temp.name)))
        self.listing = self.enterContext(patch(
            "bili_social_bot.bili_client.favorite_list.get_video_favorite_list", new=AsyncMock(side_effect=self.list_rows)))
        self.creation = self.enterContext(patch(
            "bili_social_bot.bili_client.favorite_list.create_video_favorite_list", new=AsyncMock(side_effect=self.create)))
        self.addition = self.enterContext(patch.object(
            video.Video, "set_favorite", new=AsyncMock(side_effect=self.add)))

    async def list_rows(self, uid, video, credential):
        self.assertEqual(uid, self.first.uid)
        self.assertGreater(video.get_aid(), 0)
        self.assertIs(credential, self.first.credential)
        return {"list": [dict(r) for r in self.rows]}

    async def create(self, *, title, introduction, private, credential):
        self.privacy.append(private)
        self.rows.append(folder(title, 40 + len(self.rows), attr=55 if private else 54))
        return {"id": self.rows[-1]["id"]}

    async def add(self, *, add_media_ids):
        media_id, = add_media_ids
        self.writes.append(media_id)
        if media_id in self.full:
            raise ResponseCodeException(11211, "已满")
        next(r for r in self.rows if r["id"] == media_id)["fav_state"] = 1
        return {"success": True}

    async def favorite(self):
        return await self.first.favorite_video(self.item, BASE)

    async def test_public_full_rolls_once_and_repeat_is_read_only(self):
        actual = await self.favorite()
        self.assertEqual(actual, {"folder_name": BASE + " 02", "media_id": 41,
                                  "already_favorited": False, "result": {"success": True}})
        self.assertTrue((await self.favorite())["already_favorited"])
        self.assertEqual(self.privacy, [False])
        self.assertEqual(self.writes, [10, 41])

    async def test_private_base_is_inherited_by_part_three(self):
        self.rows[0]["attr"] = 55
        self.rows.extend([folder(BASE + " 02", 20, attr=23), folder(BASE + " 002", 21)])
        self.full.add(20)
        self.assertEqual((await self.favorite())["folder_name"], BASE + " 03")
        self.assertEqual(self.privacy, [True])
        self.assertEqual(self.writes, [20, 43])

    async def test_missing_original_creates_private_base(self):
        self.rows.clear()
        self.assertEqual((await self.favorite())["folder_name"], BASE)
        self.assertEqual(self.privacy, [True])

    async def test_existing_member_in_older_part_avoids_new_write(self):
        self.rows[0]["fav_state"] = 1
        self.rows.append(folder(BASE + " 02", 20))
        self.assertEqual((await self.favorite())["folder_name"], BASE)
        self.addition.assert_not_awaited()
        self.creation.assert_not_awaited()

    async def test_creation_limit_suppresses_only_this_missing_folder(self):
        self.rows.clear()
        self.creation.side_effect = ResponseCodeException(11002, "已达到数量上限")
        for _ in range(2):
            with self.assertRaises(FavoriteFolderLimit):
                await self.favorite()
        self.creation.assert_awaited_once()
        self.creation.side_effect = self.create
        other = await self.first.favorite_video(self.item, "另一个夹")
        self.assertEqual(other["folder_name"], "另一个夹")
        self.rows.append(folder(BASE, 33, attr=55))
        self.assertEqual((await self.favorite())["media_id"], 33)
        self.assertEqual(self.creation.await_count, 2)

    async def test_capacity_cooldown_expires_and_does_not_hide_other_errors(self):
        self.rows.clear()
        self.creation.side_effect = ResponseCodeException(11002, "已达到数量上限")
        with self.assertRaises(FavoriteFolderLimit):
            await self.favorite()
        self.first._folder_create_after[(self.first.uid, BASE)] -= 1801
        self.creation.side_effect = ResponseCodeException(-412, "blocked")
        with self.assertRaises(ResponseCodeException):
            await self.favorite()
        self.assertEqual(self.creation.await_count, 2)

    async def test_count_alone_does_not_trigger_rollover(self):
        self.full.clear()
        self.assertEqual((await self.favorite())["folder_name"], BASE)
        self.creation.assert_not_awaited()

    async def test_only_typed_exact_full_error_rolls(self):
        for code in (112110, -412, -403):
            self.addition.side_effect = ResponseCodeException(code, "11211")
            with self.assertRaises(ResponseCodeException) as raised:
                await self.favorite()
            self.assertEqual(raised.exception.code, code)
            self.creation.assert_not_awaited()

    async def test_do_not_write_to_conflicting_visibility(self):
        self.rows.append(folder(BASE + " 02", 20, attr=55))
        with self.assertRaisesRegex(RuntimeError, "可见性"):
            await self.favorite()
        self.addition.assert_not_awaited()

    async def test_missing_membership_information_stops_before_write(self):
        del self.rows[0]["fav_state"]
        with self.assertRaisesRegex(RuntimeError, "状态不完整"):
            await self.favorite()
        self.addition.assert_not_awaited()
        self.creation.assert_not_awaited()

    async def test_confirm_lost_creation_receipt_by_title(self):
        async def lost(**kwargs):
            await self.create(**kwargs)
            raise httpx.ReadTimeout("unknown")

        self.creation.side_effect = lost
        self.assertEqual((await self.favorite())["folder_name"], BASE + " 02")
        self.creation.assert_awaited_once()

    async def test_unknown_create_is_not_repeated_by_other_client(self):
        self.creation.side_effect = httpx.ReadTimeout("unknown")
        for client in (self.first, self.other_client()):
            with self.assertRaises(OutboundDeliveryUnknown):
                await client.favorite_video(self.item, BASE)
        self.creation.assert_awaited_once()

    async def test_unknown_add_is_not_repeated_across_clients(self):
        self.addition.side_effect = httpx.ReadTimeout("unknown")
        for client in (self.first, self.other_client()):
            with self.assertRaises(OutboundDeliveryUnknown):
                await client.favorite_video(self.item, BASE)
        self.addition.assert_awaited_once()
        self.rows[0]["fav_state"] = 1
        self.assertTrue((await self.favorite())["already_favorited"])

    async def test_confirm_lost_add_receipt_by_membership(self):
        self.full.clear()

        async def lost(**kwargs):
            await self.add(**kwargs)
            raise httpx.ReadTimeout("unknown")

        self.addition.side_effect = lost
        self.assertFalse((await self.favorite())["already_favorited"])
        self.addition.assert_awaited_once()

    def other_client(self):
        other = BiliClient("unused", min_gap_seconds=0)
        other.uid = self.first.uid
        other.credential = self.first.credential
        other._outbound = lambda send: send()
        return other

    async def test_concurrent_clients_create_one_folder_and_add_once(self):
        async def delayed(**kwargs):
            await asyncio.sleep(0.05)
            return await self.create(**kwargs)

        self.creation.side_effect = delayed
        results = await asyncio.gather(self.favorite(), self.other_client().favorite_video(self.item, BASE))
        self.assertEqual(sorted(r["already_favorited"] for r in results), [False, True])
        self.creation.assert_awaited_once()
        self.assertEqual(self.writes, [10, 41])


class FavoriteCallerTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_automatic_retry_after_a_confirmed_folder_limit(self):
        from bili_social_bot.chat_bot import InteractiveChatBot
        bot = object.__new__(SocialBot)
        bot.state = Mock()
        bot.log = Mock()
        fail = AsyncMock(side_effect=FavoriteFolderLimit("容量"))
        bot.client = Mock(favorite_video=fail)
        await bot._favorite_with_retry(VideoItem(BVID, 0, "测试"), BASE)
        fail.assert_awaited_once()
        bot.state.record_history.assert_not_called()
        with self.assertRaises(FavoriteFolderLimit):
            await InteractiveChatBot._run_with_retry(bot, "收藏", fail)
        self.assertEqual(fail.await_count, 2)

    async def test_only_confirmed_new_collection_records_actual_folder(self):
        bot = object.__new__(SocialBot)
        bot.state = Mock()
        bot.log = Mock()
        bot.client = Mock()
        receipt = {"folder_name": BASE + " 02", "media_id": 41, "result": {}, "already_favorited": False}
        bot.client.favorite_video = AsyncMock(side_effect=[receipt, dict(receipt, already_favorited=True)])
        item = VideoItem(BVID, 0, "测试")
        await bot._favorite_with_retry(item, BASE)
        await bot._favorite_with_retry(item, BASE)
        bot.state.record_history.assert_called_once()
        self.assertEqual(bot.state.record_history.call_args.args[0]["folder"], BASE + " 02")

    async def test_uncertain_writes_stop_without_reporting_success(self):
        bot = object.__new__(SocialBot)
        bot.state = Mock()
        bot.log = Mock()
        bot.client = Mock()
        bot.client.favorite_video = AsyncMock(side_effect=OutboundDeliveryUnknown("unknown"))
        bot._koishi_likes = AsyncMock(return_value=True)
        await bot._like_and_favorite(VideoItem(BVID, 0, "测试"), {"engage": {"like": False}})
        self.assertEqual(bot.client.favorite_video.await_count, 2)  # one daily, one favorites
        bot.state.record_history.assert_not_called()
        self.assertTrue(all("SUCCESS" not in c.args for c in bot.log.call_args_list))


class SearchItemTests(unittest.IsolatedAsyncioTestCase):
    async def test_search_keeps_confirmed_part_links_and_matching_cids(self):
        client = BiliClient("unused", min_gap_seconds=0)
        url = "https://www.bilibili.com/video/" + BVID
        rows = [
            {"cid": "123"}, {"cid": 456, "page": 1}, {"cid": 789, "p": 2},
            {"cid": 987, "arcurl": url + "?p=3"},
            {"cid": None}, {"cid": -1}, {"cid": "invalid"}, {"cid": 1.5}, {"cid": True},
            {"cid": 111, "arcurl": url + "?p=2", "p": 2},
            {"cid": 222, "arcurl": url.replace("www.bilibili.com", "example.org") + "?p=2", "p": 2},
            {"cid": 333, "arcurl": url.replace(BVID, "BV1yy411c7mD") + "?p=2", "p": 2},
            {"cid": 444, "arcurl": url + "?p=1&p=2"},
        ]
        async def respond(request):
            return httpx.Response(200, json={"code": 0, "data": {"result": [dict(r, bvid=BVID) for r in rows]}})

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
            client._http_client = AsyncMock(return_value=transport)
            items = await client.search_videos("测试", max_results=20)
            self.assertEqual([v.cid for v in items], [123, 456, 0, 0, 0, 0, 0, 0, 0, 111, 0, 0, 0])
            self.assertEqual([v.url for v in items], [url] * 3 + [url + "?p=3"] + [url] * 5
                             + [url + "?p=2"] + [url] * 3)
