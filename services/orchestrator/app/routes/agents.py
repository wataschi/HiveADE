"""Agent chat endpoints (OpenAI-compatible LLM + MCP tools)."""
from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.agents.images import image_file_path
from app.chat.orchestrator import run_chat_orchestrator
from app.agents.router import AgentRole, list_custom_agent_names
from app.chat.router import TaskMode
from app.config import settings
from app.security.hitl import hitl_registry
from app.security.rate_limit import RateLimiter
from app.security.token_budget import token_budget
from app.sessions.store import session_store

router = APIRouter()
_limiter = RateLimiter(settings.rate_limit_requests_per_min)
_stream_subscribers: dict[str, set[asyncio.Queue]] = {}
_running_tasks: dict[str, asyncio.Task] = {}
_running_meta: dict[str, dict[str, Any]] = {}


def _subscribe_stream(session_id: str) -> asyncio.Queue:
    queue: asyncio.Queue = asyncio.Queue()
    _stream_subscribers.setdefault(session_id, set()).add(queue)
    return queue


def _unsubscribe_stream(session_id: str, queue: asyncio.Queue) -> None:
    subs = _stream_subscribers.get(session_id)
    if not subs:
        return
    subs.discard(queue)
    if not subs:
        _stream_subscribers.pop(session_id, None)


async def _broadcast_stream(session_id: str, item: dict[str, Any]) -> None:
    for queue in list(_stream_subscribers.get(session_id, ())):
        await queue.put(item)


def _session_running(session_id: str) -> bool:
    task = _running_tasks.get(session_id)
    return task is not None and not task.done()


class ChatRequest(BaseModel):
    role: str = AgentRole.OPERATOR.value
    message: str
    client_id: str = "default"
    session_id: str | None = None
    hitl_action_id: str | None = None
    use_tools: bool = True
    terminal_id: str | None = None
    images: list[str] = Field(default_factory=list)
    task_mode: str = TaskMode.AUTO.value


class ChatResponse(BaseModel):
    reply: str
    tools_used: list[str] = Field(default_factory=list)
    pending_hitl: dict[str, Any] | None = None
    session_id: str | None = None
    task_mode: str | None = None
    quality: dict[str, Any] | None = None


@router.get("/roles")
async def list_roles():
    builtin = [r.value for r in AgentRole]
    return {"roles": builtin + list_custom_agent_names()}


@router.post("/sessions")
async def create_session(client_id: str = "default", role: str = AgentRole.OPERATOR.value):
    sid = session_store.create_session(client_id, role)
    return {"session_id": sid}


@router.get("/sessions")
async def list_sessions(limit: int = 100):
    return {"sessions": session_store.list_sessions(limit=limit)}


@router.delete("/sessions/{session_id}")
async def delete_session(session_id: str):
    deleted = session_store.delete_session(session_id)
    if not deleted:
        raise HTTPException(404, "session not found")
    token_budget.reset(session_id)
    return {"session_id": session_id, "deleted": True}


@router.get("/sessions/{session_id}/status")
async def session_run_status(session_id: str):
    meta = _running_meta.get(session_id, {})
    return {
        "session_id": session_id,
        "running": _session_running(session_id),
        "activity": meta.get("activity", ""),
        "iteration": meta.get("iteration"),
        "task_mode": meta.get("task_mode"),
        "quality": meta.get("quality"),
    }


@router.get("/sessions/{session_id}/messages")
async def get_session_messages(session_id: str, limit: int = 20):
    messages = session_store.get_messages(session_id, limit=limit)
    for m in messages:
        m["attachments"] = [
            f"/api/agents/uploads/{session_id}/{name}" for name in m.get("attachments", [])
        ]
    return {"session_id": session_id, "messages": messages}


@router.get("/uploads/{session_id}/{filename}")
async def get_upload(session_id: str, filename: str):
    path = image_file_path(session_id, filename)
    if path is None:
        raise HTTPException(404, "image not found")
    return FileResponse(path)


@router.delete("/sessions/{session_id}/messages")
async def clear_session_messages(session_id: str):
    deleted = session_store.clear_messages(session_id)
    token_budget.reset(session_id)
    return {"session_id": session_id, "deleted": deleted}


@router.post("/sessions/{session_id}/cancel")
async def cancel_session_run(session_id: str):
    from app.agents import cancel as cancel_flags

    cancel_flags.request_cancel(session_id)
    return {"session_id": session_id, "cancel_requested": True}


@router.post("/chat", response_model=ChatResponse)
async def chat(body: ChatRequest, request: Request):
    if not _limiter.allow(body.client_id):
        raise HTTPException(429, "rate limit exceeded")

    host = getattr(request.app.state, "mcp", None)
    if not host:
        raise HTTPException(503, "MCP host not ready")

    if body.session_id and not body.hitl_action_id:
        from app.agents import cancel as cancel_flags

        cancel_flags.clear(body.session_id)

    result = await run_chat_orchestrator(
        host=host,
        role=body.role,
        message=body.message,
        session_id=body.session_id,
        client_id=body.client_id,
        hitl_action_id=body.hitl_action_id,
        use_tools=body.use_tools,
        terminal_id=body.terminal_id,
        images=body.images,
        task_mode=body.task_mode,
    )
    return ChatResponse(
        reply=result.reply,
        tools_used=result.tools_used,
        pending_hitl=result.pending_hitl,
        session_id=result.session_id,
        task_mode=result.task_mode,
        quality=result.quality.to_dict() if result.quality else None,
    )


