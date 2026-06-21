"""Research pipeline: DAG multi-agent deep research (ChiefEditor→Guide→Auditor→Writer).

Активується лише через mode=research (перемикач «Глибоке дослідження»).
Зберігається у pipeline_runs з маркером mode=research.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Awaitable, Callable

from app.config import settings
from app.logging.structured import log_event
from app.pipeline.research.context import ResearchPipelineContext, ResearchMeta
from app.pipeline.research.dag.entropy import compute_entropy
from app.pipeline.research.dag.graph import ResearchDAG
from app.pipeline.research.dag.verification import count_rejected_nodes, count_verified_nodes
from app.pipeline.research.dag.orchestrator import dag_orchestrator
from app.sessions.store import PIPELINE_CLIENT_ID, session_store


class ResearchPhase(str, Enum):
    INTAKE = "intake"
    PLANNING = "planning"
    RETRIEVAL = "information_retrieval"
    ANALYSIS = "deep_analysis"
    HYPOTHESES = "hypothesis_testing"
    VERIFY_EVIDENCE = "verification_evidence"
    SYNTHESIS = "synthesis"
    VERIFY_CLAIMS = "verification_claims"
    KNOWLEDGE = "knowledge_organization"
    CONVERGENCE = "evaluate_convergence"
    DEEPENING = "iterative_deepening"
    REPORT = "final_report"
    HITL = "hitl"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class ResearchRun:
    pipeline_id: str
    task_id: int | None
    goal: str
    phase: ResearchPhase = ResearchPhase.INTAKE
    state: str = "running"
    # Сесія чату користувача: фінальний звіт персиститься сюди,
    # щоб follow-up запити в тому ж чаті мали контекст дослідження
    session_id: str | None = None
    # Внутрішня сесія LLM-стадій (не потрапляє в архів чату)
    internal_session_id: str | None = None
    ctx: ResearchPipelineContext = field(default_factory=ResearchPipelineContext)
    dag: ResearchDAG = field(default_factory=ResearchDAG)
    final_report: str = ""
    pending_hitl: dict[str, Any] | None = None
    blocked_phase: str = ""
    # Людиночитний лог прогресу: по рядку після кожної стадії (для чату/UI)
    progress_log: list[str] = field(default_factory=list)
    # PTY session id вкладки — exec-команди стадій показуються у терміналі UI
    terminal_id: str | None = None
    cancel_requested: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": "research",
            "pipeline_id": self.pipeline_id,
            "task_id": self.task_id,
            "goal": self.goal,
            "phase": self.phase.value,
            "state": self.state,
            "session_id": self.session_id,
            "internal_session_id": self.internal_session_id,
            "terminal_id": self.terminal_id,
            "context": self.ctx.to_dict(),
            "dag": self.dag.to_dict(),
            "final_report": self.final_report,
            "pending_hitl": self.pending_hitl,
            "blocked_phase": self.blocked_phase,
            "progress_log": self.progress_log,
            "cancel_requested": self.cancel_requested,
        }

    def _agent_max_steps(self) -> int:
        if self.phase == ResearchPhase.PLANNING:
            return settings.deep_research_planning_max_tool_rounds
        return settings.deep_research_max_tool_rounds

    def status_dict(self) -> dict[str, Any]:
        """Компактний статус для API/tools (без повного дампа документів)."""
        collected = self.dag.all_collected_facts()
        verified_facts = self.dag.all_facts()
        live_entropy = round(compute_entropy(collected), 4) if collected else 0.0
        stored_entropy = float(
            self.ctx.convergence.components.get("entropy", self.ctx.convergence.score) or 0.0
        )
        delta_i = self.ctx.convergence.components.get("delta_I", 0.0)
        dag_summary = self.dag.summary_for_ui()
        facts_collected = len(collected)
        facts_verified = len(verified_facts)
        return {
            "mode": "research",
            "pipeline_id": self.pipeline_id,
            "task_id": self.task_id,
            "goal": self.goal,
            "phase": self.phase.value,
            "state": self.state,
            "iteration": self.dag.cycle,
            "agent_max_steps": self._agent_max_steps(),
            "max_iterations": settings.research_safety_max_cycles,
            "convergence_score": self.ctx.convergence.score,
            "convergence_components": self.ctx.convergence.components,
            "entropy": live_entropy,
            "entropy_convergence": stored_entropy,
            "delta_I": delta_i,
            "dag_nodes": dag_summary,
            "facts_collected": facts_collected,
            "facts_verified": facts_verified,
            # documents/findings — для UI: зібрано / верифіковано
            "documents": facts_collected,
            "findings": facts_verified,
            "nodes_verified": count_verified_nodes(dag_summary),
            "nodes_rejected": count_rejected_nodes(dag_summary),
            # Зворотна сумісність: claims_* = DAG node counts у deep-research режимі
            "claims_verified": count_verified_nodes(dag_summary),
            "claims_rejected": count_rejected_nodes(dag_summary),
            "open_questions": [],
            "viz": {
                "knowledge_graph_mermaid": self.ctx.viz.knowledge_graph_mermaid,
                "convergence_trend": self.ctx.viz.convergence_trend,
            },
            "final_report": self.final_report,
            "pending_hitl": self.pending_hitl,
            "session_id": self.session_id,
            "progress_log": self.progress_log,
        }


def _cleanup_internal_session(run: ResearchRun) -> None:
    """Прибрати службову сесію pipeline (без повідомлень у архіві)."""
    sid = run.internal_session_id
    if not sid:
        return
    session_store.delete_session(sid)
    run.internal_session_id = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ResearchStore:
    def _preserve_cancel_flags(self, run: ResearchRun, existing_row) -> None:
        """Не дати проміжному save() затерти запит на зупинку з БД."""
        if not existing_row:
            return
        # Термінальні стани мають зберігатись — інакше «cancelling» застрягає назавжди.
        if run.state in ("done", "failed", "cancelled"):
            return
        existing_state = str(existing_row["state"] or "")
        try:
            existing_data = json.loads(existing_row["context_json"])
        except (json.JSONDecodeError, TypeError):
            existing_data = {}
        if existing_state == "cancelling" or existing_data.get("state") == "cancelling":
            run.cancel_requested = True
            run.state = "cancelling"
        elif existing_data.get("cancel_requested"):
            run.cancel_requested = True

    def save(self, run: ResearchRun) -> None:
        with session_store._conn() as con:
            existing = con.execute(
                "SELECT created_at, state, context_json FROM pipeline_runs WHERE pipeline_id = ?",
                (run.pipeline_id,),
            ).fetchone()
            self._preserve_cancel_flags(run, existing)
            created = existing["created_at"] if existing else _now()
            con.execute(
                """
                INSERT INTO pipeline_runs
                (pipeline_id, task_id, goal, phase, context_json, state, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(pipeline_id) DO UPDATE SET
                    task_id=excluded.task_id,
                    goal=excluded.goal,
                    phase=excluded.phase,
                    context_json=excluded.context_json,
                    state=excluded.state,
                    updated_at=excluded.updated_at
                """,
                (
                    run.pipeline_id,
                    run.task_id,
                    run.goal,
                    run.phase.value,
                    json.dumps(run.to_dict(), ensure_ascii=False),
                    run.state,
                    created,
                    _now(),
                ),
            )
        _active[run.pipeline_id] = run

    def list_active(self, limit: int = 20) -> list[ResearchRun]:
        """Запущені research-pipeline (running / awaiting_hitl) — для UI після reload."""
        with session_store._conn() as con:
            rows = con.execute(
                """
                SELECT context_json FROM pipeline_runs
                WHERE state IN ('running', 'awaiting_hitl', 'cancelling')
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        runs: list[ResearchRun] = []
        for row in rows:
            data = json.loads(row["context_json"])
            if data.get("mode") != "research":
                continue
            try:
                ResearchPhase(data.get("phase", "intake"))
            except ValueError:
                continue
            runs.append(self._run_from_dict(data))
        return runs

    def _run_from_dict(self, data: dict[str, Any]) -> ResearchRun:
        try:
            phase = ResearchPhase(data.get("phase", "intake"))
        except ValueError:
            phase = ResearchPhase.INTAKE
        return ResearchRun(
            pipeline_id=data["pipeline_id"],
            task_id=data.get("task_id"),
            goal=data["goal"],
            phase=phase,
            state=data.get("state", "running"),
            session_id=data.get("session_id"),
            internal_session_id=data.get("internal_session_id"),
            ctx=ResearchPipelineContext.from_dict(data.get("context") or {}),
            dag=ResearchDAG.from_dict(data.get("dag")),
            final_report=data.get("final_report", ""),
            pending_hitl=data.get("pending_hitl"),
            blocked_phase=data.get("blocked_phase", ""),
            progress_log=data.get("progress_log", []),
            terminal_id=data.get("terminal_id"),
            cancel_requested=bool(data.get("cancel_requested")),
        )

    def load(self, pipeline_id: str) -> ResearchRun | None:
        with session_store._conn() as con:
            row = con.execute(
                "SELECT context_json FROM pipeline_runs WHERE pipeline_id = ?",
                (pipeline_id,),
            ).fetchone()
        if not row:
            return None
        data = json.loads(row["context_json"])
        if data.get("mode") != "research":
            return None
        return self._run_from_dict(data)


research_store = ResearchStore()
_active: dict[str, ResearchRun] = {}
_advance_tasks: dict[str, asyncio.Task] = {}
_finalize_tasks: dict[str, asyncio.Task] = {}


def _register_advance(pipeline_id: str, task: asyncio.Task) -> None:
    _advance_tasks[pipeline_id] = task

    def _done(_t: asyncio.Task) -> None:
        _advance_tasks.pop(pipeline_id, None)

    task.add_done_callback(_done)


def _register_finalize(pipeline_id: str, task: asyncio.Task) -> None:
    _finalize_tasks[pipeline_id] = task

    def _done(_t: asyncio.Task) -> None:
        _finalize_tasks.pop(pipeline_id, None)

    task.add_done_callback(_done)


class ResearchPipelineStateMachine:
    def create(
        self,
        *,
        goal: str,
        task_id: int | None = None,
        terminal_id: str | None = None,
        chat_session_id: str | None = None,
    ) -> ResearchRun:
        session_store.purge_research_internal_sessions()
        internal_sid = session_store.create_session(
            client_id=PIPELINE_CLIENT_ID, role="pipeline"
        )
        from app.agents import cancel as cancel_flags

        cancel_flags.clear(internal_sid)
        run = ResearchRun(
            pipeline_id=str(uuid.uuid4()),
            task_id=task_id,
            goal=goal,
            terminal_id=terminal_id,
            session_id=chat_session_id,
            internal_session_id=internal_sid,
            ctx=ResearchPipelineContext(
                meta=ResearchMeta(
                    goal=goal,
                    iteration=1,
                    max_iterations=settings.research_max_iterations,
                )
            ),
        )
        _active[run.pipeline_id] = run
        research_store.save(run)
        log_event("research_pipeline_start", pipeline_id=run.pipeline_id, task_id=task_id)
        return run

    def register_advance_task(self, pipeline_id: str, task: asyncio.Task) -> None:
        _register_advance(pipeline_id, task)

    def is_advance_running(self, pipeline_id: str) -> bool:
        task = _advance_tasks.get(pipeline_id)
        return task is not None and not task.done()

    def is_finalize_running(self, pipeline_id: str) -> bool:
        task = _finalize_tasks.get(pipeline_id)
        return task is not None and not task.done()

    def needs_partial_finalize(self, run: ResearchRun | None) -> bool:
        if not run or run.final_report:
            return False
        if run.state not in ("cancelling", "running") and not run.cancel_requested:
            return False
        return not self.is_advance_running(run.pipeline_id) and not self.is_finalize_running(run.pipeline_id)

    def register_finalize_task(self, pipeline_id: str, task: asyncio.Task) -> None:
        _register_finalize(pipeline_id, task)

    async def advance(
        self,
        host,
        run: ResearchRun,
        *,
        client_id: str = "default",
        hitl_action_id: str | None = None,
        on_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> ResearchRun:
        if run.state in ("cancelled", "failed", "done"):
            return run

        if run.phase == ResearchPhase.HITL and hitl_action_id and run.blocked_phase:
            try:
                run.phase = ResearchPhase(run.blocked_phase)
            except ValueError:
                run.state = "failed"
                research_store.save(run)
                return run
            run.blocked_phase = ""
            run.pending_hitl = None
            run.state = "running"

        if run.phase == ResearchPhase.INTAKE:
            run.phase = ResearchPhase.PLANNING
            run.progress_log.append("DAG deep research: старт")
            research_store.save(run)

        try:
            run = await dag_orchestrator.run(host, run, on_event=on_event)
        except Exception as exc:
            run.progress_log.append(f"DAG збій: {exc}")
            if run.cancel_requested:
                run.state = "cancelling"
                run.phase = ResearchPhase.CANCELLED
            else:
                run.phase = ResearchPhase.FAILED
                run.state = "failed"
            log_event("dag_research_error", pipeline_id=run.pipeline_id, error=str(exc))

        if run.cancel_requested and not run.final_report and run.state == "cancelling":
            try:
                run = await dag_orchestrator.finalize_report(host, run, partial=True, on_event=on_event)
            except Exception as exc:
                run.progress_log.append(f"Збій звіту за зупинкою: {exc}")
                run.state = "cancelled"
                run.phase = ResearchPhase.CANCELLED
                log_event("research_partial_report_error", pipeline_id=run.pipeline_id, error=str(exc))

        if run.state in ("done", "failed", "cancelled"):
            _cleanup_internal_session(run)

        research_store.save(run)
        _active[run.pipeline_id] = run
        log_event(
            "research_pipeline_state",
            pipeline_id=run.pipeline_id,
            phase=run.phase.value,
            state=run.state,
        )
        return run

    def list_active_runs(self, limit: int = 20) -> list[ResearchRun]:
        seen: set[str] = set()
        runs: list[ResearchRun] = []
        for run in list(_active.values()):
            run = self._heal_orphaned_run(run)
            if run.state in ("running", "awaiting_hitl", "cancelling"):
                runs.append(run)
                seen.add(run.pipeline_id)
        for run in research_store.list_active(limit=limit):
            if run.pipeline_id not in seen:
                run = self._heal_orphaned_run(run)
                if run.state in ("running", "awaiting_hitl", "cancelling"):
                    runs.append(run)
        return runs

    def _heal_orphaned_run(self, run: ResearchRun | None) -> ResearchRun | None:
        """Закрити pipeline без активного advance (після збою, рестарту або зависання)."""
        if not run or run.state in ("done", "failed", "cancelled"):
            return run
        if self.is_advance_running(run.pipeline_id):
            return run
        if run.state == "cancelling":
            # Звіт ще формується або має бути сформований — не закривати без final_report.
            if run.final_report:
                run.state = "cancelled"
                run.phase = ResearchPhase.CANCELLED
                research_store.save(run)
                _active[run.pipeline_id] = run
            return run
        return run

    def get(self, pipeline_id: str) -> ResearchRun | None:
        if pipeline_id in _active:
            return self._heal_orphaned_run(_active[pipeline_id])
        loaded = research_store.load(pipeline_id)
        if loaded:
            _active[pipeline_id] = loaded
        return self._heal_orphaned_run(loaded)

    def request_cancel(self, pipeline_id: str) -> ResearchRun | None:
        """Запит на зупинку: pipeline завершить поточний крок і згенерує звіт."""
        run = self.get(pipeline_id)
        if not run:
            return None
        if run.state in ("done", "failed", "cancelled"):
            return run
        if run.state == "cancelling" and run.cancel_requested:
            return run
        run.cancel_requested = True
        run.state = "cancelling"
        research_store.save(run)
        _active[pipeline_id] = run
        log_event("research_pipeline_cancel_requested", pipeline_id=pipeline_id)
        return run

    def stop_generation(self, pipeline_id: str) -> ResearchRun | None:
        """Зупинити поточну LLM-генерацію без завершення pipeline."""
        run = self.get(pipeline_id)
        if not run or run.state in ("done", "failed", "cancelled"):
            return run
        if run.internal_session_id:
            from app.agents import cancel as cancel_flags

            cancel_flags.request_cancel(run.internal_session_id)
        log_event("research_pipeline_generation_stop", pipeline_id=pipeline_id)
        return run

    async def finalize_cancelled(self, host, pipeline_id: str) -> ResearchRun | None:
        """Згенерувати звіт за зібраним матеріалом, якщо advance не виконується."""
        run = self.get(pipeline_id)
        if not run:
            return None
        if run.final_report:
            if run.state == "cancelling":
                run.state = "cancelled"
                run.phase = ResearchPhase.CANCELLED
                research_store.save(run)
            return run
        if run.state not in ("cancelling", "running") and not run.cancel_requested:
            return run
        run.cancel_requested = True
        run.state = "cancelling"
        research_store.save(run)
        try:
            run = await dag_orchestrator.finalize_report(host, run, partial=True)
        except Exception as exc:
            run.progress_log.append(f"Збій звіту за зупинкою: {exc}")
            run.state = "cancelled"
            run.phase = ResearchPhase.CANCELLED
            log_event("research_partial_report_error", pipeline_id=pipeline_id, error=str(exc))
        if not run.final_report and run.cancel_requested:
            fallback = dag_orchestrator.build_early_stop_report(run)
            run.final_report = fallback
            run.progress_log.append(f"Звіт за зупинкою (fallback, {len(fallback)} символів)")
            run.state = "cancelled"
            run.phase = ResearchPhase.CANCELLED
            if run.session_id and fallback:
                from app.sessions.store import session_store

                session_store.append_message(
                    run.session_id,
                    "assistant",
                    f"[Research Report — частковий] {fallback}",
                )
        _cleanup_internal_session(run)
        research_store.save(run)
        _active[pipeline_id] = run
        return run

    def cancel(self, pipeline_id: str) -> ResearchRun | None:
        """Сумісність з orchestration tools — лише запит на зупинку."""
        return self.request_cancel(pipeline_id)


research_sm = ResearchPipelineStateMachine()
