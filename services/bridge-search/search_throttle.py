"""Jittered exponential backoff between SearXNG requests."""
from __future__ import annotations

import os
import random
import time

_MIN_MS = int(os.environ.get("SEARX_MIN_INTERVAL_MS", "800"))
_BACKOFF_MAX_MS = int(os.environ.get("SEARX_BACKOFF_MAX_MS", "15000"))

_last_request_at: float = 0.0
_consecutive_errors: int = 0


def _interval_ms() -> int:
    base = _MIN_MS * (2 ** min(_consecutive_errors, 5))
    jitter = random.randint(0, max(50, base // 4))
    return min(base + jitter, _BACKOFF_MAX_MS)


def before_search_request() -> None:
    global _last_request_at
    now = time.monotonic()
    elapsed_ms = (now - _last_request_at) * 1000 if _last_request_at else _MIN_MS
    wait_ms = _interval_ms() - elapsed_ms
    if wait_ms > 0:
        time.sleep(wait_ms / 1000.0)
    _last_request_at = time.monotonic()


def record_search_success() -> None:
    global _consecutive_errors
    _consecutive_errors = 0


def record_search_error() -> None:
    global _consecutive_errors
    _consecutive_errors += 1


def build_search_query(terms: list[str], *, site: str = "", operator: str = "AND") -> str:
    """Structure plain terms into a SearXNG-friendly query."""
    parts = [t.strip() for t in terms if t and t.strip()]
    if site:
        parts.append(f"site:{site}")
    if not parts:
        return ""
    if len(parts) == 1:
        return parts[0]
    sep = f" {operator.strip().upper()} "
    return sep.join(parts)
