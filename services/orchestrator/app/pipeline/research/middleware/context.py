"""Context variable for active deep-research pipeline."""
from __future__ import annotations

import contextvars
from dataclasses import dataclass, field
from typing import Any

_research_ctx: contextvars.ContextVar["ResearchMiddlewareContext | None"] = contextvars.ContextVar(
    "research_middleware_ctx", default=None
)


@dataclass
class ResearchMiddlewareContext:
    pipeline_id: str
    node_id: str = ""
    tool_hashes: set[str] = field(default_factory=set)
    assistant_replies: list[str] = field(default_factory=list)
    step_summaries: list[str] = field(default_factory=list)
    loop_injected: bool = False
    # Частковий звіт після «стоп» — дозволити Writer завершити синтез.
    allow_during_cancel: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


def set_research_context(ctx: ResearchMiddlewareContext | None) -> contextvars.Token:
    return _research_ctx.set(ctx)


def research_context() -> ResearchMiddlewareContext | None:
    return _research_ctx.get()


def pipeline_cancel_requested(pipeline_id: str | None = None) -> bool:
    """Чи користувач зупинив research-pipeline (кнопка «стоп» у UI)."""
    from app.pipeline.research.state_machine import research_sm, research_store

    pid = pipeline_id
    if not pid:
        ctx = research_context()
        pid = ctx.pipeline_id if ctx else None
    if not pid:
        return False
    ctx = research_context()
    if ctx and ctx.allow_during_cancel and (not pipeline_id or ctx.pipeline_id == pid):
        return False
    cached = research_sm.get(pid)
    if cached and (cached.cancel_requested or cached.state == "cancelling"):
        return True
    stored = research_store.load(pid)
    return bool(stored and (stored.cancel_requested or stored.state == "cancelling"))
