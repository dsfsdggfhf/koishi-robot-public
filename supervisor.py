"""机器人守护进程：一键启动 + 监控 + 掉线自动重启。

用法：
    python supervisor.py            # 启动并守护（run / chat-run / health-run）
    python supervisor.py once       # 只启动一次，不守护
    python supervisor.py stop       # 停止所有机器人进程
    python supervisor.py resume     # 明确解除人工暂停并启动守护

守护逻辑：
- 启动三个子进程（main.py run / chat-run / health-run）
- 每秒检查一次子进程存活；进程退出（崩溃/被杀）时自动重新拉起
- 连续重启失败（如登录失效）超过 N 次会暂停该进程并告警，避免无限循环
- 日志写入 logs/supervisor.log
"""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from runtime_identity import process_matches, owned_pids

ROOT = Path(__file__).resolve().parent
LOG_FILE = ROOT / "logs" / "supervisor.log"
LOCK_FILE = ROOT / ".supervisor.lock"
PYTHON = sys.executable or "python"


def _no_window_kwargs() -> dict:
    """Windows 下阻止子进程新建"可见的"控制台窗口。

    守护进程由 pythonw.exe 启动（没有控制台），此时 spawn powershell 会被
    系统新建一个控制台窗口并显示出来。只影响窗口可见性，不改变行为。
    """
    if os.name != "nt":
        return {}
    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0  # SW_HIDE
        return {"creationflags": subprocess.CREATE_NO_WINDOW, "startupinfo": si}
    except Exception:
        return {}

PROCS = [
    {"name": "run", "args": [PYTHON, "-u", str(ROOT / "main.py"), "run"]},
    {"name": "chat-run", "args": [PYTHON, "-u", str(ROOT / "main.py"), "chat-run"]},
    {"name": "health-run", "args": [PYTHON, "-u", str(ROOT / "main.py"), "health-run"]},
]

MAX_CONSECUTIVE_FAILS = 5   # 连续失败多少次后暂停该进程
PAUSE_SECONDS = 300          # 暂停时长
CHECK_INTERVAL = 2.0         # 存活检查间隔（秒）
STABLE_SECONDS = 60.0        # 持续存活之后才清除连续崩溃计数


def _pid_alive(pid: int) -> bool:
    return process_matches(pid, ROOT, 'supervisor') is not False


