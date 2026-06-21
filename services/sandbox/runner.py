"""Shared sandbox command runner for bridge-exec MCP."""
from __future__ import annotations

import ast
import json
import os
import shlex
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ALLOWED_COMMANDS: dict[str, frozenset[str]] = {
    "git": frozenset(
        {
            "status",
            "diff",
            "log",
            "show",
            "branch",
            "rev-parse",
            "add",
            "commit",
            "merge",
            "push",
            "reset",
        }
    ),
    "npm": frozenset({"test", "run", "ci", "install"}),
    "pytest": frozenset({"-q", "-v", "--version", "tests", "."}),
    "python": frozenset({"-m", "-c", "--version"}),
    "python3": frozenset({"-m", "-c", "--version"}),
    "bash": frozenset({"-c", "-lc", "-e"}),
    "sh": frozenset({"-c", "-e"}),
    "node": frozenset({"--version"}),
    "rg": frozenset({"-n", "-i", "--max-count"}),
    "ls": frozenset({"-la", "-l", "."}),
    "cat": frozenset(),
}

CRITICAL_SUBCOMMANDS = frozenset(
    {
        "push",
        "reset",
        "merge",
        "rm",
        "clean",
    }
)

MAX_OUTPUT = 65536
DEFAULT_TIMEOUT = 60


@dataclass
class SandboxResult:
    exit_code: int
    stdout: str
    stderr: str
    command: list[str]

    def to_text(self) -> str:
        return json.dumps(
            {
                "exit_code": self.exit_code,
                "stdout": self.stdout[:MAX_OUTPUT],
                "stderr": self.stderr[:MAX_OUTPUT],
                "command": self.command,
            },
            ensure_ascii=False,
        )


def parse_command(cmd: str) -> list[str]:
    parts = shlex.split(cmd.strip())
    if not parts:
        raise ValueError("empty command")
    return parts


def is_command_allowed(parts: list[str]) -> tuple[bool, str]:
    exe = parts[0]
    if exe.endswith("/"):
        exe = exe.rstrip("/").split("/")[-1]
    base = exe.split("/")[-1]
    if base not in ALLOWED_COMMANDS:
        return False, f"command not in allowlist: {base}"
    allowed_args = ALLOWED_COMMANDS[base]
    if base == "git" and len(parts) > 1:
        sub = parts[1]
        if sub not in allowed_args:
            return False, f"git subcommand not allowed: {sub}"
    if base == "npm" and len(parts) > 1 and parts[1] not in allowed_args:
        return False, f"npm subcommand not allowed: {parts[1]}"
    if base in {"bash", "sh"} and len(parts) > 1 and parts[1] not in allowed_args:
        return False, f"{base} flag not allowed: {parts[1]}"
    return True, "ok"


def is_critical_command(parts: list[str]) -> bool:
    if not parts:
        return False
    base = parts[0].split("/")[-1]
    if base == "git" and len(parts) > 1 and parts[1] in CRITICAL_SUBCOMMANDS:
        return True
    if base in {"rm", "docker"}:
        return True
    return False


