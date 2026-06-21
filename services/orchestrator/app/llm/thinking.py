"""LM Studio / Qwen thinking-mode control per API request."""
from __future__ import annotations

import copy
import re
from typing import Any, Literal

from app.config import settings

ThinkingMode = Literal["off", "on", "tools_off", "research_on"]

# Працює з LM Studio OpenAI endpoint, коли chat_template_kwargs ігнорується (issue #1559).
_QWEN_NO_THINK_PREFILL = " \n"

_THINK_ARTIFACT_RE = re.compile(
    r"^\s*(?:\s*\s*)+",
    re.DOTALL | re.IGNORECASE,
)


def should_disable_thinking(
    *,
    tools: list | None,
    research_mode: bool = False,
    interactive: bool = False,
) -> bool:
    """Whether to inject no-think controls into the completion request."""
    mode: str = (settings.llm_thinking_mode or "tools_off").strip().lower()
    if mode == "on":
        return False
    if mode == "off":
        return True
    if mode == "research_on":
        return not research_mode
    # tools_off (default): tool-calling + interactive chat (не research)
    if tools is not None:
        return True
    if interactive and not research_mode:
        return True
    return False


def merge_thinking_extra_body(
    existing: dict[str, Any] | None,
    *,
    disable_thinking: bool,
    tool_round: bool = False,
) -> dict[str, Any] | None:
    if not disable_thinking:
        return existing if existing else None
    body: dict[str, Any] = dict(existing or {})
    tpl = dict(body.get("chat_template_kwargs") or {})
    tpl["enable_thinking"] = False
    body["chat_template_kwargs"] = tpl
    body["enable_thinking"] = False
    # continue_assistant_turn + prefill ламають multi-step tool loop (модель «закриває» turn без tools).
    if not tool_round:
        body["continue_assistant_turn"] = True
    return body


def messages_for_thinking_control(
    messages: list[dict[str, Any]],
    *,
    disable_thinking: bool,
    tool_round: bool = False,
) -> list[dict[str, Any]]:
    if not disable_thinking or not messages or tool_round:
        return messages
    if messages[-1].get("role") in ("assistant", "tool"):
        return messages
    out = copy.deepcopy(messages)
    out.append({"role": "assistant", "content": _QWEN_NO_THINK_PREFILL})
    return out


def strip_thinking_artifacts(text: str) -> str:
    """Прибрати залишки think-тегів у content після no-think prefill."""
    cleaned = _THINK_ARTIFACT_RE.sub("", text or "")
    return cleaned.strip()
