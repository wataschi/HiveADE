"""Action pipeline — files, scripts, kanban via simplified agent loop."""
from __future__ import annotations

from typing import Any, Awaitable, Callable

from app.agents.intent import ChatMode, allow_reasoning_for_mode, classify_intent
from app.agents.loop import run_agent_loop
from app.agents.router import AgentRole
from app.chat.metrics import QualityReport, confidence_label
from app.chat.router import TaskMode


async def run(
    host,
    *,
    message: str,
    session_id: str | None,
    client_id: str = "default",
    terminal_id: str | None = None,
    role: str = AgentRole.OPERATOR.value,
    on_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
) -> tuple[str, QualityReport, list[str], str | None]:
    chat_mode = classify_intent(message)
    result = await run_agent_loop(
        host=host,
        role=role,
        message=message,
        session_id=session_id,
        client_id=client_id,
        terminal_id=terminal_id,
        use_tools=True,
        allow_reasoning=allow_reasoning_for_mode(chat_mode),
        interactive_mode=True,
        on_event=on_event,
    )
    confidence = 0.8 if result.tools_used else 0.65
    metrics = QualityReport(
        confidence=confidence,
        confidence_label=confidence_label(confidence),
        sources_count=len(result.tools_used),
        iterations=1,
        task_mode=TaskMode.ACTION.value,
    )
    if on_event:
        await on_event("quality_metrics", metrics=metrics.to_dict())
    return result.reply or "", metrics, list(result.tools_used), result.session_id
