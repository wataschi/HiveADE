"""QA pipeline — single-turn answer with memory prefetch and light verification."""
from __future__ import annotations

from typing import Any, Awaitable, Callable

from app.agents.loop import run_agent_loop
from app.agents.memory_context import fetch_memory_context
from app.agents.router import AgentRole
from app.chat.metrics import QualityReport, confidence_label
from app.chat.router import TaskMode, is_pure_question
from app.chat.verification import apply_quality_gate, verify_facts_light
from app.config import settings


async def _prefetch_kanban(host) -> str:
    try:
        board = await host.call_tool("list_board", {})
        if board and not board.startswith("ERROR"):
            return f"[kanban-context]\n{board[:2000]}"
    except Exception:
        pass
    return ""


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
    async def emit(event_type: str, **data: Any) -> None:
        if on_event:
            await on_event({"type": event_type, **data})

    extra: list[str] = []
    memory_block = await fetch_memory_context(
        host, message, exclude_skills=True, session_id=session_id, policy="qa"
    )
    if memory_block:
        extra.append(memory_block)
    kanban_block = await _prefetch_kanban(host)
    if kanban_block:
        extra.append(kanban_block)

    pure = is_pure_question(message)
    suffix = (
        "\n\n[system: QA mode — коротке інформаційне питання.\n"
        "1) search_notes/get_note; за потреби web_search (≤2 раунди tools).\n"
        "2) ОБОВʼЯЗКОВО дай фінальну текстову відповідь користувачу — без tool calls у останній ітерації.\n"
        "3) Коротко, без довгого reasoning.]"
    )
    if extra:
        suffix = "\n\n".join(extra) + suffix

    max_iter = settings.qa_max_tool_rounds + 2 if pure else settings.qa_max_tool_rounds + 4

    result = await run_agent_loop(
        host=host,
        role=role,
        message=message + suffix,
        session_id=session_id,
        client_id=client_id,
        terminal_id=terminal_id,
        use_tools=True,
        allow_reasoning=False,
        interactive_mode=True,
        max_iterations_override=max_iter,
        on_event=on_event,
    )

    reply = result.reply or ""
    if reply == "Max agent iterations reached." and result.tools_used:
        reply = (
            f"Не вдалося сформувати відповідь за {max_iter} ітерацій. "
            f"Використано: {', '.join(result.tools_used[:8])}. "
            "Для багатокрокових задач оберіть режим **Авто**."
        )
    tools_used = list(result.tools_used)
    web_used = "web_search" in tools_used or "fetch_url" in tools_used
    confidence = 0.75

    if web_used:
        sources: list[str] = []
        for t in tools_used:
            if t in ("web_search", "fetch_url"):
                sources.append(t)
        reply, confidence = await verify_facts_light(
            host, draft_reply=reply, sources=sources, client_id=client_id
        )

    note_ids = [t for t in tools_used if t.endswith(".md")]
    metrics = apply_quality_gate(
        QualityReport(
            confidence=confidence,
            sources_count=len(tools_used),
            source_note_ids=note_ids,
            iterations=1,
            task_mode=TaskMode.QA.value,
        ),
        draft_confidence=confidence,
    )
    await emit("quality_metrics", metrics=metrics.to_dict())
    summary = metrics.markdown_summary()
    if summary and summary not in reply:
        reply = f"{reply.rstrip()}\n\n---\n{summary}"
    return reply, metrics, tools_used, result.session_id
