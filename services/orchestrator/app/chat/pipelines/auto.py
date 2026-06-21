"""Auto pipeline — dynamic plan + batched tool execution with checkpoint replan."""
from __future__ import annotations

from typing import Any, Awaitable, Callable

from app.agents.intent import allow_reasoning_for_mode, classify_intent
from app.agents.loop import AgentRunResult, run_agent_loop
from app.agents.memory_context import fetch_memory_context
from app.agents.router import AgentRole
from app.chat.metrics import QualityReport, confidence_label
from app.chat.router import TaskMode
from app.config import settings

_AUTO_PLAN_SUFFIX = (
    "\n\n[system: AUTO — автономне виконання до результату (до {max_steps} LLM-кроків).\n"
    "1) У першій відповіді з tools — ## План (≤15 пунктів): джерела, дії, очікуваний результат.\n"
    "2) Виконуй план крок за кроком: read → analyze → apply changes (run_script, update_note, patch_file, create_task).\n"
    "3) Короткі задачі — заверши за кілька кроків; довгі — план може розгортатись до {max_steps} пунктів.\n"
    "4) Кожні ~{checkpoint} кроків оркестратор попросить ## Summary + оновлений ## План — продовжуй одразу tools.\n"
    "5) Фінальна відповідь: що зроблено, вимірюваний результат, блокери якщо лишились.]"
)

_AUTO_CHECKPOINT_SUFFIX = (
    "\n\n[system: AUTO CHECKPOINT — виконано {used}/{max_steps} кроків (фаза {phase}).\n"
    "У **цій** відповіді (перед наступними tools):\n"
    "1) ## Summary — ≤6 пунктів: зроблено, поточний стан, блокери.\n"
    "2) ## План (оновлений) — ✅ виконане, ⏳ наступні (вікно ≤15; загальний план до {max_steps}).\n"
    "3) Одразу продовж виклики tools для ⏳ пунктів — не зупиняйся лише на summary.]"
)

_STOP_PREFIXES = ("[зупинено", "[blocked:", "[output blocked:")


def _should_stop(result: AgentRunResult) -> bool:
    if result.pending_hitl:
        return True
    reply = (result.reply or "").strip()
    return any(reply.lower().startswith(p) for p in _STOP_PREFIXES)


def _wrap_on_event(
    on_event: Callable[[dict[str, Any]], Awaitable[None]] | None,
    *,
    step_offset: int,
    phase: int,
    max_steps: int,
) -> Callable[[dict[str, Any]], Awaitable[None]] | None:
    if not on_event:
        return None

    async def wrapped(event: dict[str, Any]) -> None:
        ev = dict(event)
        if ev.get("type") == "status" and isinstance(ev.get("iteration"), int):
            ev["iteration"] = step_offset + ev["iteration"]
        if ev.get("type") == "status":
            ev.setdefault("phase", phase)
            ev.setdefault("max_steps", max_steps)
        await on_event(ev)

    return wrapped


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

    max_steps = max(1, settings.auto_max_steps)
    checkpoint = max(1, settings.auto_checkpoint_interval)

    extra: list[str] = []
    memory_block = await fetch_memory_context(
        host, message, exclude_skills=True, session_id=session_id, policy="auto"
    )
    if memory_block:
        extra.append(memory_block)
    kanban_block = await _prefetch_kanban(host)
    if kanban_block:
        extra.append(kanban_block)

    plan_suffix = _AUTO_PLAN_SUFFIX.format(max_steps=max_steps, checkpoint=checkpoint)
    suffix = plan_suffix
    if extra:
        suffix = "\n\n".join(extra) + suffix

    chat_mode = classify_intent(message)
    allow_reasoning = allow_reasoning_for_mode(chat_mode)

    sid = session_id
    phase = 0
    total_used = 0
    all_tools: list[str] = []
    reply = ""
    result: AgentRunResult | None = None
    from app.agents import cancel as cancel_flags

    await emit("plan_cleared")

    while total_used < max_steps:
        if sid and cancel_flags.is_cancelled(sid):
            reply = "[зупинено користувачем]"
            break

        phase += 1
        batch = min(checkpoint, max_steps - total_used)

        if phase == 1:
            await emit("status", state="planning", iteration=1, phase=phase, max_steps=max_steps)
            loop_message = message + suffix
        else:
            await emit(
                "checkpoint",
                phase=phase,
                steps_done=total_used,
                max_steps=max_steps,
            )
            await emit(
                "status",
                state="checkpoint",
                iteration=total_used + 1,
                phase=phase,
                max_steps=max_steps,
            )
            loop_message = _AUTO_CHECKPOINT_SUFFIX.format(
                used=total_used,
                max_steps=max_steps,
                phase=phase,
            )

        result = await run_agent_loop(
            host=host,
            role=role,
            message=loop_message,
            session_id=sid,
            client_id=client_id,
            terminal_id=terminal_id,
            use_tools=True,
            allow_reasoning=allow_reasoning,
            interactive_mode=True,
            max_iterations_override=batch,
            on_event=_wrap_on_event(
                on_event,
                step_offset=total_used,
                phase=phase,
                max_steps=max_steps,
            ),
        )
        sid = result.session_id or sid
        all_tools.extend(result.tools_used)
        total_used += result.iterations_used
        if result.reply:
            reply = result.reply

        if _should_stop(result):
            break
        if not result.exhausted_batch:
            break

    iterations = max(1, total_used)
    confidence = 0.85 if all_tools else 0.55
    if total_used >= max_steps and result and result.exhausted_batch:
        confidence = 0.7
    metrics = QualityReport(
        confidence=confidence,
        confidence_label=confidence_label(confidence),
        sources_count=len(all_tools),
        iterations=iterations,
        task_mode=TaskMode.AUTO.value,
    )
    await emit("quality_metrics", metrics=metrics.to_dict())
    return reply, metrics, all_tools, sid
