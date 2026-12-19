"""Optional PC-first recognition for explicit, single-image character questions.

The service uses a private Unix socket. An SSH forced command owns that socket
only while a desktop is attached. No inbound network listener or request files.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
import re
import sys

PREFIX = "data:image/jpeg;base64,"
MAX_IMAGE = 2_000_000
SOCKET = "desktop-role.sock"
NAME = re.compile(r"[\u3400-\u9fff·○（）A-Za-z]{1,32}")


class DesktopRoles:
    def __init__(self, path: Path, names):
        self.path = path
        self.names = frozenset(names)
        self.busy = False

    @classmethod
    def load(cls, private: Path):
        file = private / "desktop_roles.json"
        try:
            if file.stat().st_size > 100_000:
                return None
            doc = json.loads(file.read_text(encoding="utf-8"))
            if not isinstance(doc, dict) or doc.get("enabled") is not True:
                return None
            names = doc.get("roles")
            if (not isinstance(names, list) or not 1 <= len(names) <= 1000
                    or not all(isinstance(s, str) and NAME.fullmatch(s) for s in names)):
                return None
            return cls(private / SOCKET, names)
        except (OSError, ValueError):
            return None

    async def _query(self, payload: bytes) -> str:
        reader, writer = await asyncio.open_unix_connection(str(self.path), limit=160)
        try:
            # A sleeping PC with a stale SSH connection must not delay the API.
            if await asyncio.wait_for(reader.readline(), 1.0) != b"ready\n":
                return ""
            writer.write(payload + b"\n")
            await writer.drain()
            line = await reader.readline()
            if not line.endswith(b"\n"):
                return ""
            name = line[:-1].decode("utf-8")
            return name if name in self.names else ""
        finally:
            writer.close()

    async def lookup(self, image: str) -> str:
        if (self.busy or not isinstance(image, str) or not image.startswith(PREFIX)
                or not len(PREFIX) < len(image) <= MAX_IMAGE):
            return ""
        payload = image[len(PREFIX):]
        if not re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", payload):
            return ""
        self.busy = True
        try:
            return await asyncio.wait_for(self._query(payload.encode("ascii")), 8.0)
        except (FileNotFoundError, ConnectionRefusedError):
            return ""
        except Exception as exc:
            logging.info("desktop role unavailable (%s)", type(exc).__name__)
            return ""
        finally:
            self.busy = False


def serve(private: Path):
    """Linux side of the restricted SSH session. One request at a time."""
    import fcntl
    import secrets
    import select
    import signal
    import socket

    if DesktopRoles.load(private) is None:
        return
    os.umask(0o077)
    path = private / SOCKET
    inp, out = sys.stdin.buffer, sys.stdout.buffer

    def exchange(command, payload=b""):
        # A new nonce per frame prevents a late answer crossing requests.
        nonce = secrets.token_hex(12).encode("ascii") + b" "
        out.write(nonce + command + payload + b"\n")
        out.flush()
        line = inp.readline(160)
        if not line.startswith(nonce) or not line.endswith(b"\n"):
            raise EOFError
        return line[len(nonce):-1]

    with (private / "desktop-role.lock").open("a") as lock, socket.socket(socket.AF_UNIX) as listener:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if path.is_socket():
            path.unlink()
        listener.bind(str(path))
        listener.listen(1)
        try:
            while True:
                # Detect half-open sessions even when there are no questions.
                ready, _, _ = select.select([listener, inp], [], [], 20)
                if inp in ready:
                    return
                signal.alarm(12)
                try:
                    if listener not in ready:
                        if exchange(b"ping") != b"pong":
                            return
                        continue
                    conn, _ = listener.accept()
                    with conn:
                        conn.settimeout(2)
                        try:
                            if exchange(b"check") != b"ready":
                                conn.sendall(b"skip\n")
                                continue
                            conn.sendall(b"ready\n")
                            with conn.makefile("rb") as f:
                                line = f.readline(MAX_IMAGE + 1)
                            if len(line) > MAX_IMAGE or not line.endswith(b"\n"):
                                continue
                            result = exchange(b"image ", line[:-1])
                            conn.sendall(result + b"\n")
                        except (ConnectionError, TimeoutError):
                            # Caller cancelled or timed out. Discard this answer.
                            continue
                finally:
                    signal.alarm(0)
        finally:
            path.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        serve(Path(sys.argv[1]))
    except (EOFError, OSError):
        sys.exit(1)
