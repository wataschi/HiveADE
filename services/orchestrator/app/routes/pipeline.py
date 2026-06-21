"""Pipeline REST API: simple (Researcher→Analyst→Reviewer) та research (evidence-first)."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.pipeline.research.state_machine import research_sm
from app.pipeline.state_machine import pipeline_sm
from app.sessions.store import session_store

router = APIRouter()
logger = logging.getLogger(__name__)


class PipelineStartRequest(BaseModel):
    task_id: int | None = None
    goal: str
    client_id: str = "default"
    terminal_id: str | None = None
    # "simple" — лінійний Researcher→Analyst→Reviewer;
    # "research" — ітеративний evidence-first pipeline (8 стадій, конвергенція)
    mode: str = "simple"
    # Сесія чату, з якої запущено pipeline: goal і фінальний звіт
    # персистяться в неї, щоб follow-up запити мали контекст
    session_id: str | None = None


class PipelineStartResponse(BaseModel):
    pipeline_id: str
    phase: str
    state: str
    mode: str = "simple"
    researcher_output: str = ""
    analyst_output: str = ""
    reviewer_output: str = ""
    pending_hitl: dict[str, Any] | None = None
    session_id: str | None = None
    # research-mode поля
    iteration: int | None = None
    max_iterations: int | None = None
    convergence_score: float | None = None
    convergence_components: dict[str, float] | None = None
    open_questions: list[str] | None = None
    viz: dict[str, Any] | None = None
    progress_log: list[str] | None = None
    entropy: float | None = None
    delta_I: float | None = None
    dag_nodes: list[dict[str, Any]] | None = None


class PipelineApproveRequest(BaseModel):
    approved: bool = True
    client_id: str = "default"


def _to_response(ctx) -> PipelineStartResponse:
    return PipelineStartResponse(
        pipeline_id=ctx.pipeline_id,
        phase=ctx.phase.value,
        state=ctx.state,
        mode="simple",
        researcher_output=ctx.researcher_output,
        analyst_output=ctx.analyst_output,
        reviewer_output=ctx.reviewer_output,
        pending_hitl=ctx.pending_hitl,
        session_id=ctx.session_id,
    )


def _to_research_response(run) -> PipelineStartResponse:
    status = run.status_dict()
    return PipelineStartResponse(
        pipeline_id=run.pipeline_id,
        phase=run.phase.value,
        state=run.state,
        mode="research",
        # final_report у reviewer_output — сумісність з UI простого pipeline
        reviewer_output=run.final_report,
        pending_hitl=run.pending_hitl,
        session_id=run.session_id,
        iteration=status["iteration"],
        max_iterations=status["max_iterations"],
        convergence_score=status["convergence_score"],
        convergence_components=status["convergence_components"],
        open_questions=status["open_questions"],
        viz=status["viz"],
        progress_log=status["progress_log"],
        entropy=status.get("entropy"),
        delta_I=status.get("delta_I"),
        dag_nodes=status.get("dag_nodes"),
    )


def _find(pipeline_id: str):
    """(owner, ctx|run): research-записи мають mode=research, інші — simple."""
    run = research_sm.get(pipeline_id)
    if run:
        return "research", run
    ctx = pipeline_sm.get(pipeline_id)
    if ctx:
        return "simple", ctx
    return None, None


@router.post("/start", response_model=PipelineStartResponse)
async def start_pipeline(body: PipelineStartRequest, request: Request):
    """Create a pipeline and run it in background; poll /status for progress."""
    host = getattr(request.app.state, "mcp", None)
    if not host:
        raise HTTPException(503, "MCP host not ready")

    if body.session_id:
        session_store.append_message(body.session_id, "user", body.goal)

    mode = body.mode if body.mode == "research" else "research"
    if mode != "research":
        mode = "research"

    run = research_sm.create(
        task_id=body.task_id,
        goal=body.goal,
        terminal_id=body.terminal_id,
        chat_session_id=body.session_id,
    )

    async def _run_research():
        try:
            await research_sm.advance(host, run, client_id=body.client_id)
        except Exception:
            logger.exception(
                "research pipeline crashed",
                extra={"pipeline_id": run.pipeline_id, "phase": run.phase.value},
            )
            run.progress_log.append(
                f"[{run.dag.cycle}] Збій на стадії {run.phase.value}: "
                "внутрішня помилка (див. логи orchestrator)"
            )
            run.state = "failed"
            from app.pipeline.research.state_machine import research_store

            research_store.save(run)

    task = asyncio.create_task(_run_research())
    research_sm.register_advance_task(run.pipeline_id, task)
    return _to_research_response(run)


@router.get("/running")
async def list_running_pipelines(limit: int = 20):
    """Активні pipeline для відновлення UI після перезавантаження сторінки."""
    items: list[dict] = []
    for run in research_sm.list_active_runs(limit=limit):
        items.append(
            {
                "pipeline_id": run.pipeline_id,
                "mode": "research",
                "state": run.state,
                "phase": run.phase.value,
                "goal": run.goal,
                "session_id": run.session_id,
                "updated_at": None,
            }
        )
    for ctx in pipeline_sm.list_active_runs(limit=limit):
        items.append(
            {
                "pipeline_id": ctx.pipeline_id,
                "mode": "simple",
                "state": ctx.state,
                "phase": ctx.phase.value,
                "goal": ctx.goal,
                "session_id": ctx.session_id,
                "updated_at": None,
            }
        )
    return {"pipelines": items}


@router.get("/{pipeline_id}/status", response_model=PipelineStartResponse)
async def pipeline_status(pipeline_id: str, request: Request):
    owner, obj = _find(pipeline_id)
    if not obj:
        raise HTTPException(404, "pipeline not found")
    if owner == "research" and research_sm.needs_partial_finalize(obj):
        host = getattr(request.app.state, "mcp", None)
        if host:

            async def _finalize() -> None:
                try:
                    await research_sm.finalize_cancelled(host, pipeline_id)
                except Exception:
                    logger.exception(
                        "research partial report failed on status poll",
                        extra={"pipeline_id": pipeline_id},
                    )

            task = asyncio.create_task(_finalize())
            research_sm.register_finalize_task(pipeline_id, task)
        obj = research_sm.get(pipeline_id) or obj
    return _to_research_response(obj) if owner == "research" else _to_response(obj)


@router.post("/{pipeline_id}/approve", response_model=PipelineStartResponse)
async def pipeline_approve(pipeline_id: str, body: PipelineApproveRequest, request: Request):
    host = getattr(request.app.state, "mcp", None)
    if not host:
        raise HTTPException(503, "MCP host not ready")
    owner, obj = _find(pipeline_id)
    if not obj:
        raise HTTPException(404, "pipeline not found")
    if not obj.pending_hitl:
        raise HTTPException(400, "no pending HITL action")
    action_id = obj.pending_hitl.get("action_id")
    if not action_id:
        raise HTTPException(400, "invalid pending_hitl")
    from app.security.hitl import hitl_registry

    hitl_registry.resolve(action_id, body.approved)
    if not body.approved:
        obj.state = "failed"
        obj.pending_hitl = None
        return _to_research_response(obj) if owner == "research" else _to_response(obj)

    obj.state = "running"
    sm = research_sm if owner == "research" else pipeline_sm

    async def _resume():
        try:
            await sm.advance(host, obj, client_id=body.client_id, hitl_action_id=action_id)
        except Exception:
            obj.state = "failed"

    asyncio.create_task(_resume())
    return _to_research_response(obj) if owner == "research" else _to_response(obj)


@router.post("/{pipeline_id}/stop-generation")
async def pipeline_stop_generation(pipeline_id: str):
    """Перервати поточну LLM-генерацію без формування фінального звіту."""
    owner, obj = _find(pipeline_id)
    if not obj:
        raise HTTPException(404, "pipeline not found")
    if owner != "research":
        raise HTTPException(400, "stop-generation is only supported for research pipelines")
    run = research_sm.stop_generation(pipeline_id)
    return {
        "pipeline_id": pipeline_id,
        "generation_stop_requested": True,
        "state": run.state if run else "unknown",
    }


@router.post("/{pipeline_id}/cancel", response_model=PipelineStartResponse)
async def pipeline_cancel(pipeline_id: str, request: Request):
    owner, obj = _find(pipeline_id)
    if not obj:
        raise HTTPException(404, "pipeline not found")
    if owner == "research":
        from app.agents import cancel as cancel_flags

        host = getattr(request.app.state, "mcp", None)
        run = research_sm.request_cancel(pipeline_id)
        if run and run.internal_session_id:
            cancel_flags.request_cancel(run.internal_session_id)
        if host and run and not run.final_report and not research_sm.is_advance_running(pipeline_id):

            async def _finalize() -> None:
                try:
                    await research_sm.finalize_cancelled(host, pipeline_id)
                except Exception:
                    logger.exception("research partial report failed", extra={"pipeline_id": pipeline_id})

            task = asyncio.create_task(_finalize())
            research_sm.register_finalize_task(pipeline_id, task)
        return _to_research_response(run)
    return _to_response(pipeline_sm.cancel(pipeline_id))
