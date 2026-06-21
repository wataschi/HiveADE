"""Background Guardian loop, cancel, runtime status."""
from __future__ import annotations

import asyncio
from typing import Any

from app.config import settings
from app.logging.structured import log_event
from app.memory.guardian.pass_state import (
    pass_cancelled,
    request_guardian_pass_cancel,
    reset_pass_cancel,
    set_pass_state,
    snapshot_pass_state,
)
from app.memory.guardian.pipeline import load_all_notes, run_guardian_full_pass, run_guardian_pass, run_l1_cooldown_pass
from app.memory.guardian.reporting import build_extended_status, guardian_report_dict
from app.memory.guardian.scheduler import due_maintenance_jobs, log_scheduled_job
from app.memory.guardian.store import _guardian_store
from app.memory.guardian.worker import start_guardian_worker, stop_guardian_worker, worker_status

_TASK: asyncio.Task | None = None
_BACKFILL_TASK: asyncio.Task | None = None
_EVENT_TASK: asyncio.Task | None = None
_SCHEDULER_TASK: asyncio.Task | None = None
_LAST_SCHEDULED: set[str] = set()


def guardian_runtime_status() -> dict[str, Any]:
    from pathlib import Path

    from app.memory.vector_store import vector_store

    bg = _TASK is not None and not _TASK.done()
    backfill = _BACKFILL_TASK is not None and not _BACKFILL_TASK.done()
    pass_state = snapshot_pass_state()
    if pass_state.get("phase") == "vectors":
        vs = vector_store.reindex_status()
        if vs.get("running") or vs.get("total"):
            pass_state["scanned"] = vs.get("done", pass_state.get("scanned", 0))
            pass_state["total"] = vs.get("total", pass_state.get("total", 0))
            if vs.get("current_note"):
                pass_state["current_note"] = vs["current_note"]
    mem = Path(settings.memory_dir)
    note_names = [p.name for p in mem.rglob("*.md")] if mem.is_dir() else []
    base = build_extended_status(pass_state)
    base["background_running"] = bg
    base["backfill_running"] = backfill
    base["notes_in_cooldown"] = _guardian_store.count_in_cooldown(note_names)
    base["worker"] = worker_status()
    base["event_worker"] = _EVENT_TASK is not None and not _EVENT_TASK.done()
    base["scheduler"] = _SCHEDULER_TASK is not None and not _SCHEDULER_TASK.done()
    return base


def is_guardian_background_running() -> bool:
    return _TASK is not None and not _TASK.done()


def touch_note_from_agent(note_id: str) -> None:
    from pathlib import Path

    from app.memory import parser as mp
    from app.memory.guardian.operations import content_hash, memory_dir
    from app.logging.structured import log_event as le

    if not note_id or note_id.endswith("skills-index.md"):
        return
    path = memory_dir() / (note_id if note_id.endswith(".md") else f"{note_id}.md")
    if not path.is_file():
        for p in memory_dir().rglob(Path(note_id).name if not note_id.endswith(".md") else note_id):
            path = p
            break
    content_hash_val = ""
    note = None
    if path.is_file():
        raw = path.read_text(encoding="utf-8")
        content_hash_val = content_hash(raw)
        note = mp.parse_note(path)
    if note:
        _guardian_store.touch_note_with_policy(note, content_hash=content_hash_val)
    else:
        _guardian_store.touch_note(path.name, content_hash=content_hash_val)
    le("memory_guardian_touch", note_id=path.name)


def clear_research_cooldown(pipeline_id: str) -> int:
    prefix = pipeline_id[:8] if len(pipeline_id) >= 8 else pipeline_id
    count = _guardian_store.clear_research_cooldown_batch(prefix)
    if count:
        log_event("memory_guardian_research_written", pipeline_id=prefix, cleared=count)
    return count


async def _startup_backfill() -> None:
    await asyncio.sleep(8)
    try:
        if not load_all_notes():
            log_event("memory_guardian_backfill_skipped", reason="no_notes", memory_dir=settings.memory_dir)
            return
        report = await asyncio.to_thread(run_guardian_full_pass)
        log_event("memory_guardian_startup_backfill", memory_dir=settings.memory_dir, **guardian_report_dict(report))
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        log_event("memory_guardian_startup_backfill_failed", error=str(exc))


