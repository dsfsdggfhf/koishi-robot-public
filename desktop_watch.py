"""Local scheduled check. Does not start the bot or send platform messages."""
from __future__ import annotations

import base64
import json
from pathlib import Path
import subprocess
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


def balloon(message):
    # All text comes from the fixed strings above and numeric counts.
    code = """
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$n = New-Object System.Windows.Forms.NotifyIcon
try {
  $n.Icon = [System.Drawing.SystemIcons]::Information
  $n.Visible = $true
  $n.ShowBalloonTip(8000, 'Koishi', '""" + message.replace("'", "''") + """', [System.Windows.Forms.ToolTipIcon]::Warning)
  Start-Sleep -Seconds 10
} finally { $n.Dispose() }
"""
    try:
        result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-WindowStyle', 'Hidden',
                                 '-EncodedCommand', base64.b64encode(code.encode('utf-16-le')).decode()],
                                creationflags=subprocess.CREATE_NO_WINDOW, timeout=25, capture_output=True)
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


if __name__ == '__main__' and not detected():
    update(ROOT, time.time(), balloon)
