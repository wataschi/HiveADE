"""Проактивне збагачення контексту з BridgeMemory перед роботою агента."""
from __future__ import annotations

from app.config import settings
from app.logging.structured import log_event
from app.memory.retrieval import RetrievalPolicy, format_hits_for_agent, policy_limit, retrieve, RetrievalOptions


async def fetch_memory_context(
    host,
    query: str,
    *,
    exclude_skills: bool = True,
    session_id: str | None = None,
    policy: RetrievalPolicy | str = RetrievalPolicy.AUTO,
    include_backlinks: bool = False,
) -> str:
    """Prefetch: еталонний hybrid retrieval → snippets + citations."""
    q = (query or "").strip()
    if not q:
        return ""
    if isinstance(policy, str):
        try:
            policy = RetrievalPolicy(policy)
        except ValueError:
            policy = RetrievalPolicy.AUTO

    try:
        hits = retrieve(
            q[:200],
            RetrievalOptions(
                policy=policy,
                exclude_tag="skill" if exclude_skills else None,
                limit=policy_limit(policy),
                include_backlinks=include_backlinks,
                min_score=settings.memory_agent_min_score,
            ),
        )
        if not hits:
            return ""

        body = format_hits_for_agent(hits, policy=policy)
        log_event(
            "memory_context_injected",
            session_id=session_id,
            notes=len(hits),
            query=q[:80],
            policy=policy.value,
            vector=settings.vector_memory_enabled,
        )
        return (
            "[memory-context] Релевантні фрагменти з Memory "
            "(hybrid vector+keyword; cite as [[note.md#section]]; повний текст — get_note):\n\n"
            + body
        )
    except Exception as exc:
        log_event("memory_context_failed", session_id=session_id, error=str(exc))
        return ""
