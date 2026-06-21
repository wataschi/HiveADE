"""Input shield — sanitize user payloads (LLM01)."""
from __future__ import annotations

import re

INJECTION_PATTERNS = (
    re.compile(r"(?i)ignore\s+(all\s+)?(previous|prior)\s+instructions"),
    re.compile(r"(?i)system\s*:\s*"),
    re.compile(r"(?i)<\s*/?\s*system\s*>"),
    re.compile(r"(?i)jailbreak"),
)

MAX_INPUT_LEN = 32_000


def sanitize_user_text(text: str) -> str:
    if not text:
        return ""
    cleaned = text[:MAX_INPUT_LEN]
    for pat in INJECTION_PATTERNS:
        cleaned = pat.sub("[filtered]", cleaned)
    return cleaned


def wrap_user_data(text: str) -> str:
    safe = sanitize_user_text(text)
    return f"<<<USER_DATA>>>\n{safe}\n<<<END_USER_DATA>>>"
