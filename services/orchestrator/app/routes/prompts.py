"""Prompts library CRUD (BridgeSpace-style reusable prompts)."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.sessions.store import session_store

router = APIRouter()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class PromptBody(BaseModel):
    title: str
    body: str
    tags: list[str] = Field(default_factory=list)


def _row_to_prompt(row) -> dict:
    return {
        "prompt_id": row["prompt_id"],
        "title": row["title"],
        "body": row["body"],
        "tags": json.loads(row["tags_json"] or "[]"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


@router.get("")
async def list_prompts(q: str | None = None):
    with session_store._conn() as con:
        rows = con.execute("SELECT * FROM prompts ORDER BY updated_at DESC").fetchall()
    prompts = [_row_to_prompt(r) for r in rows]
    if q:
        needle = q.lower()
        prompts = [
            p
            for p in prompts
            if needle in p["title"].lower()
            or needle in p["body"].lower()
            or any(needle in t.lower() for t in p["tags"])
        ]
    return {"prompts": prompts}


@router.get("/{prompt_id}")
async def get_prompt(prompt_id: str):
    with session_store._conn() as con:
        row = con.execute("SELECT * FROM prompts WHERE prompt_id = ?", (prompt_id,)).fetchone()
    if not row:
        raise HTTPException(404, "prompt not found")
    return _row_to_prompt(row)


@router.post("")
async def create_prompt(body: PromptBody):
    if not body.title.strip():
        raise HTTPException(400, "title required")
    pid = str(uuid.uuid4())
    ts = _now()
    with session_store._conn() as con:
        con.execute(
            """
            INSERT INTO prompts (prompt_id, title, body, tags_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (pid, body.title.strip(), body.body, json.dumps(body.tags), ts, ts),
        )
    return await get_prompt(pid)


@router.put("/{prompt_id}")
async def update_prompt(prompt_id: str, body: PromptBody):
    with session_store._conn() as con:
        cur = con.execute(
            """
            UPDATE prompts SET title = ?, body = ?, tags_json = ?, updated_at = ?
            WHERE prompt_id = ?
            """,
            (body.title.strip(), body.body, json.dumps(body.tags), _now(), prompt_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(404, "prompt not found")
    return await get_prompt(prompt_id)


@router.delete("/{prompt_id}")
async def delete_prompt(prompt_id: str):
    with session_store._conn() as con:
        cur = con.execute("DELETE FROM prompts WHERE prompt_id = ?", (prompt_id,))
        if cur.rowcount == 0:
            raise HTTPException(404, "prompt not found")
    return {"deleted": prompt_id}
