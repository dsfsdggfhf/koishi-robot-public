"""Cooperative, local-only Windows game protection for desktop workers."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
import re
import time

from runtime_identity import windows_processes


def is_game(name: str) -> bool:
    name = name.casefold()
    return (name in {"helldivers2.exe", "dontstarve_steam.exe", "dontstarve.exe",
                     "dontstarve_steam_x64.exe", "cs2.exe", "eldenring.exe",
                     "gta5.exe", "genshinimpact.exe", "yuanshen.exe", "starrail.exe",
                     "league of legends.exe", "overwatch.exe", "dota2.exe"}
            or name.endswith(("-win64-shipping.exe", "-win32-shipping.exe"))
            or bool(re.fullmatch(r"th[0-9]{2,3}(?:e|_jp)?\.exe", name)))


def foreground_game() -> bool:
    import ctypes
    from ctypes import wintypes as w
    state = ctypes.c_int()
    shell = ctypes.WinDLL("shell32")
    if shell.SHQueryUserNotificationState(ctypes.byref(state)) == 0 and state.value in (2, 3, 4):
        return True
    user = ctypes.WinDLL("user32")
    user.GetForegroundWindow.restype = w.HWND
    user.GetWindowThreadProcessId.argtypes = (w.HWND, ctypes.POINTER(w.DWORD))
    pid = w.DWORD()
    user.GetWindowThreadProcessId(user.GetForegroundWindow(), ctypes.byref(pid))
    if not pid.value:
        return False
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = w.HANDLE
    kernel.OpenProcess.argtypes = (w.DWORD, w.BOOL, w.DWORD)
    kernel.CloseHandle.argtypes = (w.HANDLE,)
    kernel.QueryFullProcessImageNameW.argtypes = (w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD))
    handle = kernel.OpenProcess(0x1000, False, pid.value)
    if not handle:
        return False
    try:
        path = ctypes.create_unicode_buffer(32768)
        length = w.DWORD(len(path))
        if not kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(length)):
            return False
        image = path.value.casefold()
        return any(part in image for part in ("\\steamapps\\common\\", "\\epic games\\", "\\xboxgames\\")) and (
            Path(image).name not in {"wallpaper32.exe", "wallpaper64.exe", "steamwebhelper.exe"})
    finally:
        kernel.CloseHandle(handle)


def detected() -> bool:
    if os.name != "nt":
        return False
    try:
        return foreground_game() or any(is_game(name) for _, name in windows_processes())
    except (AttributeError, OSError):
        return False


class GameGate:
    def __init__(self):
        self.next_check = self.until = 0.0

    def busy(self) -> bool:
        now = time.monotonic()
        if now >= self.next_check:
            self.next_check = now + 3
            if detected():
                self.until = now + 60
        return now < self.until

    async def wait(self, log):
        if self.busy():
            log("检测到游戏或全屏，暂缓新的本机任务。")
            while self.busy():
                await asyncio.sleep(10)
            log("游戏或全屏已结束，恢复本机任务。")


gate = GameGate()
