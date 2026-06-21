"""Aggregation pipeline — analyze large input and update memory notes."""
from __future__ import annotations

import re
from typing import Any, Awaitable, Callable

from app.agents.loop import run_agent_loop
from app.agents.router import AgentRole
from app.chat.metrics import QualityReport, confidence_label
from app.chat.router import TaskMode
from app.chat.verification import verify_aggregate_writes
from app.config import settings
from app.memory.chunking import chunk_text

_NOTE_ID_RE = re.compile(r"(?:created|updated|note_id)[:\s]+([\w-]+\.md)", re.I)


async def run(
    host,
    *,
    message: str,
    session_id: str | None,
    client_id: str = "default",
    terminal_id: str | None = None,
    on_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
) -> tuple[str, QualityReport, list[str], str | None]:
    async def emit(event_type: str, **data: Any) -> None:
        if on_event:
            await on_event({"type": event_type, **data})

    raw_chunks = chunk_text(
        message,
        chunk_size=settings.vector_chunk_size,
        overlap=settings.vector_chunk_overlap,
    )[: settings.aggregate_max_chunks]
    chunks = [c.text for c in raw_chunks] or [message[:8000]]

    await emit("pipeline_progress", line=f"Aggregation: {len(chunks)} chunks")

    extract_prompt = (
        "[aggregate EXTRACT] Проаналізуй фрагмент і витягни ключові факти, сутності, "
        "звʼязки. Відповідь — структурований markdown (без tool calls).\n\n"
        f"Fragment 1/{len(chunks)}:\n{chunks[0][:8000]}"
    )
    from app.agents.memory_context import fetch_memory_context

    existing = await fetch_memory_context(
        host, message[:300], exclude_skills=True, session_id=session_id, policy="aggregate"
    )
    if existing:
        extract_prompt = existing + "\n\n" + extract_prompt
    extract_result = await run_agent_loop(
        host=host,
        role=AgentRole.ANALYST,
        message=extract_prompt,
        session_id=session_id,
        client_id=client_id,
        use_tools=False,
        persist_messages=False,
        allow_reasoning=True,
        research_mode=True,
        max_iterations_override=1,
    )
    extracted = extract_result.reply or ""

    approved, score, _feedback = await verify_aggregate_writes(
        host,
        extracted_facts=extracted,
        source_excerpt=chunks[0][:4000],
        client_id=client_id,
    )
    if not approved:
        await emit("pipeline_progress", line="Aggregate verify: re-extracting…")
        extract_result = await run_agent_loop(
            host=host,
            role=AgentRole.ANALYST,
            message=extract_prompt + "\n\n[system: попередня екстракція відхилена — будь точнішим]",
            session_id=session_id,
            client_id=client_id,
            use_tools=False,
            persist_messages=False,
            allow_reasoning=True,
            research_mode=True,
            max_iterations_override=1,
        )
        extracted = extract_result.reply or ""

    plan_message = (
        "[aggregate PLAN+EXECUTE] На основі extracted facts заплануй і виконай оновлення Memory:\n"
        "- search_notes для існуючих тем\n"
        "- create_note для нових або update_note для існуючих\n"
        "- add_link / wikilinks між повʼязаними нотатками\n"
        "У фінальній відповіді переліч note_ids створених/оновлених.\n\n"
        f"Extracted facts:\n{extracted[:12000]}"
    )
    if len(chunks) > 1:
        plan_message += f"\n\n[Додатково {len(chunks)-1} фрагментів у вхідному тексті — узагальни ключове.]"

    exec_result = await run_agent_loop(
        host=host,
        role=AgentRole.OPERATOR,
        message=plan_message,
        session_id=session_id,
        client_id=client_id,
        terminal_id=terminal_id,
        use_tools=True,
        allow_reasoning=True,
        interactive_mode=True,
        max_iterations_override=settings.max_agent_iterations,
        on_event=on_event,
    )

    reply = exec_result.reply or ""
    tools_used = list(extract_result.tools_used) + list(exec_result.tools_used)
    note_ids = list(dict.fromkeys(_NOTE_ID_RE.findall(reply + " ".join(tools_used))))

    try:
        await host.call_tool("create_task", {
            "title": f"Aggregate review: {message[:80]}",
            "description": reply[:500],
            "column": "in_review",
            "priority": "P2",
        })
        tools_used.append("create_task")
    except Exception:
        pass

    metrics = QualityReport(
        confidence=max(score, 0.65),
        confidence_label=confidence_label(max(score, 0.65)),
        sources_count=len(chunks),
        notes_created=[n for n in note_ids if n],
        notes_updated=[],
        iterations=2,
        task_mode=TaskMode.AGGREGATE.value,
    )
    await emit("quality_metrics", metrics=metrics.to_dict())
    summary = metrics.markdown_summary()
    if summary not in reply:
        reply = f"{reply.rstrip()}\n\n---\n{summary}"
    return reply, metrics, tools_used, exec_result.session_id
