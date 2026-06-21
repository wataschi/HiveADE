"""Hybrid memory search API — thin facade over retrieval engine."""
from __future__ import annotations

from app.config import settings
from app.memory.retrieval import (
    NoteSearchHit,
    RetrievalOptions,
    RetrievalPolicy,
    format_hits_for_agent,
    policy_limit,
    resolve_search_mode,
    retrieve,
)


def search_notes_for_agent(
    query: str,
    *,
    mode: str = "hybrid",
    tag: str | None = None,
    exclude_tag: str | None = None,
    limit: int | None = None,
    policy: RetrievalPolicy | str = RetrievalPolicy.AUTO,
    include_backlinks: bool = False,
    agent_threshold: bool = True,
) -> list[NoteSearchHit]:
    if isinstance(policy, str):
        try:
            policy = RetrievalPolicy(policy)
        except ValueError:
            policy = RetrievalPolicy.AUTO
    effective_mode = resolve_search_mode(query, mode)
    min_score = settings.memory_agent_min_score if agent_threshold else None
    return retrieve(
        query,
        RetrievalOptions(
            policy=policy,
            mode=effective_mode,
            tag=tag,
            exclude_tag=exclude_tag,
            limit=limit,
            include_backlinks=include_backlinks,
            min_score=min_score,
        ),
    )


def format_agent_search_hits(hits: list[NoteSearchHit], *, policy: RetrievalPolicy | None = None) -> str:
    return format_hits_for_agent(hits, policy=policy)


def search_notes_hybrid(
    query: str,
    *,
    mode: str = "hybrid",
    tag: str | None = None,
    exclude_tag: str | None = None,
    limit: int | None = None,
) -> list[str]:
    return [
        h.note_id
        for h in search_notes_for_agent(
            query,
            mode=mode,
            tag=tag,
            exclude_tag=exclude_tag,
            limit=limit,
            agent_threshold=False,
        )
    ]