async def _guardian_loop() -> None:
    interval = max(60, settings.memory_guardian_interval_seconds)
    await asyncio.sleep(15)
    while True:
        try:
            reset_pass_cancel()
            set_pass_state(running=True, full=False, phase="heuristic", scanned=0, total=0)
            await asyncio.to_thread(run_guardian_pass, cancel_check=pass_cancelled)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log_event("memory_guardian_failed", error=str(exc))
        finally:
            set_pass_state(running=False, phase="idle")
        await asyncio.sleep(interval)


async def _event_worker_loop() -> None:
    """B3: обробка L1 при expiry cooldown."""
    await asyncio.sleep(20)
    while True:
        try:
            if settings.memory_guardian_event_worker_enabled:
                await asyncio.to_thread(run_l1_cooldown_pass)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log_event("memory_guardian_event_worker_failed", error=str(exc))
        await asyncio.sleep(60)


async def _scheduler_loop() -> None:
    """D5: cron maintenance jobs."""
    global _LAST_SCHEDULED
    await asyncio.sleep(30)
    while True:
        try:
            jobs = due_maintenance_jobs()
            for job in jobs:
                key = f"{job}"
                if key in _LAST_SCHEDULED:
                    continue
                _LAST_SCHEDULED.add(key)
                log_scheduled_job(job)
                if job == "incremental":
                    await asyncio.to_thread(run_guardian_pass, full=False)
                elif job == "full_semantic":
                    await asyncio.to_thread(run_guardian_pass, full=True)
                elif job == "vector_full":
                    from app.memory.vector_store import vector_store

                    await asyncio.to_thread(vector_store.reindex_all)
                elif job == "archive_purge":
                    await asyncio.to_thread(_guardian_store.purge_old_error_logs)
            if len(_LAST_SCHEDULED) > 20:
                _LAST_SCHEDULED.clear()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log_event("memory_guardian_scheduler_failed", error=str(exc))
        await asyncio.sleep(60)


def start_memory_guardian() -> None:
    global _TASK, _BACKFILL_TASK, _EVENT_TASK, _SCHEDULER_TASK
    if not settings.memory_guardian_enabled:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    if _TASK is None or _TASK.done():
        if settings.should_backfill_memory_on_start() and (
            _BACKFILL_TASK is None or _BACKFILL_TASK.done()
        ):
            _BACKFILL_TASK = loop.create_task(_startup_backfill())
            log_event("memory_guardian_backfill_scheduled")
        _TASK = loop.create_task(_guardian_loop())
    if settings.memory_guardian_event_worker_enabled and (_EVENT_TASK is None or _EVENT_TASK.done()):
        _EVENT_TASK = loop.create_task(_event_worker_loop())
    if _SCHEDULER_TASK is None or _SCHEDULER_TASK.done():
        _SCHEDULER_TASK = loop.create_task(_scheduler_loop())
    start_guardian_worker()
    log_event(
        "memory_guardian_started",
        interval_seconds=settings.memory_guardian_interval_seconds,
        backfill_on_start=settings.should_backfill_memory_on_start(),
    )


async def stop_memory_guardian(*, cancel_pass: bool = True) -> None:
    global _TASK, _BACKFILL_TASK, _EVENT_TASK, _SCHEDULER_TASK
    if cancel_pass:
        request_guardian_pass_cancel()
    for task in (_BACKFILL_TASK, _TASK, _EVENT_TASK, _SCHEDULER_TASK):
        if task is None or task.done():
            continue
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    await stop_guardian_worker()
    _BACKFILL_TASK = None
    _TASK = None
    _EVENT_TASK = None
    _SCHEDULER_TASK = None
    log_event("memory_guardian_stopped", cancel_pass=cancel_pass)


def stop_memory_guardian_background() -> None:
    global _TASK, _BACKFILL_TASK, _EVENT_TASK, _SCHEDULER_TASK
    request_guardian_pass_cancel()
    for task in (_BACKFILL_TASK, _TASK, _EVENT_TASK, _SCHEDULER_TASK):
        if task is not None and not task.done():
            task.cancel()
    _BACKFILL_TASK = None
    _TASK = None
    _EVENT_TASK = None
    _SCHEDULER_TASK = None
