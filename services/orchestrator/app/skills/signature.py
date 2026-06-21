"""Виявлення помилок у результатах інструментів і нормалізація сигнатур.

Сигнатура — це стабільний "відбиток" помилки: клас (kind), нормалізований
ключовий рядок (core) і набір токенів. Вона дозволяє знаходити схожі помилки
без embeddings — достатньо для локальних LLM-сетапів.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

# Політикові/системні відмови — не "помилки коду", скіл з них не вчиться
# і хінт для них не потрібен (модель не може їх виправити кодом).
_IGNORED_PATTERNS = (
    "not allowed for role",
    "not in allowlist",
    "subcommand not allowed",
    "flag not allowed",
    "requires approval",
    "[blocked",
    "rate limit",
    "[зупинено користувачем]",
)

# Python/JS класи помилок: ModuleNotFoundError: ..., TypeError: ...
_EXC_LINE_RE = re.compile(r"^\s*([A-Za-z_][\w.]*(?:Error|Exception|Interrupt))\s*:\s*(.+)$")
# Загальні маркери помилок у stderr інших інструментів
_GENERIC_MARKERS = (
    "error:",
    "fatal:",
    "command not found",
    "no such file or directory",
    "permission denied",
    "cannot find module",
    "unhandled exception",
    "panic:",
)

_HEX_RE = re.compile(r"0x[0-9a-fA-F]+")
# Шлях (unix або windows) → лишаємо тільки останній сегмент
_PATH_RE = re.compile(r"(?:[A-Za-z]:)?(?:[\\/][\w.\-~]+){2,}")
_NUM_RE = re.compile(r"\b\d+\b")
_WS_RE = re.compile(r"\s+")
_TOKEN_RE = re.compile(r"[a-zA-Z_][\w']{2,}")

_STOPWORDS = frozenset(
    {
        "the", "and", "for", "not", "with", "from", "this", "that", "was",
        "are", "has", "have", "error", "exception", "failed", "failure",
        "line", "file", "during", "while", "when", "occurred", "most",
        "recent", "call", "last", "traceback",
    }
)

MAX_CORE_CHARS = 300
MAX_RAW_CHARS = 2000


@dataclass(frozen=True)
class ErrorSignature:
    is_error: bool
    kind: str = ""
    core: str = ""
    tokens: frozenset[str] = field(default_factory=frozenset)
    raw: str = ""
    # Оригінальний (ненормалізований) рядок помилки — запит для веб-пошуку
    query: str = ""


_SUCCESS = ErrorSignature(is_error=False)

_SERVER_ERROR_PREFIXES = (
    "process exited immediately",
    "cwd does not exist:",
    "failed to start:",
    "port ",
    "no free ports in the published range",
    "limit reached: max ",
    "unknown server_id:",
)


def _is_server_tool_error(text: str) -> bool:
    first = text.splitlines()[0].strip().lower() if text else ""
    if not first:
        return False
    if first.startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return False
        return isinstance(data, dict) and bool(str(data.get("error", "")).strip())
    return any(first.startswith(p) for p in _SERVER_ERROR_PREFIXES)


def _normalize(line: str) -> str:
    line = _HEX_RE.sub("", line)
    line = _PATH_RE.sub(lambda m: m.group(0).replace("\\", "/").rsplit("/", 1)[-1], line)
    line = _NUM_RE.sub("#", line)
    return _WS_RE.sub(" ", line).strip()[:MAX_CORE_CHARS]


def tokens_from_text(text: str) -> frozenset[str]:
    """Токени для проактивного матчингу скілів (запит, код, команда)."""
    normalized = _normalize(text or "")
    return frozenset(t.lower() for t in _TOKEN_RE.findall(normalized)) - _STOPWORDS


def _tokens(core: str) -> frozenset[str]:
    return tokens_from_text(core)


def _extract_core(error_text: str) -> tuple[str, str]:
    """Знайти найінформативніший рядок помилки → (kind, core)."""
    lines = [ln.strip() for ln in error_text.splitlines() if ln.strip()]
    # 1. Класична python/js exception — шукаємо з кінця (фінал traceback)
    for ln in reversed(lines):
        m = _EXC_LINE_RE.match(ln)
        if m:
            return m.group(1), ln
    # 2. Загальні маркери
    for ln in reversed(lines):
        low = ln.lower()
        for marker in _GENERIC_MARKERS:
            if marker in low:
                kind = marker.rstrip(":").replace(" ", "-")
                return kind, ln
    # 3. Останній непорожній рядок
    if lines:
        return "", lines[-1]
    return "", ""


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def analyze_tool_result(tool_name: str, result_text: str) -> ErrorSignature:
    """Розібрати текстовий результат інструмента та визначити, чи це помилка."""
    text = (result_text or "").strip()
    if not text:
        return _SUCCESS

    error_text = ""
    exit_kind = ""

    # Sandbox-результати (run_script/run_command/run_tests) — JSON
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict) and "exit_code" in data:
            code = data.get("exit_code", 0)
            if not code:
                return _SUCCESS
            error_text = (data.get("stderr") or "") or (data.get("stdout") or "")
            exit_kind = f"exit:{code}"
        elif isinstance(data, dict) and data.get("error"):
            error_text = str(data.get("error", ""))
            logs = data.get("logs")
            if logs:
                error_text = f"{error_text}\n{logs}"
            exit_kind = "tool-error"
        elif isinstance(data, dict):
            return _SUCCESS
    # MCP-інструменти повертають помилки текстом "ERROR: ..."
    elif text.startswith("ERROR"):
        error_text = text
    elif "Traceback (most recent call last)" in text:
        error_text = text
    elif tool_name == "start_server" and _is_server_tool_error(text):
        error_text = text
        exit_kind = "start-server"
    else:
        return _SUCCESS

    if not error_text.strip():
        error_text = text

    low = error_text.lower()
    if any(p in low for p in _IGNORED_PATTERNS):
        return _SUCCESS

    if "[syntax-error]" in low:
        kind, core_line = _extract_core(error_text)
        core = _normalize(core_line) or _normalize(error_text)
        return ErrorSignature(
            is_error=True,
            kind="syntax-error",
            core=core,
            tokens=_tokens(core),
            raw=error_text[:MAX_RAW_CHARS],
            query=core_line.strip()[:160] if core_line else "",
        )

    kind, core_line = _extract_core(error_text)
    core = _normalize(core_line)
    if not core:
        return _SUCCESS
    return ErrorSignature(
        is_error=True,
        kind=kind or exit_kind,
        core=core,
        tokens=_tokens(core),
        raw=error_text[:MAX_RAW_CHARS],
        query=core_line.strip()[:160],
    )
