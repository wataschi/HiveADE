from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.config import settings
from app.security.admin_auth import verify_websocket
from app.terminal.pty_bridge import pty_registry

router = APIRouter()


@router.get("/sessions")
async def list_sessions():
    return {"sessions": pty_registry.list_sessions(), "max": pty_registry.max_sessions}


@router.delete("/sessions/{session_id}")
async def close_session(session_id: str):
    closed = pty_registry.close_session(session_id)
    return {"session_id": session_id, "closed": closed}


@router.websocket("/ws")
async def terminal_ws(ws: WebSocket, session_id: str | None = None):
    if not verify_websocket(ws):
        await ws.close(code=4401, reason="Unauthorized")
        return
    await ws.accept()
    sid = session_id or str(uuid.uuid4())

    try:
        session, _created = pty_registry.get_or_create(sid, settings.hiveade_workspace)
    except OSError as exc:
        await ws.send_text(f"PTY unavailable: {exc}")
        await ws.close()
        return

    if session is None:
        await ws.send_text(
            f"\x1b[31m[HiveSpan]\x1b[0m max terminal sessions reached ({pty_registry.max_sessions})\r\n"
        )
        await ws.close()
        return

    # Buffer is seeded from on-disk history, so replay even for fresh PTYs.
    replay = session.replay()
    if replay:
        await ws.send_text(replay)

    session.attach(ws.send_text)

    try:
        while True:
            raw = await ws.receive_text()
            # Protocol: JSON frames {"t":"i","d":input} | {"t":"r","rows":..,"cols":..} | {"t":"c"}
            try:
                msg = json.loads(raw)
            except (json.JSONDecodeError, ValueError):
                session.write(raw)
                continue
            if not isinstance(msg, dict):
                session.write(raw)
                continue
            kind = msg.get("t")
            if kind == "i":
                session.write(str(msg.get("d", "")))
            elif kind == "r":
                session.resize(int(msg.get("rows", 24)), int(msg.get("cols", 80)))
            elif kind == "c":
                session.clear_history()
    except WebSocketDisconnect:
        pass
    finally:
        session.detach()
