"""Workspace file API (scoped to HIVEADE_WORKSPACE) + file watching."""
from __future__ import annotations

import asyncio
from pathlib import Path

import aiofiles
from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from app.config import settings
from app.security.admin_auth import verify_websocket

router = APIRouter()
WORKSPACE = Path(settings.hiveade_workspace)


def _safe_path(rel: str) -> Path:
    base = WORKSPACE.resolve()
    target = (WORKSPACE / rel).resolve()
    if not str(target).startswith(str(base)):
        raise HTTPException(400, "path escapes workspace")
    return target


@router.get("/list")
async def list_files():
    """Flat file list for the editor sidebar."""
    if not WORKSPACE.exists():
        WORKSPACE.mkdir(parents=True, exist_ok=True)
    files: list[dict[str, str]] = []
    for p in sorted(WORKSPACE.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(WORKSPACE)
        if any(part.startswith(".") for part in rel.parts):
            continue
        files.append({"path": rel.as_posix()})
    return {"files": files}


@router.get("")
async def list_dir(path: str = "."):
    target = _safe_path(path)
    if not target.is_dir():
        raise HTTPException(404, "not a directory")
    entries = []
    for p in sorted(target.iterdir()):
        entries.append({"name": p.name, "dir": p.is_dir()})
    return {"path": path, "entries": entries}


@router.get("/read")
async def read_file(path: str):
    target = _safe_path(path)
    if not target.is_file():
        raise HTTPException(404, "file not found")
    async with aiofiles.open(target, mode="r", encoding="utf-8", errors="replace") as f:
        content = await f.read()
    return {"path": path, "content": content}


class WriteBody(BaseModel):
    path: str
    content: str


@router.post("/write")
async def write_file(body: WriteBody):
    target = _safe_path(body.path)
    target.parent.mkdir(parents=True, exist_ok=True)
    async with aiofiles.open(target, mode="w", encoding="utf-8") as f:
        await f.write(body.content)
    return {"path": body.path, "bytes": len(body.content.encode("utf-8"))}


@router.delete("/delete")
async def delete_path(path: str):
    """Delete a workspace file or directory (folders removed recursively)."""
    from app.workspace.files import delete_file as ws_delete

    rel = (path or "").strip().replace("\\", "/").strip("/")
    if not rel:
        raise HTTPException(400, "path is empty")
    target = _safe_path(rel)
    is_dir = target.is_dir() if target.exists() else False
    result = ws_delete(WORKSPACE, rel)
    if result.startswith("ERROR:"):
        msg = result[6:].strip()
        if "not found" in msg:
            raise HTTPException(404, msg)
        raise HTTPException(400, msg)
    return {"path": rel, "deleted": True, "dir": is_dir}


@router.websocket("/watch")
async def watch_files(ws: WebSocket):
    """Push workspace file change events: {type: added|modified|deleted, path}."""
    if not verify_websocket(ws):
        await ws.close(code=4401, reason="Unauthorized")
        return
    await ws.accept()
    WORKSPACE.mkdir(parents=True, exist_ok=True)
    try:
        from watchfiles import Change, awatch
    except ImportError:
        await ws.send_json({"type": "error", "message": "watchfiles not installed"})
        await ws.close()
        return

    change_names = {
        Change.added: "added",
        Change.modified: "modified",
        Change.deleted: "deleted",
    }

    stop_event = asyncio.Event()

    async def _drain_client():
        # Detect client disconnect while we watch.
        try:
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            stop_event.set()

    drain_task = asyncio.create_task(_drain_client())
    base = WORKSPACE.resolve()
    try:
        async for changes in awatch(base, stop_event=stop_event, step=300):
            events = []
            for change, raw_path in changes:
                p = Path(raw_path)
                try:
                    rel = p.resolve().relative_to(base).as_posix()
                except ValueError:
                    continue
                if not rel or rel == ".":
                    continue
                if any(part.startswith(".") for part in Path(rel).parts):
                    continue
                events.append({"type": change_names.get(change, "modified"), "path": rel})
            if events:
                await ws.send_json({"type": "changes", "events": events})
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        stop_event.set()
        drain_task.cancel()