def run_process(parts: list[str], cwd: str, timeout: int = DEFAULT_TIMEOUT) -> SandboxResult:
    ok, reason = is_command_allowed(parts)
    if not ok:
        return SandboxResult(1, "", reason, parts)
    try:
        proc = subprocess.run(
            parts,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=cwd,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except subprocess.TimeoutExpired:
        return SandboxResult(
            124,
            "",
            f"timeout after {timeout}s — the process was killed. "
            "Long-running servers/watchers must be started with start_server, not run_command.",
            parts,
        )
    stdout = (proc.stdout or "")[:MAX_OUTPUT]
    stderr = (proc.stderr or "")[:MAX_OUTPUT]
    return SandboxResult(proc.returncode, stdout, stderr, parts)


def run_docker(parts: list[str], cwd: str, timeout: int = DEFAULT_TIMEOUT) -> SandboxResult:
    ok, reason = is_command_allowed(parts)
    if not ok:
        return SandboxResult(1, "", reason, parts)
    image = os.environ.get("SANDBOX_IMAGE", "hiveade-sandbox:latest")
    cmd_str = " ".join(shlex.quote(p) for p in parts)
    docker_cmd = [
        "docker",
        "run",
        "--rm",
        "--network=none",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid",
        "-v",
        f"{cwd}:/work:rw",
        "-w",
        "/work",
        image,
        "sh",
        "-c",
        cmd_str,
    ]
    try:
        proc = subprocess.run(
            docker_cmd,
            capture_output=True,
            text=True,
            timeout=timeout + 10,
        )
    except subprocess.TimeoutExpired:
        return SandboxResult(124, "", f"docker timeout after {timeout}s", parts)
    except FileNotFoundError:
        return run_process(parts, cwd, timeout)
    stdout = (proc.stdout or "")[:MAX_OUTPUT]
    stderr = (proc.stderr or "")[:MAX_OUTPUT]
    return SandboxResult(proc.returncode, stdout, stderr, parts)


def run_command(cmd: str, cwd: str, timeout: int = DEFAULT_TIMEOUT) -> SandboxResult:
    parts = parse_command(cmd)
    mode = os.environ.get("SANDBOX_MODE", "process").lower()
    if mode == "docker":
        return run_docker(parts, cwd, timeout)
    return run_process(parts, cwd, timeout)


# ── Виконання скриптів (чат-канвас) ─────────────────────────────────
# Мова → (розширення файлу, команда запуску). Скрипт пишеться у тимчасовий
# файл всередині cwd (workspace), тож працює і в process-, і в docker-режимі
# (cwd монтується у контейнер як /work).
SCRIPT_LANGUAGES: dict[str, tuple[str, list[str]]] = {
    "python": ("py", ["python"]),
    "javascript": ("js", ["node"]),
    "bash": ("sh", ["bash", "-e"]),
}

_LANGUAGE_ALIASES = {
    "py": "python",
    "python3": "python",
    "js": "javascript",
    "node": "javascript",
    "nodejs": "javascript",
    "sh": "bash",
    "shell": "bash",
}

MAX_SCRIPT_BYTES = 200_000
SCRATCH_DIR = ".hiveade-scratch"


def normalize_script_language(language: str) -> str | None:
    lang = (language or "").strip().lower()
    lang = _LANGUAGE_ALIASES.get(lang, lang)
    return lang if lang in SCRIPT_LANGUAGES else None


def validate_script_syntax(language: str, code: str) -> str | None:
    """Перевірити синтаксис до запису файлу. None — код валідний."""
    lang = normalize_script_language(language)
    if lang != "python":
        return None
    try:
        ast.parse(code)
    except SyntaxError as exc:
        line = exc.lineno or 0
        msg = exc.msg or "invalid syntax"
        return (
            f"[syntax-error] Python: {msg} (line {line}). "
            "Виправ синтаксис перед запуском: кожен import на окремому рядку; "
            "коментарі через #; блоки try/with/for з відступом 4 пробіли."
        )
    return None


def run_script(
    language: str,
    code: str,
    cwd: str,
    timeout: int = DEFAULT_TIMEOUT,
) -> SandboxResult:
    """Записати код у тимчасовий файл і виконати його в sandbox."""
    lang = normalize_script_language(language)
    if lang is None:
        supported = ", ".join(sorted(SCRIPT_LANGUAGES))
        return SandboxResult(1, "", f"unsupported language: {language} (supported: {supported})", [])
    if not code or not code.strip():
        return SandboxResult(1, "", "empty script", [])
    if len(code.encode("utf-8")) > MAX_SCRIPT_BYTES:
        return SandboxResult(1, "", f"script too large (>{MAX_SCRIPT_BYTES} bytes)", [])

    syntax_err = validate_script_syntax(lang, code)
    if syntax_err:
        return SandboxResult(1, "", syntax_err, [])

    ext, runner = SCRIPT_LANGUAGES[lang]
    scratch = Path(cwd) / SCRATCH_DIR
    scratch.mkdir(parents=True, exist_ok=True)
    script_path = scratch / f"run-{uuid.uuid4().hex[:8]}.{ext}"
    script_path.write_text(code, encoding="utf-8")
    # Відносний шлях — однаково валідний на хості та всередині docker (/work).
    rel_path = script_path.relative_to(Path(cwd)).as_posix()
    parts = [*runner, rel_path]
    mode = os.environ.get("SANDBOX_MODE", "process").lower()
    try:
        if mode == "docker":
            return run_docker(parts, cwd, timeout)
        return run_process(parts, cwd, timeout)
    finally:
        script_path.unlink(missing_ok=True)


def run_tests(suite: str = "auto", cwd: str | None = None) -> SandboxResult:
    work = cwd or os.environ.get("HIVEADE_WORKSPACE", "/workspace")
    if suite == "pytest" or (suite == "auto" and os.path.exists(os.path.join(work, "pytest.ini"))):
        return run_command("pytest -q", work)
    if suite == "npm" or (suite == "auto" and os.path.exists(os.path.join(work, "package.json"))):
        return run_command("npm test", work)
    return run_command("pytest -q", work)
