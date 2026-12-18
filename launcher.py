from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from runtime_identity import process_matches

ROOT = Path(__file__).resolve().parent
PYTHON = sys.executable or "python"


def _pid_alive(pid_text: str, mode: str = 'supervisor') -> bool:
    return str(pid_text).isdigit() and process_matches(int(pid_text), ROOT, mode) is True


def _read_lock(name: str) -> str:
    try:
        return (ROOT / name).read_text(encoding="utf-8").strip()
    except Exception:
        return ""


def birthday_brief() -> str:
    """生日贺卡一行摘要（读不到就返回提示，绝不影响启动器）。"""
    try:
        from bili_social_bot.birthday_status import format_brief
        return format_brief()
    except Exception as exc:
        return f"生日贺卡：状态读取失败（{type(exc).__name__}）"


def show_birthday_card() -> int:
    """打印生日贺卡详细自查报告。"""
    header("Koishi Bili Bot - 生日贺卡自查")
    try:
        from bili_social_bot.birthday_status import format_report
        print(format_report())
    except Exception as exc:
        print(f"读取失败：{type(exc).__name__}: {exc}")
    return 0


def show_status() -> None:
    if (ROOT / '.supervisor_stop').exists():
        print('机器人已人工暂停，开机自启会继续保留暂停。')
    print("当前组件状态（RUNNING=运行中 / STOPPED=已停止）:")
    for name, lock in [
        ("supervisor", ".supervisor.lock"),
        ("run", ".run.lock"),
        ("chat-run", ".chat-run.lock"),
        ("health-run", ".health-run.lock"),
    ]:
        pid = _read_lock(lock)
        if not pid:
            print(f"  {name:<12} STOPPED  已停止（没有锁文件）")
        elif not pid.isdigit():
            print(f"  {name:<12} 已停止（锁文件内容无效）")
        elif process_matches(int(pid), ROOT, name) is None:
            print(f"  {name:<12} UNVERIFIED  不能确认锁对应本服务，未标为正常")
        elif _pid_alive(pid, name):
            print(f"  {name:<12} RUNNING  运行中  pid={pid}")
        else:
            print(f"  {name:<12} STOPPED  已停止（锁里的 pid={pid} 已不存在）")
    print()
    print("RUNNING 只表示核验过进程；业务是否成功请查看健康与互动记录。")


def supervisor_running() -> bool:
    pid = _read_lock(".supervisor.lock")
    return pid.isdigit() and process_matches(int(pid), ROOT, "supervisor") is not False


def header(title: str) -> None:
    print("==========================================")
    print(title)
    print("==========================================")
    print(f"Python: {PYTHON}")
    print()


def start_supervisor(*, resume: bool = False) -> int:
    if not resume and (ROOT / '.supervisor_stop').exists():
        print('机器人保持人工暂停。请在菜单选择 [6] 明确恢复，或运行 python launcher.py resume。')
        return 0
    if supervisor_running():
        header("Koishi Bili Bot - 状态窗口（机器人已经在运行）")
        print("已经有一个守护进程在跑了（在另一个窗口或后台）。")
        print("这个窗口只是【状态窗口】：直接关掉它不会停止机器人。")
        print("也不会重复启动第二个守护进程。")
        print()
        show_status()
        print(birthday_brief())
        print()
        print("如果你想恢复「前台守护窗口」（那个窗口活着=机器人活着）:")
        print("  1. 打开 一键启动.bat")
        print("  2. 选 [3] 停止全部机器人进程")
        print("  3. 再双击 启动机器人.bat")
        print()
        print("想看生日贺卡详情：一键启动.bat → [5]，或双击 检查生日贺卡.bat")
        print("模型、投递和生日状态请以业务检查结果为准。")
        return 0
    header("Koishi Bili Bot - 启动守护进程")
    print("这个窗口就是守护窗口，请不要随手关闭。")
    print("它会守护 run / chat-run / health-run，子进程崩了会自动拉回。")
    print()
    print(birthday_brief())
    print()
    print("正在启动守护进程，保持这个窗口开着……")
    print()
    command = 'resume' if resume else 'run'
    return subprocess.call([PYTHON, "-u", str(ROOT / "supervisor.py"), command], cwd=str(ROOT))


def stop_all() -> int:
    header("Koishi Bili Bot - Stop")
    code = subprocess.call([PYTHON, str(ROOT / "supervisor.py"), "stop"], cwd=str(ROOT))
    print()
    show_status()
    return code


def menu() -> int:
    header("Koishi Bili Bot - 菜单")
    print("[1] 启动守护窗口（推荐；保持这个窗口开着）")
    print("[2] 只启动一次，不守护（子进程崩了不会自动拉回）")
    print("[3] 停止守护进程和全部机器人子进程")
    print("[4] 查看状态（含生日贺卡一行摘要）")
    print("[5] 生日贺卡自查（今天谁生日 / 发没发 / 款式 / 头像 / 告警）")
    print("[6] 明确解除人工暂停并启动守护")
    print("[0] 退出")
    print()
    choice = input("输入编号后按回车：").strip()
    print()
    if choice == "1":
        return start_supervisor()
    if choice == "2":
        return subprocess.call([PYTHON, str(ROOT / "supervisor.py"), "once"], cwd=str(ROOT))
    if choice == "3":
        return stop_all()
    if choice == "4":
        show_status()
        print(birthday_brief())
        return 0
    if choice == "5":
        return show_birthday_card()
    if choice == "6":
        return start_supervisor(resume=True)
    print("已退出。")
    return 0


if __name__ == "__main__":
    os.chdir(ROOT)
    mode = sys.argv[1].lower() if len(sys.argv) > 1 else "menu"
    code = 0
    try:
        if mode == "start":
            code = start_supervisor()
        elif mode == "resume":
            code = start_supervisor(resume=True)
        elif mode == "stop":
            code = stop_all()
        elif mode == "status":
            show_status()
            print(birthday_brief())
        elif mode in ("card", "birthday"):
            code = show_birthday_card()
        else:
            code = menu()
    finally:
        print()
        try:
            if mode in {"status", "menu", "start", "resume"} and supervisor_running():
                input("这只是状态/菜单窗口，按回车关闭它。机器人继续运行……")
            else:
                input("按回车关闭这个窗口……")
        except EOFError:
            # 非交互场景（脚本调用/pwsh）没有 stdin，不能因此抛栈
            pass
    raise SystemExit(code)
