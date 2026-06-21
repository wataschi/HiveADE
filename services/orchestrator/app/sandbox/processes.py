"""Менеджер фонових процесів (dev-сервери, запущені агентом).

Довгоживучі процеси (http.server, node, npm run dev…) не можна запускати
через run_command — він синхронний і вбиває процес по таймауту. Тут процес
стартує у фоні всередині контейнера orchestrator.

Локально (docker-compose): порти 7500–7509 проброшені на хост → url
http://localhost:<port>.

Railway / один публічний порт: dev-сервер слухає лише всередині контейнера;
користувач отримує url через reverse proxy orchestrator:
/api/sandbox/preview/<server_id>/ (див. resolve_public_base_url).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock

from app.config import resolve_public_base_url, server_preview_url, settings
from app.sandbox.runner import is_command_allowed, parse_command

_STARTUP_GRACE_SECONDS = 1.5
_STOP_GRACE_SECONDS = 5
_LOG_TAIL_BYTES = 16_384
_DIR_LISTING_RE = re.compile(r"<title>\s*Directory listing for\b", re.I)


def _is_http_server(parts: list[str]) -> bool:
    return "http.server" in parts


def _http_server_serve_root(cwd: Path, parts: list[str]) -> Path:
    """Тека, яку обслуговує `python -m http.server` (з урахуванням --directory)."""
    for i, token in enumerate(parts):
        if token in ("--directory", "-d") and i + 1 < len(parts):
            directory = Path(parts[i + 1])
            return (directory if directory.is_absolute() else cwd / directory).resolve()
    return cwd.resolve()


def _name_match_html(name: str, html_files: list[Path]) -> Path | None:
    if not name.strip() or len(html_files) <= 1:
        return None
    tokens = re.findall(r"[a-z0-9]+", name.lower())
    if not tokens:
        return None
    best: Path | None = None
    best_score = 0
    for path in html_files:
        stem = path.stem.lower()
        score = sum(1 for token in tokens if token in stem or stem in token)
        if score > best_score:
            best_score = score
            best = path
    return best if best_score > 0 else None


def resolve_static_entry_path(cwd: str | Path, cmd: str, *, name: str = "") -> str:
    """Шлях до головної HTML-сторінки для `python -m http.server` (для preview URL)."""
    try:
        parts = parse_command(cmd.replace("$PORT", "0"))
    except ValueError:
        return ""
    if not _is_http_server(parts):
        return ""

    cwd_path = Path(cwd).resolve()
    serve_root = _http_server_serve_root(cwd_path, parts)
    if not serve_root.is_dir():
        return ""

    try:
        rel_prefix = serve_root.relative_to(cwd_path).as_posix()
    except ValueError:
        rel_prefix = ""

    def with_prefix(filename: str) -> str:
        if not rel_prefix or rel_prefix == ".":
            return filename
        return f"{rel_prefix}/{filename}"

    if (serve_root / "index.html").is_file():
        return with_prefix("index.html")

    sub_indexes: list[Path] = []
    for child in serve_root.iterdir():
        if child.is_dir() and not child.name.startswith("."):
            if (child / "index.html").is_file():
                sub_indexes.append(child)
    if len(sub_indexes) == 1:
        return f"{sub_indexes[0].relative_to(cwd_path).as_posix()}/index.html"

    html_files = sorted(
        (
            path
            for path in serve_root.iterdir()
            if path.is_file() and path.suffix.lower() == ".html" and not path.name.startswith(".")
        ),
        key=lambda path: path.name.lower(),
    )
    if not html_files:
        return ""

    named = _name_match_html(name, html_files)
    if named is not None:
        return with_prefix(named.name)
    if len(html_files) == 1:
        return with_prefix(html_files[0].name)

    newest = max(html_files, key=lambda path: path.stat().st_mtime)
    return with_prefix(newest.name)


def is_directory_listing(content: bytes, content_type: str | None) -> bool:
    if content_type and "html" not in content_type.lower():
        return False
    text = content[:8192].decode("utf-8", errors="ignore")
    return bool(_DIR_LISTING_RE.search(text)) or "Directory listing for" in text


def _port_from_http_server_command(parts: list[str]) -> int | None:
    """Порт з `python -m http.server [PORT]` (якщо вказано числом у cmd)."""
    for i, p in enumerate(parts):
        if p != "http.server" or i + 1 >= len(parts):
            continue
        nxt = parts[i + 1]
        if nxt.startswith("-") or nxt == "$PORT":
            return None
        try:
            return int(nxt)
        except ValueError:
            return None
    return None


def _resolve_server_command(cmd: str, chosen_port: int) -> list[str]:
    """Підставити $PORT, --bind 0.0.0.0 і гарантувати порт для `http.server`."""
    expanded = cmd.replace("$PORT", str(chosen_port))
    parts = parse_command(expanded)
    for i, p in enumerate(parts):
        if p != "http.server":
            continue
        if "--bind" not in parts:
            parts[i + 1 : i + 1] = ["--bind", "0.0.0.0"]
        has_port = False
        for j in range(i + 1, len(parts)):
            token = parts[j]
            if token in ("--bind", "--directory", "-d", "-h"):
                continue
            if token.startswith("-"):
                continue
            try:
                int(token)
            except ValueError:
                continue
            parts[j] = str(chosen_port)
            has_port = True
            break
        if not has_port:
            parts.append(str(chosen_port))
        break
    return parts


@dataclass
class ManagedProcess:
    proc_id: str
    name: str
    command: list[str]
    cwd: str
    port: int
    popen: subprocess.Popen
    log_path: Path
    started_at: float = field(default_factory=time.time)

    @property
    def running(self) -> bool:
        return self.popen.poll() is None

    def info(self) -> dict:
        cmd = " ".join(self.command)
        entry = resolve_static_entry_path(self.cwd, cmd, name=self.name)
        preview = server_preview_url(self.proc_id, entry)
        local_base = f"http://localhost:{self.port}"
        local_url = f"{local_base}/{entry}" if entry else local_base
        info: dict = {
            "kind": "server",
            "server_id": self.proc_id,
            "name": self.name,
            "command": cmd,
            "cwd": self.cwd,
            "port": self.port,
            "pid": self.popen.pid,
            "running": self.running,
            "uptime_s": int(time.time() - self.started_at),
            "url": preview or local_url,
            "local_url": f"http://127.0.0.1:{self.port}" + (f"/{entry}" if entry else ""),
        }
        if entry:
            info["entry_path"] = entry
        if preview:
            info["via_proxy"] = True
        # exit_code лише для завершених процесів — null ламав UI (null !== 0 → ✗)
        exit_code = self.popen.poll()
        if exit_code is not None:
            info["exit_code"] = exit_code
        return info


class ProcessManager:
    def __init__(self) -> None:
        self._lock = Lock()
        self._procs: dict[str, ManagedProcess] = {}

    # ── helpers ──────────────────────────────────────────────────
    def _port_range(self) -> range:
        return range(settings.server_port_min, settings.server_port_max + 1)

    def _used_ports(self) -> set[int]:
        return {p.port for p in self._procs.values() if p.running}

    def _pick_port(self, requested: int | None) -> tuple[int | None, str]:
        ports = self._port_range()
        used = self._used_ports()
        if requested is not None:
            if requested not in ports:
                return None, (
                    f"port {requested} is outside the published range "
                    f"{ports.start}-{ports.stop - 1}; use a port from this range"
                )
            if requested in used:
                return None, f"port {requested} is already taken by another managed server"
            return requested, "ok"
        for p in ports:
            if p not in used:
                return p, "ok"
        return None, "no free ports in the published range; stop one of the servers"

    def _cleanup_finished(self) -> None:
        """Прибрати завершені процеси, щоб не тримати мертві записи й порти."""
        for pid in [k for k, v in self._procs.items() if not v.running]:
            proc = self._procs.pop(pid)
            proc.log_path.unlink(missing_ok=True)

    def _read_log_tail(self, proc: ManagedProcess, max_bytes: int = _LOG_TAIL_BYTES) -> str:
        try:
            size = proc.log_path.stat().st_size
            with open(proc.log_path, "r", encoding="utf-8", errors="replace") as f:
                if size > max_bytes:
                    f.seek(size - max_bytes)
                return f.read()
        except OSError:
            return ""

    def _running_for_cwd(self, cwd: str) -> ManagedProcess | None:
        target = Path(cwd).resolve()
        for proc in self._procs.values():
            if proc.running and Path(proc.cwd).resolve() == target:
                return proc
        return None

    def _requested_port(self, cmd: str, port: int | None) -> int | None:
        if port is not None:
            return port
        try:
            parts = parse_command(cmd.replace("$PORT", "0"))
        except ValueError:
            return None
        return _port_from_http_server_command(parts)

    # ── API ──────────────────────────────────────────────────────
    def start(
        self,
        cmd: str,
        *,
        cwd: str,
        port: int | None = None,
        name: str = "",
    ) -> dict:
        with self._lock:
            self._cleanup_finished()
            if len(self._procs) >= settings.max_managed_servers:
                return {"error": f"limit reached: max {settings.max_managed_servers} servers; stop one first"}

            existing = self._running_for_cwd(cwd)
            if existing:
                return {
                    **existing.info(),
                    "already_running": True,
                    "hint": "сервер уже працює для цієї теки — використай url; для перезапуску спочатку stop_server",
                }

            cwd_path = Path(cwd)
            if not cwd_path.is_dir():
                return {"error": f"cwd does not exist: {cwd_path}"}

            try:
                preview = parse_command(cmd.replace("$PORT", "0"))
            except ValueError as exc:
                return {"error": str(exc)}
            ok, reason = is_command_allowed(preview)
            if not ok:
                return {"error": reason}
            chosen_port, port_reason = self._pick_port(self._requested_port(cmd, port))
            if chosen_port is None:
                return {"error": port_reason}
            try:
                parts = _resolve_server_command(cmd, chosen_port)
            except ValueError as exc:
                return {"error": str(exc)}
            ok, reason = is_command_allowed(parts)
            if not ok:
                return {"error": reason}

            proc_id = uuid.uuid4().hex[:8]
            log_path = Path(tempfile.gettempdir()) / f"hiveade-server-{proc_id}.log"
            log_file = open(log_path, "w", encoding="utf-8")
            env = {**os.environ, "PORT": str(chosen_port), "GIT_TERMINAL_PROMPT": "0"}
            # Окрема сесія процесу (POSIX) — щоб сервер не ловив сигнали uvicorn
            extra = {"start_new_session": True} if os.name == "posix" else {}
            try:
                popen = subprocess.Popen(
                    parts,
                    cwd=cwd,
                    stdout=log_file,
                    stderr=subprocess.STDOUT,
                    env=env,
                    **extra,
                )
            except OSError as exc:
                log_file.close()
                log_path.unlink(missing_ok=True)
                return {"error": f"failed to start: {exc}"}
            finally:
                # Popen успадкував дескриптор; наш можна закрити одразу.
                if not log_file.closed:
                    log_file.close()

            proc = ManagedProcess(
                proc_id=proc_id,
                name=name or parts[0],
                command=parts,
                cwd=cwd,
                port=chosen_port,
                popen=popen,
                log_path=log_path,
            )
            self._procs[proc_id] = proc

        # Коротка пауза поза локом: ловимо процеси, що падають одразу
        # (помилка синтаксису, зайнятий порт усередині контейнера тощо).
        time.sleep(_STARTUP_GRACE_SECONDS)
        if not proc.running:
            logs = self._read_log_tail(proc)
            with self._lock:
                self._procs.pop(proc_id, None)
            proc.log_path.unlink(missing_ok=True)
            return {
                "error": f"process exited immediately (exit {proc.popen.poll()})",
                "logs": logs[-4000:],
            }
        hint = "відкрий у браузері url"
        if resolve_public_base_url():
            hint += " (на Railway це проксі /api/sandbox/preview/<server_id>/, не localhost)"
        else:
            hint += "; локально — http://localhost:<port>"
        return {**proc.info(), "hint": hint}

    def stop(self, proc_id: str) -> dict:
        with self._lock:
            proc = self._procs.pop(proc_id, None)
        if proc is None:
            return {"error": f"unknown server_id: {proc_id}"}
        if proc.running:
            proc.popen.terminate()
            try:
                proc.popen.wait(timeout=_STOP_GRACE_SECONDS)
            except subprocess.TimeoutExpired:
                proc.popen.kill()
                proc.popen.wait(timeout=_STOP_GRACE_SECONDS)
        info = proc.info()
        proc.log_path.unlink(missing_ok=True)
        return {**info, "stopped": True}

    def get(self, proc_id: str) -> ManagedProcess | None:
        with self._lock:
            self._cleanup_finished()
            return self._procs.get(proc_id)

    def list(self) -> list[dict]:
        with self._lock:
            self._cleanup_finished()
            return [p.info() for p in self._procs.values()]

    def logs(self, proc_id: str, tail_chars: int = 4000) -> dict:
        with self._lock:
            proc = self._procs.get(proc_id)
        if proc is None:
            return {"error": f"unknown server_id: {proc_id}"}
        text = self._read_log_tail(proc)
        return {"server_id": proc_id, "running": proc.running, "logs": text[-tail_chars:]}

    def stop_all(self) -> None:
        with self._lock:
            procs = list(self._procs.values())
            self._procs.clear()
        for proc in procs:
            if proc.running:
                proc.popen.kill()
            proc.log_path.unlink(missing_ok=True)


process_manager = ProcessManager()


def execute_server_tool(tool_name: str, args: dict) -> str:
    """Виконати server-інструмент агента; результат — JSON-рядок для LLM."""
    cwd = settings.hiveade_workspace
    if tool_name == "start_server":
        rel = (args.get("cwd") or "").strip()
        if rel and rel != ".":
            base = Path(cwd).resolve()
            target = (base / rel).resolve()
            if not str(target).startswith(str(base)):
                return json.dumps({"error": f"cwd escapes workspace: {rel}"}, ensure_ascii=False)
            cwd = str(target)
        result = process_manager.start(
            args.get("cmd", ""),
            cwd=cwd,
            port=args.get("port"),
            name=args.get("name", ""),
        )
    elif tool_name == "stop_server":
        result = process_manager.stop(str(args.get("server_id", "")))
    elif tool_name == "list_servers":
        from app.sandbox.artifacts import artifact_store

        servers = process_manager.list()
        artifacts = artifact_store.list_active()
        result = {"servers": servers, "artifacts": artifacts}
    elif tool_name == "get_server_logs":
        result = process_manager.logs(
            str(args.get("server_id", "")),
            tail_chars=min(int(args.get("tail_chars", 4000)), 16_000),
        )
    else:
        result = {"error": f"unknown server tool: {tool_name}"}
    if isinstance(result, dict) and result.get("error"):
        payload: dict = {"error": str(result["error"])}
        logs = result.get("logs")
        if logs:
            payload["logs"] = logs
        return json.dumps(payload, ensure_ascii=False)
    return json.dumps(result, ensure_ascii=False)


SERVER_TOOLS = frozenset({"start_server", "stop_server", "list_servers", "get_server_logs"})
