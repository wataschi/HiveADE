"""Unified chat entry — routes messages to the appropriate pipeline."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from app.chat.metrics import QualityReport
from app.chat.pipelines import action, aggregate, auto, qa, research
from app.chat.router import ResolvedTaskMode, TaskMode, is_pure_question, resolve_task_mode
from app.chat.router import TaskMode as TM


@dataclass
class ChatOrchestratorResult:
    reply: str
    tools_used: list[str] = field(default_factory=list)
    pending_hitl: dict[str, Any] | None = None
    session_id: str | None = None
    task_mode: str = TaskMode.AUTO.value
    quality: QualityReport | None = None
    pipeline_id: str | None = None


def _ui_auto_mode(task_mode: TaskMode | str) -> bool:
    if isinstance(task_mode, str):
        try:
            task_mode = TaskMode(task_mode)
        except ValueError:
            return True
    return task_mode is TM.AUTO


async def run_chat_orchestrator(
    host,
    *,
    message: str,
    session_id: str | None = None,
    client_id: str = "default",
    role: str = "operator",
    terminal_id: str | None = None,
    task_mode: TaskMode | str = TaskMode.AUTO,
    images: list[str] | None = None,
    hitl_action_id: str | None = None,
    use_tools: bool = True,
    on_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
) -> ChatOrchestratorResult:
    async def emit(event_type: str, **data: Any) -> None:
        if on_event:
            await on_event({"type": event_type, **data})

    ui_auto = _ui_auto_mode(task_mode)

    if hitl_action_id:
        from app.agents.loop import run_agent_loop

        result = await run_agent_loop(
            host=host,
            role=role,
            message=message,
            session_id=session_id,
            client_id=client_id,
            hitl_action_id=hitl_action_id,
            terminal_id=terminal_id,
            images=images,
            use_tools=use_tools,
            interactive_mode=True,
            on_event=on_event,
        )
        return ChatOrchestratorResult(
            reply=result.reply,
            tools_used=result.tools_used,
            pending_hitl=result.pending_hitl,
            session_id=result.session_id,
            task_mode=TaskMode.AUTO.value if ui_auto else TaskMode.ACTION.value,
        )

    if images:
        reply, metrics, tools_used, sid = await auto.run(
            host,
            message=message,
            session_id=session_id,
            client_id=client_id,
            terminal_id=terminal_id,
            role=role,
            on_event=on_event,
        )
        return ChatOrchestratorResult(
            reply=reply,
            tools_used=tools_used,
            session_id=sid,
            task_mode=TaskMode.AUTO.value,
            quality=metrics,
        )

    resolved: ResolvedTaskMode = await resolve_task_mode(host, message, task_mode)
    mode = resolved.mode

    # UI «Авто»: за замовчуванням plan + execute; лише явні research/aggregate/коротке Q&A — окремо
    if ui_auto:
        if mode is TM.RESEARCH:
            pipeline_mode = TM.RESEARCH
        elif mode is TM.AGGREGATE:
            pipeline_mode = TM.AGGREGATE
        elif mode is TM.QA and is_pure_question(message):
            pipeline_mode = TM.QA
        else:
            pipeline_mode = TM.AUTO
    else:
        pipeline_mode = mode

    # Execute-задачі не можуть бути в QA — навіть при ручному виборі Q&A
    if pipeline_mode is TM.QA and not is_pure_question(message):
        pipeline_mode = TM.AUTO

    await emit(
        "mode_selected",
        mode=pipeline_mode.value,
        confidence=resolved.confidence,
        reasoning=resolved.reasoning,
        classified_as=mode.value,
    )

    if not use_tools and pipeline_mode not in (TM.RESEARCH, TM.AUTO):
        pipeline_mode = TM.QA

    common = dict(
        host=host,
        message=message,
        session_id=session_id,
        client_id=client_id,
        terminal_id=terminal_id,
        on_event=on_event,
    )

    if pipeline_mode is TM.RESEARCH:
        reply, metrics, tools_used, sid, pipeline_id = await research.run(**common)
    elif pipeline_mode is TM.AGGREGATE:
        reply, metrics, tools_used, sid = await aggregate.run(**common)
        pipeline_id = None
    elif pipeline_mode is TM.QA:
        reply, metrics, tools_used, sid = await qa.run(**common, role=role)
        pipeline_id = None
    elif pipeline_mode is TM.AUTO:
        reply, metrics, tools_used, sid = await auto.run(**common, role=role)
        pipeline_id = None
    else:
        reply, metrics, tools_used, sid = await action.run(**common, role=role)
        pipeline_id = None

    return ChatOrchestratorResult(
        reply=reply,
        tools_used=tools_used,
        session_id=sid,
        task_mode=pipeline_mode.value,
        quality=metrics,
        pipeline_id=pipeline_id,
    )
