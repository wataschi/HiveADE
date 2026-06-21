"""Guardian pipeline orchestration L0–L3."""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from app.config import settings
from app.logging.structured import log_event
from app.memory import parser as mp
from app.memory.guardian.operations import (
    content_hash,
    find_duplicates,
    is_recent,
    memory_dir,
    merge_notes,
    pick_primary,
    reindex_guardian_vectors,
    repair_append_only,
    repair_regular,
    repair_skill,
    track_reindex,
)
from app.memory.guardian.conflict import check_conflict, handle_conflict, stamp_after_guardian
from app.memory.guardian.reporting import GuardianReport, guardian_report_dict
from app.memory.guardian.pass_state import emit_pass_progress, set_pass_state
from app.memory.guardian.store import _guardian_store
from app.skills import notes as skill_notes

CancelCheck = Callable[[], bool]


def load_all_notes() -> list[mp.ParsedNote]:
    from app.memory.guardian.paths import load_notes_from_disk

    return load_notes_from_disk()


def _priority_sort_candidates(
    notes: list[mp.ParsedNote],
    all_notes: list[mp.ParsedNote],
) -> list[mp.ParsedNote]:
    from app.memory.hygiene import note_health_score

    stems = {n.path.stem for n in all_notes}
    scored = [(note_health_score(n, stems, store=_guardian_store), n) for n in notes]
    scored.sort(key=lambda x: (-x[0], x[1].note_id))
    return [n for _, n in scored]


def _oldest_unprocessed(notes: list[mp.ParsedNote]) -> list[mp.ParsedNote]:
    def sort_key(n: mp.ParsedNote) -> tuple[str, str]:
        row = _guardian_store._row(n.note_id)
        processed = row["last_processed_at"] if row else ""
        return (processed or "", n.note_id)

    return sorted(notes, key=sort_key)


def _round_robin_select(
    candidates: list[mp.ParsedNote],
    all_notes: list[mp.ParsedNote],
    *,
    max_n: int,
) -> list[mp.ParsedNote]:
    if len(candidates) <= max_n:
        return candidates
    ratio = settings.memory_guardian_backlog_rotation_ratio
    priority_n = max(1, int(max_n * (1.0 - ratio)))
    backlog_n = max_n - priority_n
    by_health = _priority_sort_candidates(candidates, all_notes)
    priority = by_health[:priority_n]
    remaining = [n for n in candidates if n not in priority]
    backlog = _oldest_unprocessed(remaining)[:backlog_n]
    seen: set[str] = set()
    out: list[mp.ParsedNote] = []
    for n in priority + backlog:
        if n.note_id not in seen:
            seen.add(n.note_id)
            out.append(n)
    for n in by_health:
        if len(out) >= max_n:
            break
        if n.note_id not in seen:
            seen.add(n.note_id)
            out.append(n)
    return out[:max_n]


def _select_candidates(
    all_notes: list[mp.ParsedNote],
    *,
    full: bool = False,
    force: bool = False,
) -> list[mp.ParsedNote]:
    max_n = 10_000 if full else settings.memory_guardian_max_notes_per_pass
    lookback = timedelta(hours=settings.memory_guardian_lookback_hours)
    cutoff = datetime.now(timezone.utc) - lookback
    respect_cooldown = not force and (not full or settings.memory_guardian_respect_cooldown_on_full)
    out: list[mp.ParsedNote] = []
    for note in all_notes:
        if note.path.stem == mp.INDEX_NOTE:
            continue
        if respect_cooldown and _guardian_store.is_in_cooldown_for_note(note):
            continue
        if not full and not force:
            h = content_hash(note.raw)
            if _guardian_store.note_hash(note.note_id) == h and not is_recent(note, cutoff=cutoff):
                continue
        out.append(note)
    if not full and len(out) > max_n:
        out = _round_robin_select(out, all_notes, max_n=max_n)
    else:
        out = out[:max_n]
    return out