@router.get("/sessions/{session_id}/stream")
async def stream_session(session_id: str, request: Request):
    queue = _subscribe_stream(session_id)

    async def event_generator():
        try:
            if _session_running(session_id):
                yield f"data: {json.dumps({'type': 'status', 'state': 'reconnected'})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield f"data: {json.dumps({'type': 'ping'})}\n\n"
                    continue
                yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                if item.get("type") in ("done", "error"):
                    break
        finally:
            _unsubscribe_stream(session_id, queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/sessions/{session_id}/chat/stream")
async def chat_stream(session_id: str, body: ChatRequest, request: Request):
    if not _limiter.allow(body.client_id):
        raise HTTPException(429, "rate limit exceeded")
    host = getattr(request.app.state, "mcp", None)
    if not host:
        raise HTTPException(503, "MCP host not ready")

    if not _stream_subscribers.get(session_id):
        raise HTTPException(400, "SSE stream not connected")

    existing = _running_tasks.get(session_id)
    if existing is not None and not existing.done():
        raise HTTPException(409, "agent run already in progress")

    _running_meta[session_id] = {"activity": "думає…", "iteration": 1, "task_mode": body.task_mode}

    async def run() -> None:
        from app.agents import cancel as cancel_flags

        cancel_flags.clear(session_id)
        try:
            result = await run_chat_orchestrator(
                host=host,
                role=body.role,
                message=body.message,
                session_id=session_id,
                client_id=body.client_id,
                hitl_action_id=body.hitl_action_id,
                use_tools=body.use_tools,
                terminal_id=body.terminal_id,
                images=body.images,
                task_mode=body.task_mode,
                on_event=on_event,
            )
            await _broadcast_stream(
                session_id,
                {
                    "type": "done",
                    "reply": result.reply,
                    "tools_used": result.tools_used,
                    "pending_hitl": result.pending_hitl,
                    "session_id": result.session_id,
                    "task_mode": result.task_mode,
                    "quality": result.quality.to_dict() if result.quality else None,
                    "pipeline_id": result.pipeline_id,
                },
            )
        except Exception as exc:
            await _broadcast_stream(session_id, {"type": "error", "message": str(exc)})
        finally:
            _running_tasks.pop(session_id, None)
            _running_meta.pop(session_id, None)

    async def on_event(event: dict[str, Any]) -> None:
        if event.get("type") == "mode_selected":
            _running_meta[session_id] = {
                "activity": f"режим: {event.get('mode', '')}",
                "iteration": 1,
                "task_mode": event.get("mode"),
            }
        elif event.get("type") == "status":
            mode = event.get("chat_mode") or _running_meta.get(session_id, {}).get("task_mode")
            mode_label = f"{mode} · " if mode else ""
            if event.get("state") == "llm_retry":
                delay = event.get("delay_seconds", "")
                delay_s = f" · {delay}s" if delay else ""
                _running_meta[session_id] = {
                    "activity": (
                        f"{mode_label}повтор LLM · спроба "
                        f"{event.get('attempt')}/{event.get('max_attempts')}{delay_s}"
                    ),
                    "iteration": event.get("iteration"),
                    "task_mode": mode,
                }
            else:
                _running_meta[session_id] = {
                    "activity": f"{mode_label}думає… · крок {event.get('iteration', 1)}",
                    "iteration": event.get("iteration"),
                    "task_mode": mode,
                }
        elif event.get("type") == "pipeline_progress":
            _running_meta[session_id] = {
                "activity": str(event.get("line", "pipeline…"))[:120],
                "iteration": _running_meta.get(session_id, {}).get("iteration"),
                "task_mode": "research",
            }
        elif event.get("type") == "quality_metrics":
            _running_meta[session_id] = {
                **(_running_meta.get(session_id) or {}),
                "quality": event.get("metrics"),
            }
        elif event.get("type") == "tool_start":
            args = event.get("args") or {}
            summary = args.get("cmd") or args.get("path") or args.get("query") or ""
            mode = _running_meta.get(session_id, {}).get("task_mode")
            mode_label = f"{mode} · " if mode else ""
            activity = (
                f"{mode_label}{event.get('tool')}: {summary}"
                if summary
                else f"{mode_label}{event.get('tool', '')}"
            )
            _running_meta[session_id] = {
                "activity": activity,
                "iteration": _running_meta.get(session_id, {}).get("iteration"),
                "task_mode": mode,
            }
        elif event.get("type") == "tool_done":
            mode = _running_meta.get(session_id, {}).get("task_mode")
            mode_label = f"{mode} · " if mode else ""
            _running_meta[session_id] = {
                "activity": f"{mode_label}думає…",
                "iteration": _running_meta.get(session_id, {}).get("iteration"),
                "task_mode": mode,
            }
        elif event.get("type") == "skill_learned":
            _running_meta[session_id] = {
                "activity": "скіл вивчено",
                "iteration": _running_meta.get(session_id, {}).get("iteration"),
            }
        elif event.get("type") == "skill_updated":
            _running_meta[session_id] = {
                "activity": "скіл оновлено",
                "iteration": _running_meta.get(session_id, {}).get("iteration"),
            }
        await _broadcast_stream(session_id, event)

    _running_tasks[session_id] = asyncio.create_task(run())
    return {"status": "started", "session_id": session_id}


@router.post("/hitl/{action_id}/approve")
async def approve_hitl(action_id: str, approved: bool = True):
    item = hitl_registry.resolve(action_id, approved)
    if not item:
        raise HTTPException(404, "action not found")
    return {"action_id": action_id, "state": item.state.value, "resume": item.resume}
