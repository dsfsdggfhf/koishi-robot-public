import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

import desktop_watch as watch
from bili_social_bot import game_guard as game
from bili_social_bot.bili_client import BiliClient, FavoriteFolderLimit
from bili_social_bot.bot import SocialBot
from bili_social_bot.utils import save_json_atomic


class DesktopProtection(unittest.TestCase):
    def test_shell_notification_uses_literal_text(self):
        shell = Mock(NIM_ADD=0, NIM_MODIFY=1, NIM_DELETE=2, NIF_ICON=2, NIF_TIP=4,
                     NIF_INFO=16, NIIF_WARNING=2)
        shell.CreateWindow.return_value = 12
        shell.PumpWaitingMessages.return_value = 1
        with patch('subprocess.Popen', side_effect=AssertionError('unexpected subprocess')):
            self.assertTrue(watch._notify(shell, Mock(), "通知 '测试'"))
        calls = shell.Shell_NotifyIcon.call_args_list
        self.assertEqual([c.args[0] for c in calls], [0, 1, 2])
        self.assertEqual(calls[1].args[1][6], "通知 '测试'")
        shell.DestroyWindow.assert_called_once_with(12)

    def test_failed_notification_releases_window(self):
        shell = Mock(NIM_ADD=0, NIM_MODIFY=1, NIM_DELETE=2, NIF_ICON=2, NIF_TIP=4)
        shell.CreateWindow.return_value = 12
        shell.Shell_NotifyIcon.side_effect = [None, OSError(), None]
        with self.assertRaises(OSError):
            watch._notify(shell, Mock(), '警告')
        shell.Shell_NotifyIcon.assert_called_with(2, (12, 1))
        shell.DestroyWindow.assert_called_once_with(12)

    def test_game_names(self):
        for name in ("HELLDIVERS2.exe", "dontstarve_steam_x64.exe", "th11.exe", "Game-Win64-Shipping.exe"):
            self.assertTrue(game.is_game(name))
        for name in ("steam.exe", "steamwebhelper.exe", "python.exe", "explorer.exe"):
            self.assertFalse(game.is_game(name))

    def test_game_wait_and_resume(self):
        g = game.GameGate()
        clock = Mock()
        clock.monotonic.side_effect = [100, 102, 115, 161]
        with patch.object(game, 'time', clock), patch.object(game, 'detected', side_effect=[True, False, False]), \
             patch.object(game.asyncio, 'sleep', new=AsyncMock()) as sleep:
            log = Mock()
            asyncio.run(g.wait(log))
            self.assertEqual(sleep.await_count, 2)
            self.assertEqual(log.call_count, 2)

    def test_offline_and_manual_pause(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            notify = Mock(return_value=True)
            watch.update(root, 10000, notify)
            notify.assert_not_called()
            watch.update(root, 10300, notify)
            watch.update(root, 10600, notify)
            notify.assert_called_once()
            (root / '.supervisor_stop').touch()
            self.assertEqual(watch.update(root, 10900, notify), {})

    def test_capacity(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(watch, 'process_matches', return_value=True):
            root = Path(temp)
            for mode in watch.MODES:
                (root / f'.{mode}.lock').write_text("1")
            notify = Mock(return_value=True)
            for count in (89, 90, 95):
                save_json_atomic(root / 'data/favorite_capacity.json', {'at': 10000, 'count': count})
                watch.update(root, 10001, notify)
            notify.assert_called_once()
            self.assertEqual(watch.problems(root, 100000), {})

    def test_archive_never_writes_to_public_month(self):
        client = BiliClient('unused', min_gap_seconds=0)
        client.uid = 10
        client.credential = object()
        for title in ('2026年12月', '2026年12月 02'):
            rows = [{'id': 5, 'title': '2026年12月', 'attr': 55, 'fav_state': 0}]
            if title.endswith('02'):
                rows.append(dict(rows[0], id=6, title=title))
            rows[-1]['attr'] = 54
            with patch('bili_social_bot.bili_client.favorite_list.get_video_favorite_list',
                       new=AsyncMock(return_value={'list': rows})):
                with self.assertRaises(FavoriteFolderLimit):
                    asyncio.run(client._favorite_parts('2026年12月', object()))

    def test_monthly_folder(self):
        bot = Mock()
        bot._favorite_with_retry = AsyncMock()
        bot._koishi_likes = AsyncMock(return_value=False)
        asyncio.run(SocialBot._like_and_favorite(bot, Mock(), {'engage': {'like': False}}))
        self.assertRegex(bot._favorite_with_retry.await_args.args[1], r"^\d{4}年\d{2}月$")
