"""PII filtering before persisting agent-generated content (LLM06)."""
from __future__ import annotations

import re

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE_RE = re.compile(r"\b(?:\+?\d{1,3}[-.\s]?)?(?:\(?\d{2,4}\)?[-.\s]?)?\d{3,4}[-.\s]?\d{3,4}\b")
IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b")


def redact_pii(text: str) -> str:
    if not text:
        return text
    out = EMAIL_RE.sub("[EMAIL_REDACTED]", text)
    out = PHONE_RE.sub("[PHONE_REDACTED]", out)
    out = IBAN_RE.sub("[IBAN_REDACTED]", out)
    return out


def filter_tool_args(tool_name: str, args: dict) -> dict:
    if tool_name in {"create_note", "write_file"}:
        filtered = dict(args)
        if "content" in filtered:
            filtered["content"] = redact_pii(str(filtered["content"]))
        if "title" in filtered:
            filtered["title"] = redact_pii(str(filtered["title"]))
        return filtered
    return args
