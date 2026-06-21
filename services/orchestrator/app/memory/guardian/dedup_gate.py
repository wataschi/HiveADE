"""Unified dedup authority for create_note and Guardian L2/L3."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from app.config import settings
from app.logging.structured import log_event
from app.memory.dedup import SimilarNote, find_similar_notes, heuristic_same_topic, should_block_create
from app.memory.guardian.store import _guardian_store
from app.memory.semantic_merge import CreateDedupPlan, llm_create_dedup_plan


@dataclass
class DedupDecision:
    action: str  # create | merge | skip
    target_id: str = ""
    title: str = ""
    content_body: str = ""
    reason: str = ""
    cached: bool = False
    score: float = 0.0


def _cache_key(title: str, content: str, candidate_ids: list[str]) -> str:
    payload = f"{title}\n{content[:2000]}|{','.join(sorted(candidate_ids))}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


class DedupGate:
    """Єдиний gate для create_note та Guardian dedup."""

    @staticmethod
    def evaluate(
        title: str,
        content: str,
        tags: str = "",
        *,
        similar: list[SimilarNote] | None = None,
        use_llm: bool | None = None,
    ) -> DedupDecision:
        if not settings.memory_create_dedup_enabled:
            return DedupDecision(action="create", reason="dedup disabled")

        candidates = similar or find_similar_notes(title, content, tags)
        if not candidates:
            return DedupDecision(action="create", reason="no candidates")

        ids = [c.note_id for c in candidates[:6]]
        key = _cache_key(title, content, ids)
        cached = _guardian_store.get_dedup_cache(key)
        if cached:
            try:
                data = json.loads(cached)
                return DedupDecision(
                    action=data.get("action", "create"),
                    target_id=data.get("target_id", ""),
                    title=data.get("title", ""),
                    content_body=data.get("content_body", ""),
                    reason=data.get("reason", ""),
                    score=float(data.get("score", 0.0)),
                    cached=True,
                )
            except (json.JSONDecodeError, TypeError, ValueError):
                pass

        blocked = should_block_create(candidates)
        if blocked:
            decision = DedupDecision(
                action="merge",
                target_id=blocked.note_id,
                reason=f"block threshold score={blocked.score:.2f}",
                score=blocked.score,
            )
            DedupGate._cache_decision(key, decision)
            return decision

        for sim in candidates:
            if heuristic_same_topic(title, content, sim):
                decision = DedupDecision(
                    action="merge",
                    target_id=sim.note_id,
                    reason=f"heuristic jaccard score={sim.score:.2f}",
                    score=sim.score,
                )
                DedupGate._cache_decision(key, decision)
                return decision

        llm_on = use_llm if use_llm is not None else settings.memory_create_dedup_ai_enabled
        if llm_on:
            plan = llm_create_dedup_plan(title, content, tags, candidates)
            if plan and plan.action == "merge" and plan.target_id:
                decision = DedupDecision(
                    action="merge",
                    target_id=plan.target_id,
                    title=plan.title,
                    content_body=plan.content_body,
                    reason=plan.reason,
                    score=candidates[0].score if candidates else 0.0,
                )
                DedupGate._cache_decision(key, decision)
                return decision

        decision = DedupDecision(action="create", reason="no merge match", score=candidates[0].score)
        DedupGate._cache_decision(key, decision)
        return decision

    @staticmethod
    def _cache_decision(key: str, decision: DedupDecision) -> None:
        payload = json.dumps(
            {
                "action": decision.action,
                "target_id": decision.target_id,
                "title": decision.title,
                "content_body": decision.content_body[:500] if decision.content_body else "",
                "reason": decision.reason,
                "score": decision.score,
            },
            ensure_ascii=False,
        )
        _guardian_store.set_dedup_cache(key, payload)
        log_event("memory_dedup_cached", action=decision.action, cached_key=key[:8])

    @staticmethod
    def plan_to_create_dedup(decision: DedupDecision) -> CreateDedupPlan | None:
        if decision.action != "merge":
            return None
        return CreateDedupPlan(
            action="merge",
            target_id=decision.target_id,
            title=decision.title,
            content_body=decision.content_body,
            reason=decision.reason,
        )