def _select_append_only_candidates(all_notes: list[mp.ParsedNote]) -> list[mp.ParsedNote]:
    if not settings.memory_guardian_append_only_in_cooldown:
        return []
    return [
        n
        for n in all_notes
        if n.path.stem != mp.INDEX_NOTE and _guardian_store.is_in_cooldown_for_note(n)
    ]


def _count_skipped_cooldown(all_notes: list[mp.ParsedNote], *, full: bool, force: bool) -> int:
    if force:
        return 0
    respect = (not full) or settings.memory_guardian_respect_cooldown_on_full
    if not respect:
        return 0
    return sum(
        1
        for n in all_notes
        if n.path.stem != mp.INDEX_NOTE and _guardian_store.is_in_cooldown_for_note(n)
    )


def _should_run_semantic_merge(full: bool) -> bool:
    if not settings.memory_guardian_semantic_enabled:
        return False
    if settings.memory_guardian_semantic_on_full_only and not full:
        return False
    return True


def _phase_timer(report: GuardianReport, phase: str, started: float) -> None:
    report.phase_timings[phase] = report.phase_timings.get(phase, 0) + int((time.monotonic() - started) * 1000)


def run_l1_cooldown_pass(*, dry_run: bool = False) -> GuardianReport:
    """B3: L1 для нотаток з expired cooldown (metadata + broken links only)."""
    report = GuardianReport(dry_run=dry_run)
    due_ids = _guardian_store.dequeue_due(1, limit=settings.memory_guardian_max_notes_per_pass)
    if not due_ids:
        return report
    all_notes = load_all_notes()
    by_id = {n.note_id: n for n in all_notes}
    for note_id in due_ids:
        note = by_id.get(note_id)
        if not note:
            continue
        if _guardian_store.is_in_cooldown_for_note(note):
            continue
        report.scanned += 1
        try:
            if check_conflict(note):
                if not dry_run:
                    handle_conflict(note)
                report.errors.append(f"{note_id}: conflict skip")
                continue
            _, note = repair_regular(
                note,
                all_notes,
                report,
                skip_auto_links=True,
                dry_run=dry_run,
            )
            if not dry_run:
                h = content_hash(note.path.read_text(encoding="utf-8"))
                _guardian_store.mark_verified(note.note_id, h)
                stamp_after_guardian(note)
                report.repaired += 1
            _guardian_store.mark_processed(note.note_id)
        except OSError as exc:
            report.errors.append(f"{note_id}: {exc}")
    return report


