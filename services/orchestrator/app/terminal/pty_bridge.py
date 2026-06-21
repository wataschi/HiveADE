"""Asyncio WebSocket PTY bridge with named sessions and OSC 133 shell integration."""
from __future__ import annotations

import asyncio
import os
import pty
import tempfile
import termios
import time
from collections import deque
from pathlib import Path
from typing import Awaitable, Callable

from app.config import settings

MAX_SESSIONS = 16
# On-disk scrollback so terminal history survives orchestrator restarts.
HISTORY_TAIL_BYTES = 100_000
HISTORY_MAX_BYTES = 512_000


def _history_dir() -> Path | None:
    try:
        d = Path(settings.hiveade_db).parent / "terminal-history"
        d.mkdir(parents=True, exist_ok=True)
        return d
    except OSError:
        return None

# Bash shell integration: emits OSC 133 markers so the UI can build
# Warp-style command blocks (A=prompt, B=input start, C=pre-exec, D=exit code).
_SHELL_INTEGRATION = r"""
[ -f /etc/bash.bashrc ] && source /etc/bash.bashrc
[ -f "$HOME/.bashrc" ] && source "$HOME/.bashrc"
__hiveade_first=1
__hiveade_prompt() {
  local ec=$?
  if [ -z "$__hiveade_first" ]; then printf '\033]133;D;%s\007' "$ec"; fi
  __hiveade_first=
  printf '\033]133;A\007'
}
PROMPT_COMMAND=__hiveade_prompt
PS0='\e]133;C\a'
PS1="${PS1:-\u@\h:\w\$ }"'\[\e]133;B\a\]'
"""

_rcfile_path: str | None = None


def _rcfile() -> str:
    global _rcfile_path
    if _rcfile_path is None or not os.path.exists(_rcfile_path):
        fd, path = tempfile.mkstemp(prefix="hiveade-shell-", suffix=".bash")
        with os.fdopen(fd, "w") as f:
            f.write(_SHELL_INTEGRATION)
        _rcfile_path = path
    return _rcfile_path


