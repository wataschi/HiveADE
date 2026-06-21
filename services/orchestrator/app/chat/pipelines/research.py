"""Deep research pipeline — wraps existing DAG orchestrator."""
from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable

from app.chat.metrics import QualityReport, research_quality_from_status
from app.chat.router import TaskMode
from app.pipeline.research.state_machine import research_sm


async def run(
    host,
    *,
    message: str,
    session_id: str | None,
    client_id: str = "default",
    terminal_id: str | None = None,
    on_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
) -> tuple[str, QualityReport, list[str], str | None, str | None]:
    async def emit(event_type: str, **data: Any) -> None:
        if on_event:
            await on_event({"type": event_type, **data})

    from app.agents.memory_context import fetch_memory_context
    from app.sessions.store import session_store

    if session_id:
        session_store.append_message(session_id, "user", message)

    memory_block = await fetch_memory_context(
        host,
        message,
        exclude_skills=True,
        session_id=session_id,
        policy="research",
        include_backlinks=True,
    )
    goal = message
    if memory_block:
        goal = f"{memory_block}\n\n---\n\nResearch goal:\n{message}"
        await emit("pipeline_progress", line="Memory prefetch: related notes loaded")

    run = research_sm.create(
        goal=goal,
        task_id=None,
        chat_session_id=session_id,
        terminal_id=terminal_id,
    )
    pipeline_id = run.pipeline_id
    await emit("pipeline_started", pipeline_id=pipeline_id, mode=TaskMode.RESEARCH.value)

    last_log = 0
    done = asyncio.Event()

    async def _advance() -> None:
        nonlocal run
        try:
            run = await research_sm.advance(host, run, client_id=client_id, on_event=on_event)
        finally:
            done.set()

    task = asyncio.create_task(_advance())
    research_sm.register_advance_task(pipeline_id, task)
    from app.agents import cancel as cancel_flags

    while not done.is_set():
        current = research_sm.get(pipeline_id)
        if current and (current.cancel_requested or current.state == "cancelling"):
            if current.internal_session_id:
                cancel_flags.request_cancel(current.internal_session_id)
        if session_id and cancel_flags.is_cancelled(session_id):
            research_sm.request_cancel(pipeline_id)
            current = research_sm.get(pipeline_id)
            if current and current.internal_session_id:
                cancel_flags.request_cancel(current.internal_session_id)
            cancel_flags.clear(session_id)
        current = research_sm.get(pipeline_id)
        if current:
            status = current.status_dict()
            await emit("quality_metrics", metrics=research_quality_from_status(status))
            if len(current.progress_log) > last_log:
                for line in current.progress_log[last_log:]:
                    await emit("pipeline_progress", line=line, pipeline_id=pipeline_id)
                last_log = len(current.progress_log)
        await asyncio.sleep(0.4)

    await task
    run = research_sm.get(pipeline_id) or run
    reply = (run.final_report or "").strip()
    if not reply and run.state == "failed":
        reply = f"Дослідження не вдалося: {run.progress_log[-1] if run.progress_log else run.state}"
    elif not reply and run.state == "cancelled":
        reply = (
            "Дослідження зупинено. Звіт ще формується або не вдалося його згенерувати — "
            "перевірте progress_log у pipeline status."
        )
    elif not reply:
        reply = "Дослідження завершено без фінального звіту."

    status = run.status_dict()
    rq = research_quality_from_status(status)
    metrics = QualityReport(
        confidence=float(rq["confidence"]),
        confidence_label=str(rq["confidence_label"]),
        sources_count=int(rq["sources_count"]),
        iterations=int(rq["iterations"]),
        claims_verified=int(rq["claims_verified"]),
        claims_rejected=int(rq["claims_rejected"]),
        entropy=float(rq["entropy"]),
        task_mode=TaskMode.RESEARCH.value,
    )
    tools_used: list[str] = ["research_pipeline"]
    await emit("pipeline_done", pipeline_id=pipeline_id, state=run.state)
    return reply, metrics, tools_used, session_id, pipeline_id
