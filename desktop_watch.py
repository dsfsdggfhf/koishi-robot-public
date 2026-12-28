"""Local scheduled check. Does not start the bot or send platform messages."""
from __future__ import annotations

import json
from pathlib import Path
import time

from bili_social_bot.game_guard import detected
from bili_social_bot.utils import save_json_atomic
from runtime_identity import process_matches

ROOT = Path(__file__).resolve().parent
MODES = ('supervisor', 'run', 'chat-run', 'health-run')


def load(path):
    try:
        data = json.loads(path.read_bytes())
        return data if isinstance(data, dict) else {}
    except (ValueError, OSError):
        return {}


def problems(root, now):
    if (root / '.supervisor_stop').exists():
        return {}
    result = {}
    missing = []
    for mode in MODES:
        try:
            pid = int((root / f'.{mode}.lock').read_text('utf8').strip())
            if process_matches(pid, root, mode) is not False:
                continue
        except (ValueError, OSError):
            pass
        missing.append(mode)
    if missing:
        result['offline'] = '本机服务未运行 ' + '、'.join(missing)
    capacity = load(root / 'data/favorite_capacity.json')
    if now - capacity.get('at', 0) < 86400 and capacity.get('count', 0) >= 90:
        result['capacity'] = f"收藏夹已用 {int(capacity['count'])} 个，请检查剩余容量。"
    return result


def update(root, now, notify):
    path = root / 'data/desktop_watch.json'
    prev = load(path)
    current = {}
    for kind, message in problems(root, now).items():
        old = prev.get(kind, {})
        first = old.get('first', now)
        last = old.get('notified', 0)
        if (kind != 'offline' or now - first >= 240) and (not last or now - last >= 21600):
            if notify(message):
                last = now
        current[kind] = dict(first=first, notified=last, message=message)
    if current != prev or not path.exists():
        save_json_atomic(path, current)
    return current


def _notify(shell, constants, message):
    """Submit a native tray notification and keep its owner alive while displayed."""
    title = "Koishi"
    icon = shell.LoadIcon(0, constants.IDI_INFORMATION)
    hwnd = shell.CreateWindow("STATIC", title, 0, 0, 0, 0, 0, 0, 0, 0, None)
    key = (hwnd, 1)
    try:
        shell.Shell_NotifyIcon(shell.NIM_ADD, (*key, shell.NIF_ICON | shell.NIF_TIP, 0, icon, title))
        try:
            shell.Shell_NotifyIcon(shell.NIM_MODIFY, (
                *key, shell.NIF_INFO, 0, icon, title, message[:250], 8000, title, shell.NIIF_WARNING,
            ))
            for _ in range(100):
                if shell.PumpWaitingMessages():
                    break
                time.sleep(0.1)
            return True
        finally:
            shell.Shell_NotifyIcon(shell.NIM_DELETE, key)
    finally:
        shell.DestroyWindow(hwnd)


def balloon(message):
    try:
        import win32con
        import win32gui
    except ImportError:
        return False
    try:
        return _notify(win32gui, win32con, message)
    except (OSError, win32gui.error, ValueError, TypeError):
        # A failed submission must not consume the notification cooldown.
        return False


if __name__ == '__main__' and not detected():
    update(ROOT, time.time(), balloon)
