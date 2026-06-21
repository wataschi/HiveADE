"""Thread/async context for active QA exploration (browser tool dispatch)."""
from __future__ import annotations

import contextvars

_exploration_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "qa_exploration_id", default=None
)


def set_exploration_id(exploration_id: str | None) -> contextvars.Token:
    return _exploration_id.set(exploration_id)


def reset_exploration_id(token: contextvars.Token) -> None:
    _exploration_id.reset(token)


def get_exploration_id() -> str | None:
    return _exploration_id.get()
