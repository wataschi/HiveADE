"""Run agent exec-tool commands inside a visible PTY terminal session.

The shell integration rcfile (pty_bridge) emits OSC 133 markers:
  C  — right before the command executes (PS0)
  D;<exit_code> — at the next prompt (PROMPT_COMMAND)
We write the command into the PTY, capture the byte stream between the
C and D markers, and report it back to the agent the same way the
sandbox runner does (SandboxResult JSON).
"""
from __future__ import annotations

import asyncio
import re

from app.sandbox.runner import SandboxResult, is_command_allowed, parse_command
from app.terminal.pty_bridge import PtySession, pty_registry

_C_MARK = b"\x1b]133;C\x07"
_D_PREFIX = b"\x1b]133;D;"

# Per-session locks so concurrent agent commands don't interleave in one PTY.
_locks: dict[str, asyncio.Lock] = {}

_ANSI_RE = re.compile(
    rb"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC sequences
    rb"|\x1b\[[0-9;?]*[ -/]*[@-~]"          # CSI sequences
    rb"|\x1b[@-Z\\-_]"                       # other escapes
)


def _clean_output(raw: bytes) -> str:
    text = _ANSI_RE.sub(b"", raw).decode(errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


# ── Ехо sandbox-виконань у видимий термінал ──────────────────────────
# Команди/скрипти, що виконуються у фоновому sandbox (run_script, worktree,
# fallback), дублюються в термінал як інформаційний вивід — без виконання.

_ECHO_MAX_CHARS = 4000


def _crlf(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\n", "\r\n")


def _truncate(text: str) -> str:
    text = text.rstrip()
    if len(text) > _ECHO_MAX_CHARS:
        return text[:_ECHO_MAX_CHARS] + f"\n… [обрізано, всього {len(text)} символів]"
    return text


async def echo_to_terminal(
    terminal_id: str | None,
    cmd: str,
    result: SandboxResult | None = None,
    *,
    label: str = "sandbox",
    body: str = "",
) -> bool:
    """Показати в терміналі команду агента, виконану поза PTY, та її результат."""
    session = get_session(terminal_id)
    if session is None:
        return False
    parts = [f"\r\n\x1b[2m┌ agent · {label}\x1b[0m  \x1b[36m$ {_crlf(cmd)}\x1b[0m\r\n"]
    if body:
        parts.append("\x1b[2m" + _crlf(_truncate(body)) + "\x1b[0m\r\n")
    if result is not None:
        if result.stdout.strip():
            parts.append(_crlf(_truncate(result.stdout)) + "\r\n")
        if result.stderr.strip():
            parts.append("\x1b[31m" + _crlf(_truncate(result.stderr)) + "\x1b[0m\r\n")
        color = "32" if result.exit_code == 0 else "31"
        parts.append(f"\x1b[2m└ exit\x1b[0m \x1b[{color}m{result.exit_code}\x1b[0m\r\n")
    else:
        parts.append("\x1b[2m└\x1b[0m\r\n")
    await session.inject_output("".join(parts))
    return True


def get_session(terminal_id: str | None) -> PtySession | None:
    if not terminal_id:
        return None
    session = pty_registry.sessions.get(terminal_id)
    if session is None or not session.alive:
        return None
    return session


async def run_in_terminal(
    cmd: str,
    terminal_id: str | None,
    timeout: int = 60,
) -> SandboxResult | None:
    """Execute `cmd` in the user's terminal; None when no live session (caller falls back)."""
    session = get_session(terminal_id)
    if session is None:
        return None

    try:
        parts = parse_command(cmd)
    except ValueError as exc:
        result = SandboxResult(1, "", str(exc), [cmd])
        await echo_to_terminal(terminal_id, cmd, result, label="blocked")
        return result
    ok, reason = is_command_allowed(parts)
    if not ok:
        result = SandboxResult(1, "", reason, parts)
        await echo_to_terminal(terminal_id, cmd, result, label="blocked")
        return result

    lock = _locks.setdefault(session.session_id, asyncio.Lock())
    async with lock:
        loop = asyncio.get_running_loop()
        done: asyncio.Future[int] = loop.create_future()
        chunks = bytearray()
        capture = {"start": -1, "end": -1}

        def tap(data: bytes) -> None:
            chunks.extend(data)
            if done.done():
                return
            if capture["start"] < 0:
                pos = chunks.find(_C_MARK)
                if pos < 0:
                    return
                capture["start"] = pos + len(_C_MARK)
            dpos = chunks.find(_D_PREFIX, capture["start"])
            if dpos < 0:
                return
            term = chunks.find(b"\x07", dpos)
            if term < 0:
                return
            capture["end"] = dpos
            code_raw = bytes(chunks[dpos + len(_D_PREFIX):term])
            try:
                exit_code = int(code_raw.strip() or b"0")
            except ValueError:
                exit_code = 0
            done.set_result(exit_code)

        session.add_tap(tap)
        try:
            session.write(cmd.rstrip("\n") + "\n")
            exit_code = await asyncio.wait_for(done, timeout)
            output = _clean_output(bytes(chunks[capture["start"]:capture["end"]]))
            return SandboxResult(exit_code, output, "", parts)
        except asyncio.TimeoutError:
            start = max(capture["start"], 0)
            output = _clean_output(bytes(chunks[start:]))
            return SandboxResult(
                124,
                output,
                f"timeout after {timeout}s (команда продовжує виконуватись у терміналі)",
                parts,
            )
        finally:
            session.remove_tap(tap)
