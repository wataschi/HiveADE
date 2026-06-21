"""Live pass state for Guardian (decoupled from pipeline/runtime loops)."""
from __future__ import annotations

import threading
from typing import Any

_PASS_CANCEL = threading.Event()
_PASS_LOCK = threading.Lock()
_PASS_STATE: dict[str, Any] = {
    "running": False,
    "full": False,
    "dry_run": False,
    "phase": "idle",
    "phase_label": "",
    "scanned": 0,
    "total": 0,
    "current_note": "",
    "stats": {},
    "recent_actions": [],
    "plan_count": 0,
    "started_at": None,
    "cancel_requested": False,
}

PHASE_LABELS: dict[str, str] = {
    "starting": "Підготовка",
    "heuristic": "L1+L2 — метадані, dedup, rename",
    "append_only": "Cooldown — дозапис links",
    "semantic": "L3 — AI merge кластерів",
    "graph_reindex": "Rebuild графа + prune",
    "vectors": "Vector reindex",
    "idle": "Готово",
}


def emit_pass_progress(
    report: Any | None = None,
    *,
    phase: str | None = None,
    total: int | None = None,
    scanned: int | None = None,
    current_note: str | None = None,
    full: bool | None = None,
    dry_run: bool | None = None,
) -> None:
    """Оновити live-стан проходу (читається через GET /guardian/status)."""
    updates: dict[str, Any] = {}
    if phase is not None:
        updates["phase"] = phase
        updates["phase_label"] = PHASE_LABELS.get(phase, phase)
    if total is not None:
        updates["total"] = total
    if scanned is not None:
        updates["scanned"] = scanned
    if current_note is not None:
        updates["current_note"] = current_note
    if full is not None:
        updates["full"] = full
    if dry_run is not None:
        updates["dry_run"] = dry_run
    if report is not None:
        updates["stats"] = {
            "repaired": report.repaired,
            "merged": report.merged,
            "renamed": report.renamed,
            "links_added": report.links_added,
            "links_removed": report.links_removed,
            "skipped_cooldown": report.skipped_cooldown,
            "suggest_merge": report.suggest_merge,
            "semantic_clusters": report.semantic_clusters,
            "errors": len(report.errors or []),
        }
        updates["plan_count"] = len(report.dry_run_plan)
        updates["recent_actions"] = [a.to_dict() for a in report.dry_run_plan[-15:]]
    set_pass_state(**updates)


def pass_cancelled() -> bool:
    return _PASS_CANCEL.is_set()


def request_guardian_pass_cancel() -> None:
    _PASS_CANCEL.set()
    with _PASS_LOCK:
        _PASS_STATE["cancel_requested"] = True


def reset_pass_cancel() -> None:
    _PASS_CANCEL.clear()
    with _PASS_LOCK:
        _PASS_STATE["cancel_requested"] = False


def set_pass_state(**kwargs: Any) -> None:
    with _PASS_LOCK:
        _PASS_STATE.update(kwargs)


def snapshot_pass_state() -> dict[str, Any]:
    with _PASS_LOCK:
        return dict(_PASS_STATE)
