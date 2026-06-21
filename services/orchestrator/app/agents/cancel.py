"""Cancellation flags for in-flight agent runs (per session)."""
from __future__ import annotations

_cancelled: set[str] = set()


def request_cancel(session_id: str) -> None:
    _cancelled.add(session_id)


def is_cancelled(session_id: str) -> bool:
    return session_id in _cancelled


def clear(session_id: str) -> None:
    _cancelled.discard(session_id)
