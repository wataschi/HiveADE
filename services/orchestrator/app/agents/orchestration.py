"""Orchestration tools callable from agent chat (pipeline + memory guardian)."""
from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

from app.config import settings

ORCHESTRATION_TOOLS = frozenset(
    {
        "start_pipeline",
        "get_pipeline_status",
        "cancel_pipeline",
        "run_memory_guardian",
        "start_memory_guardian",
        "stop_memory_guardian",
        "get_memory_guardian_status",
    }
)

ORCHESTRATION_OPENAI_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "start_pipeline",
            "description": (
                "Запустити research pipeline у фоні (mode=research). "
                "Повертає pipeline_id для get_pipeline_status."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "goal": {"type": "string", "description": "Опис задачі / мета pipeline"},
                    "task_id": {
                        "type": "integer",
                        "description": "Опційний id kanban-задачі для привʼязки",
                    },
                    "mode": {
                        "type": "string",
                        "enum": ["research"],
                        "description": "research — глибоке ітеративне дослідження",
                    },
                },
                "required": ["goal"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_pipeline_status",
            "description": "Статус pipeline: phase, state, convergence, progress_log.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pipeline_id": {"type": "string"},
                },
                "required": ["pipeline_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_pipeline",
            "description": "Скасувати запущений pipeline.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pipeline_id": {"type": "string"},
                },
                "required": ["pipeline_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_memory_guardian",
            "description": (
                "Один проход Memory Guardian: метадані, slug rename, wikilinks, dedup, AI-злиття. "
                "dry_run=true — план змін без запису. approve_merge=true — застосувати HITL merge."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "full": {
                        "type": "boolean",
                        "description": "true (default) — повний проход + graph reindex.",
                    },
                    "force": {
                        "type": "boolean",
                        "description": "true — ігнорувати cooldown після змін агента.",
                    },
                    "dry_run": {
                        "type": "boolean",
                        "description": "true — лише dry_run_plan без змін на диску.",
                    },
                    "approve_merge": {
                        "type": "boolean",
                        "description": "true — застосувати research/HITL semantic merge.",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "start_memory_guardian",
            "description": "Запустити фоновий цикл Guardian (періодична перевірка Memory).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "stop_memory_guardian",
            "description": (
                "Зупинити фоновий цикл Guardian і скасувати поточний проход (якщо виконується)."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_memory_guardian_status",
            "description": "Статус Guardian: фоновий цикл, поточний проход, останній звіт.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]


def merge_openai_tools(mcp_tools: list[dict[str, Any]], allowed: frozenset[str]) -> list[dict[str, Any]]:
    from app.qa.browser_tools import BROWSER_OPENAI_TOOLS

    out = list(mcp_tools)
    for spec in ORCHESTRATION_OPENAI_TOOLS:
        name = spec["function"]["name"]
        if name in allowed:
            out.append(spec)
    for spec in BROWSER_OPENAI_TOOLS:
        name = spec["function"]["name"]
        if name in allowed:
            out.append(spec)
    return out


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _kanban_conn() -> sqlite3.Connection:
    con = sqlite3.connect(settings.kanban_db)
    con.row_factory = sqlite3.Row
    return con


def _get_kanban_task(task_id: int) -> dict[str, Any]:
    with _kanban_conn() as con:
        row = con.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if not row:
        raise ValueError(f"task #{task_id} not found")
    return dict(row)


async def _memory_context(host, query: str) -> str:
    from app.agents.memory_context import fetch_memory_context

    block = await fetch_memory_context(host, query, exclude_skills=False)
    return f"\n\n{block}" if block else ""


async def launch_pipeline(
    host,
    *,
    goal: str,
    task_id: int | None = None,
    client_id: str = "default",
    update_kanban: bool = False,
    mode: str = "research",
    terminal_id: str | None = None,
    chat_session_id: str | None = None,
) -> dict[str, Any]:
    from app.pipeline.research.state_machine import research_sm

    if mode != "research":
        mode = "research"
    sm = research_sm
    ctx = sm.create(
        task_id=task_id,
        goal=goal,
        terminal_id=terminal_id,
        chat_session_id=chat_session_id,
    )

    if update_kanban and task_id is not None:
        with _kanban_conn() as con:
            con.execute(
                "UPDATE tasks SET column = 'in_progress', updated_at = ? WHERE id = ?",
                (_now(), task_id),
            )

    async def _run() -> None:
        try:
            result = await sm.advance(host, ctx, client_id=client_id)
            if update_kanban and task_id is not None:
                final_col = "in_review" if result.state in ("done", "awaiting_hitl") else "in_review"
                with _kanban_conn() as con:
                    con.execute(
                        "UPDATE tasks SET column = ?, updated_at = ? WHERE id = ?",
                        (final_col, _now(), task_id),
                    )
        except Exception:
            ctx.state = "failed"
            sm.get(ctx.pipeline_id)

    asyncio.create_task(_run())
    return {
        "pipeline_id": ctx.pipeline_id,
        "task_id": task_id,
        "phase": ctx.phase.value,
        "state": ctx.state,
        "goal": goal,
        "mode": mode,
    }


async def launch_kanban_task(host, task_id: int, client_id: str = "default") -> dict[str, Any]:
    task = _get_kanban_task(task_id)
    goal = task["title"]
    if task.get("description"):
        goal += f"\n\n{task['description']}"
    goal += await _memory_context(host, task["title"])
    return await launch_pipeline(
        host,
        goal=goal,
        task_id=task_id,
        client_id=client_id,
        update_kanban=True,
    )


async def execute_orchestration_tool(
    host,
    tool_name: str,
    args: dict[str, Any],
    *,
    client_id: str = "default",
    terminal_id: str | None = None,
    session_id: str | None = None,
) -> str:
    from app.pipeline.research.state_machine import research_sm

    if tool_name == "start_pipeline":
        goal = str(args.get("goal", "")).strip()
        if not goal:
            return "ERROR: goal is required"
        task_id = args.get("task_id")
        tid = int(task_id) if task_id is not None else None
        mode = str(args.get("mode", "research"))
        if mode != "research":
            mode = "research"
        result = await launch_pipeline(
            host,
            goal=goal,
            task_id=tid,
            client_id=client_id,
            mode=mode,
            terminal_id=terminal_id,
            chat_session_id=session_id,
        )
        return json.dumps(result, ensure_ascii=False)

    if tool_name == "get_pipeline_status":
        pipeline_id = str(args.get("pipeline_id", "")).strip()
        if not pipeline_id:
            return "ERROR: pipeline_id is required"
        run = research_sm.get(pipeline_id)
        if run:
            return json.dumps(run.status_dict(), ensure_ascii=False)
        return f"ERROR: pipeline not found: {pipeline_id}"

    if tool_name == "cancel_pipeline":
        pipeline_id = str(args.get("pipeline_id", "")).strip()
        if not pipeline_id:
            return "ERROR: pipeline_id is required"
        run = research_sm.get(pipeline_id)
        if run:
            from app.agents import cancel as cancel_flags

            cancelled = research_sm.request_cancel(pipeline_id)
            if cancelled and cancelled.internal_session_id:
                cancel_flags.request_cancel(cancelled.internal_session_id)
            if host and not research_sm.is_advance_running(pipeline_id):

                async def _finalize() -> None:
                    await research_sm.finalize_cancelled(host, pipeline_id)

                asyncio.create_task(_finalize())
            return json.dumps(cancelled.status_dict(), ensure_ascii=False)
        return f"ERROR: pipeline not found: {pipeline_id}"

    if tool_name == "run_memory_guardian":
        from app.memory.guardian import guardian_report_dict, run_guardian_pass

        full = args.get("full", True)
        if full is None:
            full = True
        full = bool(full)
        force = bool(args.get("force", False))
        dry_run = bool(args.get("dry_run", False))
        approve_merge = bool(args.get("approve_merge", False))
        report = await asyncio.to_thread(
            run_guardian_pass,
            full=full,
            force=force,
            dry_run=dry_run,
            approve_merge=approve_merge,
        )
        data = guardian_report_dict(report)
        if data.get("errors"):
            data["hint"] = (
                "Перевір list_notes + get_note(note_ids). "
                "Якщо body порожній — update_note з повною структурою або rename_note після title."
            )
        return json.dumps(data, ensure_ascii=False)

    if tool_name == "start_memory_guardian":
        from app.memory.guardian import guardian_runtime_status, start_memory_guardian

        start_memory_guardian()
        return json.dumps(guardian_runtime_status(), ensure_ascii=False)

    if tool_name == "stop_memory_guardian":
        from app.memory.guardian import guardian_runtime_status, stop_memory_guardian

        await stop_memory_guardian(cancel_pass=True)
        return json.dumps(guardian_runtime_status(), ensure_ascii=False)

    if tool_name == "get_memory_guardian_status":
        from app.memory.guardian import guardian_runtime_status

        return json.dumps(guardian_runtime_status(), ensure_ascii=False)

    if tool_name in ("start_dev_pipeline", "get_dev_pipeline_status", "cancel_dev_pipeline"):
        return (
            "ERROR: dev pipeline removed. Use run_script / write_file for scripts, "
            "or chat task mode 'action' / 'aggregate' for structured work."
        )

    return f"ERROR: unknown orchestration tool: {tool_name}"
