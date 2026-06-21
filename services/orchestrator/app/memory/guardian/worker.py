"""Async job queue for Guardian passes (non-blocking agent loop)."""
from __future__ import annotations

import asyncio
import json
from typing import Any

from app.config import settings
from app.logging.structured import log_event
from app.memory.guardian.pipeline import run_guardian_pass
from app.memory.guardian.reporting import guardian_report_dict
from app.memory.guardian.store import _guardian_store

_WORKER_TASK: asyncio.Task | None = None


def schedule_pass(
    *,
    full: bool = False,
    force: bool = False,
    dry_run: bool = False,
    approve_merge: bool = False,
    job_type: str = "manual",
) -> int:
    payload = json.dumps(
        {
            "full": full,
            "force": force,
            "dry_run": dry_run,
            "approve_merge": approve_merge,
        },
        ensure_ascii=False,
    )
    return _guardian_store.enqueue_job(job_type, payload)


def worker_status() -> dict[str, Any]:
    return {
        "worker_running": _WORKER_TASK is not None and not _WORKER_TASK.done(),
        "pending_jobs": _guardian_store.pending_job_count(),
    }


async def _process_jobs() -> None:
    while True:
        job = None
        try:
            job = _guardian_store.claim_next_job()
            if not job:
                await asyncio.sleep(2)
                continue
            params = json.loads(job["payload_json"] or "{}")
            log_event("memory_guardian_job_start", job_id=job["id"], job_type=job["job_type"])
            report = await asyncio.to_thread(
                run_guardian_pass,
                full=bool(params.get("full", False)),
                force=bool(params.get("force", False)),
                dry_run=bool(params.get("dry_run", False)),
                approve_merge=bool(params.get("approve_merge", False)),
            )
            _guardian_store.finish_job(job["id"], success=True, detail=guardian_report_dict(report))
            log_event("memory_guardian_job_done", job_id=job["id"], scanned=report.scanned)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if job is not None:
                _guardian_store.finish_job(job["id"], success=False, detail={"error": str(exc)})
            log_event("memory_guardian_job_failed", error=str(exc))
            await asyncio.sleep(5)


def start_guardian_worker() -> None:
    global _WORKER_TASK
    if not settings.memory_guardian_worker_enabled:
        return
    if _WORKER_TASK is not None and not _WORKER_TASK.done():
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    _WORKER_TASK = loop.create_task(_process_jobs())
    log_event("memory_guardian_worker_started")


async def stop_guardian_worker() -> None:
    global _WORKER_TASK
    if _WORKER_TASK is None or _WORKER_TASK.done():
        return
    _WORKER_TASK.cancel()
    try:
        await _WORKER_TASK
    except asyncio.CancelledError:
        pass
    _WORKER_TASK = None
