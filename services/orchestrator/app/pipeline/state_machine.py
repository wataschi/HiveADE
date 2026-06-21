"""Pipeline state machine: Researcher → Analyst → Reviewer."""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from app.agents.loop import run_agent_loop
from app.agents.router import AgentRole
from app.logging.structured import log_event
from app.sessions.store import session_store


class PipelinePhase(str, Enum):
    INTAKE = "intake"
    RESEARCHER = "researcher"
    ANALYST = "analyst"
    REVIEWER = "reviewer"
    HITL = "hitl"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class PipelineContext:
    pipeline_id: str
    task_id: int | None
    goal: str
    phase: PipelinePhase = PipelinePhase.INTAKE
    researcher_output: str = ""
    analyst_output: str = ""
    reviewer_output: str = ""
    session_id: str | None = None
    # Сесія чату користувача (не робоча сесія стадій): фінальна відповідь
    # персиститься сюди, щоб follow-up запити мали контекст pipeline
    chat_session_id: str | None = None
    # PTY-термінал вкладки, з якої запущено pipeline: туди дублюються
    # exec-команди агентів (echo з sandbox/worktree).
    terminal_id: str | None = None
    pending_hitl: dict[str, Any] | None = None
    state: str = "running"
    blocked_role: AgentRole | None = None
    blocked_message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "pipeline_id": self.pipeline_id,
            "task_id": self.task_id,
            "goal": self.goal,
            "phase": self.phase.value,
            "researcher_output": self.researcher_output,
            "analyst_output": self.analyst_output,
            "reviewer_output": self.reviewer_output,
            "session_id": self.session_id,
            "chat_session_id": self.chat_session_id,
            "terminal_id": self.terminal_id,
            "pending_hitl": self.pending_hitl,
            "state": self.state,
            "blocked_role": self.blocked_role.value if self.blocked_role else None,
            "blocked_message": self.blocked_message,
        }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class PipelineStore:
    def save(self, ctx: PipelineContext) -> None:
        with session_store._conn() as con:
            existing = con.execute(
                "SELECT created_at FROM pipeline_runs WHERE pipeline_id = ?",
                (ctx.pipeline_id,),
            ).fetchone()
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
                    ctx.pipeline_id,
                    ctx.task_id,
                    ctx.goal,
                    ctx.phase.value,
                    json.dumps(ctx.to_dict()),
                    ctx.state,
                    created,
                    _now(),
                ),
            )

    def list_active(self, limit: int = 20) -> list[PipelineContext]:
        """Запущені simple-pipeline (running / awaiting_hitl)."""
        with session_store._conn() as con:
            rows = con.execute(
                """
                SELECT context_json FROM pipeline_runs
                WHERE state IN ('running', 'awaiting_hitl')
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        out: list[PipelineContext] = []
        for row in rows:
            data = json.loads(row["context_json"])
            if data.get("mode") == "research":
                continue
            blocked = data.get("blocked_role")
            try:
                phase = PipelinePhase(data.get("phase", "intake"))
                blocked_role = AgentRole(blocked) if blocked else None
            except ValueError:
                continue
            out.append(
                PipelineContext(
                    pipeline_id=data["pipeline_id"],
                    task_id=data.get("task_id"),
                    goal=data["goal"],
                    phase=phase,
                    researcher_output=data.get("researcher_output", ""),
                    analyst_output=data.get("analyst_output", ""),
                    reviewer_output=data.get("reviewer_output", ""),
                    session_id=data.get("session_id"),
                    chat_session_id=data.get("chat_session_id"),
                    terminal_id=data.get("terminal_id"),
                    pending_hitl=data.get("pending_hitl"),
                    state=data.get("state", "running"),
                    blocked_role=blocked_role,
                    blocked_message=data.get("blocked_message", ""),
                )
            )
        return out

    def load(self, pipeline_id: str) -> PipelineContext | None:
        with session_store._conn() as con:
            row = con.execute(
                "SELECT context_json FROM pipeline_runs WHERE pipeline_id = ?",
                (pipeline_id,),
            ).fetchone()
        if not row:
            return None
        data = json.loads(row["context_json"])
        blocked = data.get("blocked_role")
        try:
            phase = PipelinePhase(data.get("phase", "intake"))
            blocked_role = AgentRole(blocked) if blocked else None
        except ValueError:
            # Запис старого пайплайна (scout/builder) — несумісний з новим флоу.
            return None
        return PipelineContext(
            pipeline_id=data["pipeline_id"],
            task_id=data.get("task_id"),
            goal=data["goal"],
            phase=phase,
            researcher_output=data.get("researcher_output", ""),
            analyst_output=data.get("analyst_output", ""),
            reviewer_output=data.get("reviewer_output", ""),
            session_id=data.get("session_id"),
            chat_session_id=data.get("chat_session_id"),
            terminal_id=data.get("terminal_id"),
            pending_hitl=data.get("pending_hitl"),
            state=data.get("state", "running"),
            blocked_role=blocked_role,
            blocked_message=data.get("blocked_message", ""),
        )


pipeline_store = PipelineStore()
_active: dict[str, PipelineContext] = {}


def _researcher_message(ctx: PipelineContext) -> str:
    task = f"Задача #{ctx.task_id}: " if ctx.task_id is not None else ""
    return (
        f"{task}{ctx.goal}\n"
        "Збери всю релевантну інформацію: memory-нотатки, kanban, файли workspace, "
        "команди в терміналі, інтернет (web_search/fetch_url); за потреби напиши й запусти "
        "допоміжний скрипт для збору даних. "
        "Зафіксуй знахідки нотаткою в memory та видай структурований дамп даних із джерелами."
    )


def _analyst_message(ctx: PipelineContext) -> str:
    return (
        f"Проаналізуй зібрані дані за запитом: {ctx.goal}\n\n"
        f"Дані Дослідника:\n{ctx.researcher_output}\n\n"
        "Верифікуй факти, структуруй за темами, зроби обґрунтовані висновки "
        "(кожен — з підставою). Якщо Дослідник не зміг здобути критичні дані — "
        "дозбери їх сам (web_search, run_command, допоміжні скрипти). "
        "Збережи аналіз нотаткою в memory і видай повний аналітичний звіт."
    )


def _reviewer_message(ctx: PipelineContext) -> str:
    return (
        f"Запит: {ctx.goal}\n\n"
        f"Дані Дослідника:\n{ctx.researcher_output}\n\n"
        f"Звіт Аналітика:\n{ctx.analyst_output}\n\n"
        "Перевір звіт Аналітика на відповідність даним, виправ неточності та сформуй "
        "фінальну відповідь у найкращій подачі (якщо в запиті задано формат — дотримуйся його). "
        "Якщо є kanban-задача — update_task_status → done."
    )


def _persist_final_reply(ctx: PipelineContext) -> None:
    """Фінальна відповідь Reviewer — у сесію чату (контекст для follow-up)."""
    if ctx.chat_session_id and ctx.reviewer_output:
        session_store.append_message(
            ctx.chat_session_id, "assistant", f"[Reviewer] {ctx.reviewer_output}"
        )


class PipelineStateMachine:
    def create(
        self,
        *,
        task_id: int | None,
        goal: str,
        chat_session_id: str | None = None,
        terminal_id: str | None = None,
    ) -> PipelineContext:
        """Create and persist a pipeline context without running it."""
        pid = str(uuid.uuid4())
        ctx = PipelineContext(
            pipeline_id=pid,
            task_id=task_id,
            goal=goal,
            chat_session_id=chat_session_id,
            terminal_id=terminal_id,
        )
        _active[pid] = ctx
        pipeline_store.save(ctx)
        log_event("pipeline_start", pipeline_id=pid, task_id=task_id)
        return ctx

    async def start(
        self,
        host,
        *,
        task_id: int | None,
        goal: str,
        client_id: str = "default",
    ) -> PipelineContext:
        ctx = self.create(task_id=task_id, goal=goal)
        return await self.advance(host, ctx, client_id=client_id)

    async def advance(
        self,
        host,
        ctx: PipelineContext,
        *,
        client_id: str = "default",
        hitl_action_id: str | None = None,
    ) -> PipelineContext:
        if ctx.state in ("cancelled", "failed", "done"):
            return ctx

        if ctx.phase == PipelinePhase.HITL and hitl_action_id and ctx.blocked_role:
            is_final = ctx.blocked_role == AgentRole.REVIEWER
            result = await run_agent_loop(
                host=host,
                role=ctx.blocked_role,
                message=ctx.blocked_message,
                session_id=ctx.session_id,
                client_id=client_id,
                hitl_action_id=hitl_action_id,
                terminal_id=ctx.terminal_id,
                language_mode="final" if is_final else "intermediate",
                language_source=ctx.goal if is_final else None,
            )
            ctx.session_id = result.session_id
            ctx.pending_hitl = None
            ctx.state = "running"
            if result.pending_hitl:
                ctx.pending_hitl = result.pending_hitl
                ctx.state = "awaiting_hitl"
                pipeline_store.save(ctx)
                return ctx
            if ctx.blocked_role == AgentRole.RESEARCHER:
                ctx.researcher_output = result.reply
                ctx.phase = PipelinePhase.ANALYST
            elif ctx.blocked_role == AgentRole.ANALYST:
                ctx.analyst_output = result.reply
                ctx.phase = PipelinePhase.REVIEWER
            elif ctx.blocked_role == AgentRole.REVIEWER:
                ctx.reviewer_output = result.reply
                ctx.phase = PipelinePhase.DONE
                ctx.state = "done"
            ctx.blocked_role = None
            ctx.blocked_message = ""
            if ctx.phase == PipelinePhase.DONE:
                _persist_final_reply(ctx)
                pipeline_store.save(ctx)
                return ctx

        while ctx.state == "running" and ctx.phase not in (
            PipelinePhase.DONE,
            PipelinePhase.HITL,
            PipelinePhase.CANCELLED,
            PipelinePhase.FAILED,
        ):
            if ctx.phase in (PipelinePhase.INTAKE, PipelinePhase.RESEARCHER):
                ctx.phase = PipelinePhase.RESEARCHER
                result = await run_agent_loop(
                    host=host,
                    role=AgentRole.RESEARCHER,
                    message=_researcher_message(ctx),
                    session_id=ctx.session_id,
                    client_id=client_id,
                    terminal_id=ctx.terminal_id,
                    language_mode="intermediate",
                )
                ctx.session_id = result.session_id
                if result.pending_hitl:
                    ctx.pending_hitl = result.pending_hitl
                    ctx.phase = PipelinePhase.HITL
                    ctx.state = "awaiting_hitl"
                    ctx.blocked_role = AgentRole.RESEARCHER
                    ctx.blocked_message = _researcher_message(ctx)
                    break
                ctx.researcher_output = result.reply
                ctx.phase = PipelinePhase.ANALYST
                continue

            if ctx.phase == PipelinePhase.ANALYST:
                result = await run_agent_loop(
                    host=host,
                    role=AgentRole.ANALYST,
                    message=_analyst_message(ctx),
                    session_id=ctx.session_id,
                    client_id=client_id,
                    terminal_id=ctx.terminal_id,
                    language_mode="intermediate",
                )
                ctx.session_id = result.session_id
                if result.pending_hitl:
                    ctx.pending_hitl = result.pending_hitl
                    ctx.phase = PipelinePhase.HITL
                    ctx.state = "awaiting_hitl"
                    ctx.blocked_role = AgentRole.ANALYST
                    ctx.blocked_message = _analyst_message(ctx)
                    break
                ctx.analyst_output = result.reply
                ctx.phase = PipelinePhase.REVIEWER
                continue

            if ctx.phase == PipelinePhase.REVIEWER:
                # Reviewer формує фінальну відповідь: мова визначається з
                # оригінального запиту (goal), а не з англомовних звітів фаз.
                result = await run_agent_loop(
                    host=host,
                    role=AgentRole.REVIEWER,
                    message=_reviewer_message(ctx),
                    session_id=ctx.session_id,
                    client_id=client_id,
                    terminal_id=ctx.terminal_id,
                    language_mode="final",
                    language_source=ctx.goal,
                )
                ctx.session_id = result.session_id
                if result.pending_hitl:
                    ctx.pending_hitl = result.pending_hitl
                    ctx.phase = PipelinePhase.HITL
                    ctx.state = "awaiting_hitl"
                    ctx.blocked_role = AgentRole.REVIEWER
                    ctx.blocked_message = _reviewer_message(ctx)
                    break
                ctx.reviewer_output = result.reply
                ctx.phase = PipelinePhase.DONE
                ctx.state = "done"
                _persist_final_reply(ctx)
                break

        pipeline_store.save(ctx)
        _active[ctx.pipeline_id] = ctx
        log_event("pipeline_phase", pipeline_id=ctx.pipeline_id, phase=ctx.phase.value, state=ctx.state)
        return ctx

    def list_active_runs(self, limit: int = 20) -> list[PipelineContext]:
        seen: set[str] = set()
        runs: list[PipelineContext] = []
        for ctx in _active.values():
            if ctx.state in ("running", "awaiting_hitl"):
                runs.append(ctx)
                seen.add(ctx.pipeline_id)
        for ctx in pipeline_store.list_active(limit=limit):
            if ctx.pipeline_id not in seen:
                runs.append(ctx)
        return runs

    def get(self, pipeline_id: str) -> PipelineContext | None:
        if pipeline_id in _active:
            return _active[pipeline_id]
        loaded = pipeline_store.load(pipeline_id)
        if loaded:
            _active[pipeline_id] = loaded
        return loaded

    def cancel(self, pipeline_id: str) -> PipelineContext | None:
        ctx = self.get(pipeline_id)
        if not ctx:
            return None
        ctx.state = "cancelled"
        ctx.phase = PipelinePhase.CANCELLED
        pipeline_store.save(ctx)
        return ctx


pipeline_sm = PipelineStateMachine()