class PtySession:
    def __init__(self, session_id: str, cwd: str | None = None, shell: str | None = None) -> None:
        self.session_id = session_id
        self.cwd = cwd or os.getcwd()
        self.shell = shell or os.environ.get("SHELL", "/bin/bash")
        self.master_fd: int | None = None
        self.pid: int | None = None
        self.alive = False
        self.last_used = time.time()
        # Scrollback replay buffer (~512 chunks of <=4KB).
        self.buffer: deque[bytes] = deque(maxlen=512)
        # Extra raw-byte listeners (agent exec capture) besides the websocket.
        self._taps: list[Callable[[bytes], None]] = []
        self._send: Callable[[str], Awaitable[None]] | None = None
        self._reader_task: asyncio.Task | None = None
        self._history_bytes = 0
        self.history_path: Path | None = None
        hdir = _history_dir()
        if hdir is not None:
            safe = "".join(c for c in session_id if c.isalnum() or c in "-_") or "default"
            self.history_path = hdir / f"{safe}.log"

    def _load_history(self) -> None:
        """Seed the replay buffer with the persisted scrollback tail."""
        if not self.history_path or not self.history_path.exists():
            return
        try:
            data = self.history_path.read_bytes()
        except OSError:
            return
        self._history_bytes = len(data)
        tail = data[-HISTORY_TAIL_BYTES:]
        if tail:
            self.buffer.append(tail)

    def _persist(self, data: bytes) -> None:
        if not self.history_path:
            return
        try:
            with open(self.history_path, "ab") as f:
                f.write(data)
            self._history_bytes += len(data)
            if self._history_bytes > HISTORY_MAX_BYTES:
                tail = self.history_path.read_bytes()[-HISTORY_TAIL_BYTES:]
                self.history_path.write_bytes(tail)
                self._history_bytes = len(tail)
        except OSError:
            pass

    def clear_history(self) -> None:
        self.buffer.clear()
        self._history_bytes = 0
        if self.history_path:
            try:
                self.history_path.write_bytes(b"")
            except OSError:
                pass

    def delete_history(self) -> None:
        self.buffer.clear()
        self._history_bytes = 0
        if self.history_path:
            try:
                self.history_path.unlink(missing_ok=True)
            except OSError:
                pass

    def spawn(self) -> int:
        self._load_history()
        env = dict(os.environ)
        env.setdefault("TERM", "xterm-256color")
        env.setdefault("COLORTERM", "truecolor")
        is_bash = os.path.basename(self.shell) in ("bash", "bash.exe")
        rc = _rcfile() if is_bash else None
        pid, master = pty.fork()
        if pid == 0:
            try:
                os.chdir(self.cwd)
            except OSError:
                pass
            argv = [self.shell, "--rcfile", rc, "-i"] if rc else [self.shell, "-i"]
            os.execvpe(self.shell, argv, env)
        self.pid = pid
        self.master_fd = master
        self.alive = True
        return master

    def start_reader(self) -> None:
        if self._reader_task is None or self._reader_task.done():
            self._reader_task = asyncio.create_task(self._pump())

    async def _pump(self) -> None:
        assert self.master_fd is not None
        loop = asyncio.get_running_loop()
        fd = self.master_fd

        def _read() -> bytes:
            try:
                return os.read(fd, 4096)
            except OSError:
                return b""

        while True:
            data = await loop.run_in_executor(None, _read)
            if not data:
                break
            self.buffer.append(data)
            self._persist(data)
            for tap in list(self._taps):
                try:
                    tap(data)
                except Exception:
                    pass
            send = self._send
            if send is not None:
                try:
                    await send(data.decode(errors="replace"))
                except Exception:
                    self._send = None
        self.alive = False
        send = self._send
        if send is not None:
            try:
                await send("\r\n\x1b[33m[session ended]\x1b[0m\r\n")
            except Exception:
                pass

    def attach(self, send: Callable[[str], Awaitable[None]]) -> None:
        self._send = send
        self.last_used = time.time()

    def add_tap(self, tap: Callable[[bytes], None]) -> None:
        self._taps.append(tap)

    def remove_tap(self, tap: Callable[[bytes], None]) -> None:
        try:
            self._taps.remove(tap)
        except ValueError:
            pass

    def detach(self) -> None:
        self._send = None
        self.last_used = time.time()

    def replay(self) -> str:
        return b"".join(self.buffer).decode(errors="replace")

    def write(self, data: str) -> None:
        if self.master_fd is None:
            return
        self.last_used = time.time()
        try:
            os.write(self.master_fd, data.encode())
        except OSError:
            pass

    async def inject_output(self, text: str) -> None:
        """Відобразити інформаційний текст у терміналі.

        На відміну від write(), це НЕ ввід для shell — текст іде лише у
        вивід (websocket + scrollback), нічого не виконується.
        """
        data = text.encode()
        self.buffer.append(data)
        self._persist(data)
        send = self._send
        if send is not None:
            try:
                await send(text)
            except Exception:
                self._send = None

    def resize(self, rows: int, cols: int) -> None:
        if self.master_fd is None:
            return
        import fcntl
        import struct

        winsize = struct.pack("HHHH", max(1, rows), max(1, cols), 0, 0)
        try:
            fcntl.ioctl(self.master_fd, termios.TIOCSWINSZ, winsize)
        except OSError:
            pass

    def close(self) -> None:
        self.alive = False
        if self._reader_task:
            self._reader_task.cancel()
            self._reader_task = None
        if self.master_fd is not None:
            try:
                os.close(self.master_fd)
            except OSError:
                pass
            self.master_fd = None
        if self.pid:
            try:
                os.kill(self.pid, 9)
            except OSError:
                pass
            self.pid = None


class PtyRegistry:
    def __init__(self, max_sessions: int = MAX_SESSIONS) -> None:
        self.max_sessions = max_sessions
        self.sessions: dict[str, PtySession] = {}

    def _reap_dead(self) -> None:
        for sid in [s for s, sess in self.sessions.items() if not sess.alive]:
            self.sessions.pop(sid).close()

    def get_or_create(self, session_id: str, cwd: str) -> tuple[PtySession | None, bool]:
        existing = self.sessions.get(session_id)
        if existing and existing.alive:
            return existing, False
        if existing:
            existing.close()
            self.sessions.pop(session_id, None)
        self._reap_dead()
        if len(self.sessions) >= self.max_sessions:
            return None, False
        session = PtySession(session_id, cwd=cwd)
        session.spawn()
        session.start_reader()
        self.sessions[session_id] = session
        return session, True

    def close_session(self, session_id: str) -> bool:
        session = self.sessions.pop(session_id, None)
        if session:
            session.close()
            session.delete_history()
            return True
        return False

    def list_sessions(self) -> list[dict]:
        self._reap_dead()
        return [
            {
                "session_id": s.session_id,
                "alive": s.alive,
                "last_used": s.last_used,
            }
            for s in self.sessions.values()
        ]


pty_registry = PtyRegistry()
