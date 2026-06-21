"""Detect repetitive assistant outputs via token Jaccard similarity."""
from __future__ import annotations

import re
from typing import Iterable

_LOOP_THRESHOLD = 0.88
_TOKEN_RE = re.compile(r"[a-zA-Z0-9_]{2,}")


def tokens_from_text(text: str) -> set[str]:
    return set(_TOKEN_RE.findall(text.lower()))


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def max_similarity_to_recent(text: str, recent: Iterable[str]) -> float:
    ta = tokens_from_text(text)
    best = 0.0
    for prev in recent:
        score = jaccard(ta, tokens_from_text(prev))
        if score > best:
            best = score
    return best


def should_inject_loop_prompt(text: str, recent_replies: list[str]) -> bool:
    if not text or len(recent_replies) < 2:
        return False
    return max_similarity_to_recent(text, recent_replies[-5:]) >= _LOOP_THRESHOLD


LOOP_META_PROMPT = (
    "[system: your recent responses are highly repetitive. Change strategy: "
    "use different search queries, other sources, or a new analytical angle. "
    "Do not repeat the same tool calls.]"
)