def run_guardian_pass(
    *,
    full: bool = False,
    force: bool = False,
    dry_run: bool | None = None,
    approve_merge: bool = False,
    cancel_check: CancelCheck | None = None,
) -> GuardianReport:
    """Один прохід Guardian (L0–L3). dry_run=True — лише план змін."""
    is_dry = settings.memory_guardian_dry_run_default if dry_run is None else dry_run
    report = GuardianReport(dry_run=is_dry)
    started_iso = mp.utc_now_iso()
    t0 = time.monotonic()
    cancelled = cancel_check or (lambda: False)

    set_pass_state(
        running=True,
        full=full,
        dry_run=is_dry,
        phase="starting",
        phase_label="Підготовка",
        scanned=0,
        total=0,
        current_note="",
        stats={},
        recent_actions=[],
        plan_count=0,
        started_at=started_iso,
        cancel_requested=False,
    )
    emit_pass_progress(report, phase="starting", total=0, scanned=0, full=full, dry_run=is_dry)

    skill_notes._ensure_index()
    all_notes = load_all_notes()
    report.skipped_cooldown = _count_skipped_cooldown(all_notes, full=full, force=force)
    candidates = _select_candidates(all_notes, full=full, force=force)
    append_candidates = _select_append_only_candidates(all_notes) if not force else []
    pool = [n for n in all_notes if n.path.stem != mp.INDEX_NOTE]
    processed_ids: set[str] = set()

    phase_start = time.monotonic()
    emit_pass_progress(
        report,
        phase="heuristic",
        total=len(candidates),
        scanned=0,
        full=full,
        dry_run=is_dry,
    )
    for note in candidates:
        if cancelled():
            report.errors.append("pass cancelled by user")
            break
        if note.note_id in processed_ids:
            continue
        report.scanned += 1
        emit_pass_progress(
            report,
            phase="heuristic",
            total=len(candidates),
            scanned=report.scanned,
            current_note=note.note_id,
        )
        try:
            if check_conflict(note):
                if not is_dry:
                    handle_conflict(note)
                report.errors.append(f"{note.note_id}: conflict skip")
                report.skipped_cooldown += 1
                continue
            dup = find_duplicates(note, pool)
            if dup and dup.note_id not in processed_ids:
                primary, secondary = pick_primary(note, dup)
                merge_notes(primary, secondary, report, all_notes, dry_run=is_dry)
                processed_ids.add(primary.note_id)
                processed_ids.add(secondary.note_id)
                if not is_dry:
                    pool = [n for n in load_all_notes() if n.path.stem != mp.INDEX_NOTE]
                    h = content_hash(primary.path.read_text(encoding="utf-8"))
                    _guardian_store.set_note_hash(primary.note_id, h)
                    _guardian_store.mark_verified(primary.note_id, h)
                continue

            before_hash = content_hash(note.raw)
            renamed_before = report.renamed
            skip_links = full  # full pass: graph rebuild later
            if note.is_skill:
                added, note = repair_skill(
                    note, all_notes, report, skip_auto_links=skip_links, dry_run=is_dry
                )
            else:
                added, note = repair_regular(
                    note, all_notes, report, skip_auto_links=skip_links, dry_run=is_dry
                )
            if not is_dry:
                after_hash = content_hash(note.path.read_text(encoding="utf-8"))
            else:
                after_hash = before_hash
            if added or after_hash != before_hash or report.renamed > renamed_before:
                report.repaired += 1
                report.links_added += added
                track_reindex(report, note.note_id)

            if not is_dry:
                _guardian_store.mark_verified(note.note_id, after_hash)
                stamp_after_guardian(note, dry_run=False)
            _guardian_store.mark_processed(note.note_id)
        except OSError as exc:
            report.errors.append(f"{note.note_id}: {exc}")
            log_event("memory_guardian_note_error", note_id=note.note_id, error=str(exc))

    _phase_timer(report, "heuristic", phase_start)

    if not cancelled() and append_candidates:
        phase_start = time.monotonic()
        emit_pass_progress(
            report,
            phase="append_only",
            total=len(append_candidates),
            scanned=0,
        )
        all_notes = load_all_notes()
        for i, note in enumerate(append_candidates):
            if cancelled():
                break
            emit_pass_progress(
                report,
                phase="append_only",
                total=len(append_candidates),
                scanned=i + 1,
                current_note=note.note_id,
            )
            try:
                fresh = mp.parse_note(note.path)
                repair_append_only(fresh, all_notes, report, dry_run=is_dry)
            except OSError as exc:
                report.errors.append(f"append {note.note_id}: {exc}")
        _phase_timer(report, "append_only", phase_start)

    if not cancelled() and _should_run_semantic_merge(full):
        phase_start = time.monotonic()
        emit_pass_progress(report, phase="semantic", total=0, scanned=0, current_note="LLM batch…")
        from app.memory.semantic_merge import run_semantic_merge_pass

        all_notes = load_all_notes()
        cooldown_stems = {
            n.path.stem
            for n in all_notes
            if not force and _guardian_store.is_in_cooldown_for_note(n)
        }

        def _on_semantic_merged(plan, deleted: list[str]) -> None:
            track_reindex(report, plan.primary_id)
            for d in deleted:
                report.plan("delete", d, reason="semantic merge")

        def _on_hitl_pending(plan) -> None:
            report.hitl_pending += 1
            report.suggest_merge += 1
            report.plan(
                "suggest_merge",
                plan.primary_id,
                target_id=",".join(plan.delete_ids[:3]),
                reason=plan.reason,
                confidence=getattr(plan, "confidence", 0.0),
            )
            emit_pass_progress(report, phase="semantic", current_note=plan.primary_id)

        clusters, merged, sem_errors, llm_calls, tokens = run_semantic_merge_pass(
            all_notes,
            cancel_check=cancel_check or cancelled,
            exclude_stems=cooldown_stems,
            on_merged=_on_semantic_merged if not is_dry else None,
            on_hitl_pending=_on_hitl_pending,
            dry_run=is_dry,
            approve_merge=approve_merge,
        )
        report.semantic_clusters = clusters
        report.semantic_merged = merged
        report.merged += merged
        report.llm_calls += llm_calls
        report.tokens_est += tokens
        report.errors.extend(sem_errors)
        emit_pass_progress(report, phase="semantic", scanned=report.semantic_clusters, total=report.semantic_clusters or 1)
        _phase_timer(report, "semantic", phase_start)

    if full and not cancelled() and not is_dry:
        phase_start = time.monotonic()
        emit_pass_progress(report, phase="graph_reindex", current_note="rebuild_all_note_links")
        from app.memory.linking import analyze_graph, rebuild_all_note_links

        all_notes = load_all_notes()
        report.graph_before = analyze_graph(all_notes).to_dict()

        link_notes = [
            n
            for n in all_notes
            if not (
                not force
                and settings.memory_guardian_respect_cooldown_on_full
                and _guardian_store.is_in_cooldown_for_note(n)
            )
        ]
        link_result = rebuild_all_note_links(link_notes)
        for n in link_notes:
            track_reindex(report, n.note_id)
        report.links_removed = link_result.links_removed
        report.links_added = link_result.links_added
        report.links_rebuilt_notes = link_result.notes_touched

        all_notes = load_all_notes()
        report.graph_after = analyze_graph(all_notes).to_dict()
        _phase_timer(report, "graph_reindex", phase_start)
    elif full and is_dry and not cancelled():
        report.plan("graph_rebuild", "all", reason="full pass graph + prune")

    if not cancelled():
        phase_start = time.monotonic()
        pending_vectors = len(report.reindex_pending - report.delete_pending)
        emit_pass_progress(
            report,
            phase="vectors",
            scanned=0,
            total=max(pending_vectors, 1),
            current_note="vector reindex",
        )
        reindex_guardian_vectors(report, full=full, dry_run=is_dry)
        _phase_timer(report, "vectors", phase_start)

    finished_iso = mp.utc_now_iso()
    duration_ms = int((time.monotonic() - t0) * 1000)
    detail = guardian_report_dict(report)
    detail["duration_ms"] = duration_ms
    detail["errors_by_type"] = _errors_by_type(report.errors or [])
    emit_pass_progress(report, phase="idle", scanned=report.scanned, total=len(candidates))
    set_pass_state(running=False, phase="idle", phase_label="Готово", current_note="")
    if not is_dry:
        _guardian_store.record_run(report, started=started_iso, finished=finished_iso, detail=detail)

    log_event(
        "memory_guardian_pass",
        scanned=report.scanned,
        repaired=report.repaired,
        merged=report.merged,
        semantic_clusters=report.semantic_clusters,
        semantic_merged=report.semantic_merged,
        dry_run=is_dry,
        hitl_pending=report.hitl_pending,
        duration_ms=duration_ms,
        llm_calls=report.llm_calls,
        full=full,
        cancelled=cancelled(),
    )
    if full and report.graph_after:
        log_event("memory_graph_health", **report.graph_after)
    return report


def _errors_by_type(errors: list[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for err in errors:
        key = err.split(":")[0] if ":" in err else "other"
        out[key] = out.get(key, 0) + 1
    return out


def run_guardian_full_pass(**kwargs: Any) -> GuardianReport:
    return run_guardian_pass(full=True, **kwargs)
