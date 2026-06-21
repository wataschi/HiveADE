"""Heuristic chat intent classifier for interactive mode (no extra LLM call)."""
from __future__ import annotations

import re
from enum import Enum

_ANALYTICAL_RE = re.compile(
    r"(?i)\b("
    r"fix|debug|refactor|implement|rewrite|patch|traceback|"
    r"npm|python|typescript|javascript|svelte|react|"
    r"run_command|run_script|start_server|"
    r"error|exception|stack trace|unit test|pytest"
    r")\b"
)
_CODE_FENCE_RE = re.compile(r"```")
_TRACEBACK_RE = re.compile(r"(?i)(traceback \(most recent|file \".+\", line \d+)")


class ChatMode(str, Enum):
    FAST = "fast"
    ANALYTICAL = "analytical"


_SAMPLING: dict[ChatMode, dict[str, float]] = {
    ChatMode.FAST: {"temperature": 0.7, "top_p": 0.8, "presence_penalty": 1.5},
    ChatMode.ANALYTICAL: {"temperature": 0.6, "top_p": 0.95, "presence_penalty": 0.0},
}

_FAST_SUFFIX = (
    "\n\n[system: short final user-facing answer, no long reasoning; use tools as needed. "
    "Follow the language directive above strictly.]"
)


def classify_intent(message: str) -> ChatMode:
    """Classify user message as FAST (lookup/notes) or ANALYTICAL (code/debug/scripts)."""
    text = (message or "").strip()
    if not text:
        return ChatMode.FAST
    if _CODE_FENCE_RE.search(text):
        return ChatMode.ANALYTICAL
    if _TRACEBACK_RE.search(text):
        return ChatMode.ANALYTICAL
    if _ANALYTICAL_RE.search(text):
        return ChatMode.ANALYTICAL
    return ChatMode.FAST


def sampling_for_mode(mode: ChatMode) -> dict[str, float]:
    return dict(_SAMPLING[mode])


def allow_reasoning_for_mode(mode: ChatMode) -> bool:
    return mode is ChatMode.ANALYTICAL


def system_suffix_for_mode(mode: ChatMode, message: str = "") -> str:
    if mode is ChatMode.FAST:
        return _FAST_SUFFIX.strip()
    return ""


def _tag_pattern(open_tag: str, close_tag: str) -> re.Pattern[str]:
    return re.compile(rf"(?is){re.escape(open_tag)}(.+?){re.escape(close_tag)}")


def _think_delimiters() -> tuple[str, str]:
    tag = "think"
    return f"<{tag}>", f"</{tag}>"


def _reasoning_delimiters() -> tuple[str, str]:
    tag = "redacted_" + "reasoning"
    return f"<{tag}>", f"</{tag}>"


_THINKING_PATTERNS = (
    _tag_pattern(*_think_delimiters()),
    _tag_pattern(*_reasoning_delimiters()),
)


def split_thinking_content(text: str) -> tuple[str, str]:
    """Return (thinking, visible_reply) from model output with thinking tags."""
    src = text or ""
    thinking_parts: list[str] = []
    visible = src
    for pattern in _THINKING_PATTERNS:
        for match in pattern.finditer(visible):
            chunk = (match.group(1) or "").strip()
            if chunk:
                thinking_parts.append(chunk)
        visible = pattern.sub("", visible)
    return "\n\n".join(thinking_parts), visible.strip()
