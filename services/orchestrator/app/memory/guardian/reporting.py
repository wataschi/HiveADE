"""Guardian metrics, dry-run plans, status API helpers."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from app.config import settings
from app.memory import parser as mp
from app.memory.guardian.store import _guardian_store, parse_created


@dataclass
class DryRunAction:
    action: str  # merge | rename | delete | link_add | link_remove | metadata
    note_id: str
    target_id: str = ""
    reason: str = ""
    confidence: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "note_id": self.note_id,
            "target_id": self.target_id,
            "reason": self.reason,
            "confidence": self.confidence,
        }


@dataclass
class GuardianReport:
    scanned: int = 0
    repaired: int = 0
    merged: int = 0
    renamed: int = 0
    links_added: int = 0
    links_removed: int = 0
    links_rebuilt_notes: int = 0
    vectors_reindexed: int = 0
    semantic_clusters: int = 0
    semantic_merged: int = 0
    metadata_fixed: int = 0
    links_fixed: int = 0
    skipped_cooldown: int = 0
    append_only: int = 0
    suggest_merge: int = 0
    hitl_pending: int = 0
    dry_run: bool = False
    graph_before: dict[str, Any] | None = None
    graph_after: dict[str, Any] | None = None
    errors: list[str] | None = None
    reindex_pending: set[str] = field(default_factory=set)
    delete_pending: set[str] = field(default_factory=set)
    dry_run_plan: list[DryRunAction] = field(default_factory=list)
    phase_timings: dict[str, int] = field(default_factory=dict)
    llm_calls: int = 0
    tokens_est: int = 0
    notes_by_action: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.errors is None:
            self.errors = []

    def record_action(self, action: str, count: int = 1) -> None:
        self.notes_by_action[action] = self.notes_by_action.get(action, 0) + count

    def plan(
        self,
        action: str,
        note_id: str,
        *,
        target_id: str = "",
        reason: str = "",
        confidence: float = 1.0,
    ) -> None:
        if not self.dry_run:
            return
        self.dry_run_plan.append(
            DryRunAction(
                action=action,
                note_id=note_id,
                target_id=target_id,
                reason=reason,
                confidence=confidence,
            )
        )


def guardian_report_dict(report: GuardianReport) -> dict[str, Any]:
    out: dict[str, Any] = {
        "scanned": report.scanned,
        "repaired": report.repaired,
        "merged": report.merged,
        "renamed": report.renamed,
        "links_added": report.links_added,
        "links_removed": report.links_removed,
        "links_rebuilt_notes": report.links_rebuilt_notes,
        "vectors_reindexed": report.vectors_reindexed,
        "semantic_clusters": report.semantic_clusters,
        "semantic_merged": report.semantic_merged,
        "metadata_fixed": report.metadata_fixed,
        "links_fixed": report.links_fixed,
        "skipped_cooldown": report.skipped_cooldown,
        "append_only": report.append_only,
        "suggest_merge": report.suggest_merge,
        "hitl_pending": report.hitl_pending,
        "dry_run": report.dry_run,
        "vectors_pending": len(report.reindex_pending),
        "errors": report.errors or [],
        "phase_timings_ms": report.phase_timings,
        "llm_calls": report.llm_calls,
        "tokens_est": report.tokens_est,
        "notes_by_action": report.notes_by_action,
    }
    if report.graph_before is not None:
        out["graph_before"] = report.graph_before
    if report.graph_after is not None:
        out["graph_after"] = report.graph_after
    if report.dry_run_plan:
        out["dry_run_plan"] = [a.to_dict() for a in report.dry_run_plan]
    return out


def last_run_summary() -> dict[str, Any]:
    row = _guardian_store.last_run_row()
    if not row:
        return {}
    detail = json.loads(row["detail_json"] or "{}")
    return {
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "scanned": row["scanned"],
        "repaired": row["repaired"],
        "merged": row["merged"],
        "links_added": row["links_added"],
        "duration_ms": detail.get("duration_ms"),
        "llm_calls": detail.get("llm_calls", 0),
        "tokens_est": detail.get("tokens_est", 0),
        "phase_timings": detail.get("phase_timings_ms", {}),
        "notes_by_action": detail.get("notes_by_action", {}),
        "errors_by_type": detail.get("errors_by_type", {}),
        "errors": detail.get("errors", []),
    }


def build_status_health(all_notes: list[Any]) -> dict[str, Any]:
    from app.memory.hygiene import note_health_score
    from app.memory.linking import analyze_graph

    stems = {n.path.stem for n in all_notes}
    scores = [note_health_score(n, stems, store=_guardian_store) for n in all_notes]
    avg = round(sum(scores) / len(scores)) if scores else 0
    graph = analyze_graph(all_notes)
    broken = 0
    for note in all_notes:
        for target in mp.parse_links_section(note.body):
            if target not in stems and target != note.path.stem:
                broken += 1
                break
    return {
        "avg_score": avg,
        "orphans": graph.orphan_count,
        "broken_links": broken,
    }


def build_extended_status(pass_state: dict[str, Any]) -> dict[str, Any]:
    from app.memory.guardian.pipeline import load_all_notes

    all_notes = load_all_notes()
    return {
        "queue": _guardian_store.queue_counts(),
        "health": build_status_health(all_notes),
        "last_run": last_run_summary(),
        "notes_by_state": _guardian_store.notes_by_state(),
        "pass": pass_state,
        "enabled": settings.memory_guardian_enabled,
        "interval_seconds": settings.memory_guardian_interval_seconds,
        "semantic_enabled": settings.memory_guardian_semantic_enabled,
        "cooldown_hours": settings.memory_guardian_cooldown_hours,
        "cooldown_research_hours": settings.memory_guardian_cooldown_research_hours,
    }
