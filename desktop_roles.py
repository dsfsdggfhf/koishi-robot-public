"""Optional Windows companion for cloud image questions. Never sends a DM."""
from __future__ import annotations

import base64
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from cloud_social.desktop_roles import MAX_IMAGE, NAME

ROOT = Path(__file__).resolve().parent
SCRIPT = ROOT / "desktop_roles.py"
WINDOW_FLAGS = (getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | getattr(subprocess, "IDLE_PRIORITY_CLASS", 0))


def available() -> bool:
    from bili_social_bot.game_guard import gate
    from runtime_identity import process_matches
    try:
        if (ROOT / ".supervisor_stop").exists() or gate.busy():
            return False
        pid = int((ROOT / ".supervisor.lock").read_text(encoding="utf-8").strip())
        return process_matches(pid, ROOT, "supervisor") is True
    except (OSError, ValueError):
        return False


def role_settings():
    from bili_social_bot.character_recognition import LocalCharacterRecognizer
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))["media_understanding"]
    if not cfg.get("enabled") or not cfg.get("character_vote_enabled", True):
        raise ValueError("disabled")
    return LocalCharacterRecognizer(cfg).aliases(), float(cfg.get("wd_min_score", .6))


def allowed_roles():
    """Deployment helper. The cloud needs a name list only, never desktop settings."""
    import csv
    from bili_social_bot.role_names import single_image_wd_alias_map, canonical_role
    from bili_social_bot.wd_tagger import TAGS
    aliases = single_image_wd_alias_map(role_settings()[0])
    with TAGS.open(encoding="utf-8-sig") as file:
        names = {canonical_role(row["name"], aliases)
                 for row in csv.DictReader(file) if row["category"] == "4"}
    return sorted(s for s in names if NAME.fullmatch(s))


def recognize(encoded: bytes) -> str:
    """Only accept an in-memory, bounded JPEG. No remote URL or filename."""
    from PIL import Image
    if not 0 < len(encoded) <= MAX_IMAGE:
        return ""
    image = io.BytesIO(base64.b64decode(encoded, validate=True))
    with Image.open(image, formats=["JPEG"]) as im:
        if max(im.size) > 768 or min(im.size) < 48:
            return ""
        im.verify()
    image.seek(0)
    from bili_social_bot.role_identity import single_image_role
    from bili_social_bot.wd_tagger import WDTagger
    aliases, threshold = role_settings()
    tagger = WDTagger(single_cpu=True)
    if not tagger.available():
        return ""
    return single_image_role(tagger.predict(image, topk=3), aliases, threshold)


def classify(encoded: bytes) -> bytes:
    # A short-lived process bounds both the inference time and resident memory.
    python = Path(sys.executable).with_name("python.exe") if os.name == "nt" else Path(sys.executable)
    env = dict(os.environ, OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1")
    try:
        r = subprocess.run([str(python), "-B", str(SCRIPT), "--one"], cwd=ROOT,
                           input=encoded, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           timeout=6.0, creationflags=WINDOW_FLAGS, env=env)
        if r.returncode == 0 and NAME.fullmatch(r.stdout.decode("utf-8")):
            return r.stdout
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return b"-"


def respond(line: bytes) -> bytes:
    if len(line) > MAX_IMAGE + 32 or not line.endswith(b"\n"):
        raise ValueError("invalid frame")
    nonce, _, command = line[:-1].partition(b" ")
    if not re.fullmatch(rb"[0-9a-f]{24}", nonce):
        raise ValueError("invalid request id")
    result = b"-"
    if command == b"ping":
        result = b"pong"
    elif command == b"check":
        result = b"ready" if available() else b"skip"
    elif command.startswith(b"image ") and available():
        result = classify(command[6:])
    return nonce + b" " + result + b"\n"


def connect(folder: Path):
    config = json.loads((folder / "endpoint.json").read_text(encoding="utf-8"))
    if not re.fullmatch(r"[a-z_][a-z0-9_-]*@[a-zA-Z0-9.-]+", config["target"]):
        raise ValueError("bad endpoint")
    ssh = Path(os.environ["SystemRoot"]) / "System32/OpenSSH/ssh.exe"
    args = [str(ssh), "-T", "-F", "none", "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
            "-o", "ClearAllForwardings=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", 'UserKnownHostsFile="' + (folder / "known_hosts").as_posix() + '"',
            "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=2",
            "-i", str(folder / "link_key"), "-p", str(int(config["port"])), config["target"]]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, creationflags=WINDOW_FLAGS) as link:
        try:
            while line := link.stdout.readline(MAX_IMAGE + 33):
                link.stdin.write(respond(line))
                link.stdin.flush()
        finally:
            if link.poll() is None:
                link.terminate()


def run():
    import msvcrt
    folder = Path(os.environ["LOCALAPPDATA"]) / "KoishiRoleLink"
    with (folder / "agent.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return
        delay = 2
        while (folder / "endpoint.json").is_file():
            start = time.monotonic()
            try:
                connect(folder)
            except (OSError, ValueError, KeyError):
                pass
            delay = 2 if time.monotonic() - start > 45 else min(delay * 2, 45)
            time.sleep(delay)


if __name__ == "__main__":
    os.chdir(ROOT)
    if sys.argv[1:] == ["--one"]:
        try:
            if available():
                name = recognize(sys.stdin.buffer.read(MAX_IMAGE + 1))
                if NAME.fullmatch(name):
                    sys.stdout.buffer.write(name.encode("utf-8"))
        except Exception:
            sys.exit(1)
    elif os.name == "nt" and sys.argv[1:] == ["--connect"]:
        run()
