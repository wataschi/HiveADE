"""Work queue helpers for Guardian tier scheduling."""
from __future__ import annotations

from app.memory.guardian.store import _guardian_store


def enqueue_l1(note_id: str, *, scheduled_at: str | None = None, priority: int = 10) -> None:
    _guardian_store.enqueue(note_id, tier=1, priority=priority, scheduled_at=scheduled_at)


def enqueue_l2(note_id: str, *, priority: int = 5) -> None:
    _guardian_store.enqueue(note_id, tier=2, priority=priority)


def enqueue_l3(note_id: str, *, priority: int = 1) -> None:
    _guardian_store.enqueue(note_id, tier=3, priority=priority)


def pending_counts() -> dict[str, int]:
    return _guardian_store.queue_counts()


def dequeue_due_l1(limit: int = 50) -> list[str]:
    return _guardian_store.dequeue_due(1, limit=limit)