def acquire_lock() -> bool:
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(str(LOCK_FILE), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(str(os.getpid()))
            return True
        except FileExistsError:
            try:
                old_pid = int(LOCK_FILE.read_text(encoding="utf-8").strip())
            except Exception:
                old_pid = 0
            if old_pid and _pid_alive(old_pid):
                return False
            try:
                LOCK_FILE.unlink()
            except FileNotFoundError:
                pass
            except Exception:
                return False
    return False


def release_lock() -> None:
    try:
        if LOCK_FILE.read_text(encoding="utf-8").strip() == str(os.getpid()):
            LOCK_FILE.unlink(missing_ok=True)
    except Exception:
        pass


def log(msg: str) -> None:
    line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    try:
        # 控制台可能不是 UTF-8（如 cp1252），打印中文会崩；统一用 UTF-8 写日志，
        # 控制台 print 失败不影响主流程。
        import sys as _sys
        if _sys.stdout and hasattr(_sys.stdout, "reconfigure"):
            _sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        print(line, flush=True)
    except Exception:
        pass
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def _cim_name_filter() -> str:
    """子进程是 pythonw.exe 启动的，只过滤 python.exe 会一个都查不到。

    历史 bug：find_existing / is_running / stop_all 都用 Name='python.exe'，
    于是 (a) stop 命令杀不掉任何子进程；(b) 锁文件丢失时 is_running 看不见
    正在跑的 pythonw 子进程，会再拉一个副本起来（重复请求、重复评论）。
    """
    return "Name='python.exe' or Name='pythonw.exe'"


def find_existing() -> list:
    return [pid for proc in PROCS for pid in owned_pids(ROOT, proc['name'])]


def _mode_lock_path(name: str) -> Path:
    return ROOT / f".{name}.lock"


def _locked_pid(name: str) -> int:
    try:
        return int(_mode_lock_path(name).read_text(encoding="utf-8").strip())
    except Exception:
        return 0


def _unlock_if_stale(name: str) -> bool:
    lock_path = _mode_lock_path(name)
    pid = _locked_pid(name)
    if pid and process_matches(pid, ROOT, name) is not False:
        return True
    if lock_path.exists():
        lock_path.unlink(missing_ok=True)
        log(f"已清理非本服务或陈旧锁文件：{lock_path.name}")
    return False


def is_running(name: str) -> bool:
    if _unlock_if_stale(name):
        return True
    return bool(owned_pids(ROOT, name))


def stop_all() -> int:
    # Only stop processes whose absolute command proves ownership of this root.
    (ROOT / '.supervisor_stop').write_text('stop', encoding='utf-8')
    killed = 0
    for mode in ['run', 'chat-run', 'health-run', 'supervisor']:
        pids = set(owned_pids(ROOT, mode))
        lock = ROOT / ('.supervisor.lock' if mode == 'supervisor' else f'.{mode}.lock')
        try:
            pids.add(int(lock.read_text(encoding='utf-8').strip()))
        except (OSError, ValueError):
            pass
        for pid in pids:
            if pid == os.getpid() or process_matches(pid, ROOT, mode) is not True:
                continue
            try:
                import signal
                os.kill(pid, signal.SIGTERM)
                killed += 1
            except OSError:
                pass
    log(f'已停止经核验的本目录进程 {killed} 个；未触碰其它应用。')
    return killed


def launch_one(proc: dict) -> None:
    """启动单个子进程（继承父进程的 stdout 到日志/控制台）。"""
    if (ROOT / '.supervisor_stop').exists():
        return
    logfile = None
    try:
        # 子进程输出重定向到对应日志文件，避免控制台混杂
        (ROOT / "logs").mkdir(parents=True, exist_ok=True)
        logfile = open(ROOT / "logs" / f"supervised_{proc['name']}.log", "a", encoding="utf-8")
        p = subprocess.Popen(
            proc["args"],
            cwd=str(ROOT),
            stdout=logfile,
            stderr=logfile,
            stdin=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        logfile.close()
        proc["proc"] = p
        proc.setdefault("fails", 0)
        proc["started_at"] = time.monotonic()
        proc["paused_until"] = 0.0
        log(f"已启动 {proc['name']} (PID={p.pid})")
    except Exception as exc:
        try:
            if logfile:
                logfile.close()
        except Exception:
            pass
        log(f"启动 {proc['name']} 失败：{exc}")
        proc["proc"] = None
        proc["fails"] = proc.get("fails", 0) + 1
        proc["paused_until"] = time.time() + PAUSE_SECONDS


async def supervise() -> None:
    if (ROOT / '.supervisor_stop').exists():
        log('机器人保持人工暂停；请使用 python supervisor.py resume 恢复。')
        return
    log("=" * 50)
    log("守护进程启动：管理 " + ", ".join(p["name"] for p in PROCS))
    log("=" * 50)

    for proc in PROCS:
        proc["proc"] = None
        proc["fails"] = 0
        proc["paused_until"] = 0.0

    # 如果已有进程在跑，先接管（不重复启动）
    for proc in PROCS:
        if is_running(proc["name"]):
            log(f"{proc['name']} 已在运行，跳过启动（交由守护监控）")
        else:
            launch_one(proc)

    while True:
        await asyncio.sleep(CHECK_INTERVAL)
        # stop_all 写标志后，循环尽快退出，不再拉起任何进程。
        if (ROOT / ".supervisor_stop").exists():
            log("检测到停止标志，守护进程退出（不再拉起子进程）")
            break
        for proc in PROCS:
            name = proc["name"]
            # 暂停期内不尝试重启
            if time.time() < proc.get("paused_until", 0.0):
                continue
            p = proc.get("proc")
            alive = False
            if p is not None and p.poll() is None:
                alive = True
            if not alive and is_running(name):
                # 进程在跑但句柄丢了（比如从外部启动）→ 视为存活
                alive = True
                proc["proc"] = None
            if alive:
                started_at = proc.setdefault("started_at", time.monotonic())
                if time.monotonic() - started_at >= STABLE_SECONDS:
                    proc["fails"] = 0
                continue
            # 进程死了 → 重启。检查退出码：run 登录失效用 SystemExit(2) 退出（需人工 login），
            # 此时暂停更久（1 小时），避免无限自动重启空转。
            exit_code = None
            p = proc.get("proc")
            if p is not None:
                try:
                    exit_code = p.returncode
                except Exception:
                    exit_code = None
            if exit_code == 2:
                log(f"{name} 以退出码 2 退出（登录连续失败或 Cookie 无效），暂停 60 分钟")
                proc["paused_until"] = time.time() + 3600
                proc["proc"] = None
                proc["fails"] = 0
                continue
            if exit_code == 3:
                log(f"{name} 以退出码 3 退出（已有实例/锁冲突），短暂停 30 秒后重查")
                proc["paused_until"] = time.time() + 30
                proc["proc"] = None
                proc["fails"] = 0
                continue
            if p is None:
                # A completed pause must start a new attempt rather than inspect
                # the old child's exit code again and extend the pause forever.
                launch_one(proc)
                continue
            proc["fails"] = proc.get("fails", 0) + 1
            if proc["fails"] >= MAX_CONSECUTIVE_FAILS:
                log(f"{name} 连续失败 {proc['fails']} 次，暂停 {PAUSE_SECONDS // 60} 分钟后重试（可能登录失效或配置错误）")
                proc["paused_until"] = time.time() + PAUSE_SECONDS
                proc["proc"] = None
                proc["fails"] = 0
                continue
            log(f"检测到 {name} 掉线（失败第 {proc['fails']} 次），自动重启...")
            launch_one(proc)


async def run_once_only() -> None:
    """一次性启动（不守护），启动后返回。"""
    if (ROOT / '.supervisor_stop').exists():
        log('机器人保持人工暂停；请使用 python supervisor.py resume-once 恢复。')
        return
    for proc in PROCS:
        if is_running(proc["name"]):
            log(f"{proc['name']} 已在运行，跳过")
        else:
            launch_one(proc)
    log("一次性启动完成（不守护，进程退出后不会自动重启）")


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "stop":
        stop_all()
        return 0
    if cmd in {'resume', 'resume-once'}:
        (ROOT / '.supervisor_stop').unlink(missing_ok=True)
    if (ROOT / '.supervisor_stop').exists():
        log('机器人保持人工暂停；请使用 python supervisor.py resume 恢复。')
        return 0
    if not acquire_lock():
        log("已有 supervisor 实例在运行，拒绝重复启动")
        return 3
    try:
        if cmd in {"once", "resume-once"}:
            asyncio.run(run_once_only())
        else:
            asyncio.run(supervise())
        return 0
    except KeyboardInterrupt:
        log("收到 Ctrl+C，守护退出（子进程继续运行）")
        return 0
    finally:
        release_lock()


if __name__ == "__main__":
    raise SystemExit(main())
