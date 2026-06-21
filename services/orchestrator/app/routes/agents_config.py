"""CRUD API for custom agents (name + system prompt + tool allowlist + model)."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.agents.router import ALL_KNOWN_TOOLS, BUILTIN_ROLES, TOOL_ALLOWLIST, AgentRole
from app.agents.prompts import load_prompt
from app.sessions.store import session_store

router = APIRouter()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class AgentBody(BaseModel):
    name: str
    system_prompt: str
    allowed_tools: list[str] = Field(default_factory=list)
    model: str = "default"


def _row_to_agent(row) -> dict:
    return {
        "agent_id": row["agent_id"],
        "name": row["name"],
        "system_prompt": row["system_prompt"],
        "allowed_tools": json.loads(row["allowed_tools_json"] or "[]"),
        "model": row["model"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "builtin": False,
    }


def _validate(body: AgentBody) -> None:
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "name required")
    if name in BUILTIN_ROLES:
        raise HTTPException(400, f"'{name}' is a builtin role")
    unknown = [t for t in body.allowed_tools if t not in ALL_KNOWN_TOOLS]
    if unknown:
        raise HTTPException(400, f"unknown tools: {unknown}")


@router.get("/tools")
async def list_known_tools():
    return {"tools": sorted(ALL_KNOWN_TOOLS)}


@router.get("")
async def list_agents():
    builtin = [
        {
            "agent_id": role.value,
            "name": role.value,
            "system_prompt": load_prompt(role.value),
            "allowed_tools": sorted(TOOL_ALLOWLIST[role]),
            "model": "fast" if role is AgentRole.SCOUT else "default",
            "builtin": True,
        }
        for role in AgentRole
    ]
    with session_store._conn() as con:
        rows = con.execute("SELECT * FROM custom_agents ORDER BY name").fetchall()
    return {"agents": builtin + [_row_to_agent(r) for r in rows]}


@router.get("/{agent_id}")
async def get_agent(agent_id: str):
    with session_store._conn() as con:
        row = con.execute(
            "SELECT * FROM custom_agents WHERE agent_id = ? OR name = ?",
            (agent_id, agent_id),
        ).fetchone()
    if not row:
        raise HTTPException(404, "agent not found")
    return _row_to_agent(row)


@router.post("")
async def create_agent(body: AgentBody):
    _validate(body)
    aid = str(uuid.uuid4())
    ts = _now()
    with session_store._conn() as con:
        exists = con.execute(
            "SELECT 1 FROM custom_agents WHERE name = ?", (body.name.strip(),)
        ).fetchone()
        if exists:
            raise HTTPException(409, f"agent '{body.name}' already exists")
        con.execute(
            """
            INSERT INTO custom_agents
            (agent_id, name, system_prompt, allowed_tools_json, model, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                aid,
                body.name.strip(),
                body.system_prompt,
                json.dumps(body.allowed_tools),
                body.model or "default",
                ts,
                ts,
            ),
        )
    return await get_agent(aid)


@router.put("/{agent_id}")
async def update_agent(agent_id: str, body: AgentBody):
    _validate(body)
    with session_store._conn() as con:
        cur = con.execute(
            """
            UPDATE custom_agents
            SET name = ?, system_prompt = ?, allowed_tools_json = ?, model = ?, updated_at = ?
            WHERE agent_id = ?
            """,
            (
                body.name.strip(),
                body.system_prompt,
                json.dumps(body.allowed_tools),
                body.model or "default",
                _now(),
                agent_id,
            ),
        )
        if cur.rowcount == 0:
            raise HTTPException(404, "agent not found")
    return await get_agent(agent_id)


@router.delete("/{agent_id}")
async def delete_agent(agent_id: str):
    with session_store._conn() as con:
        cur = con.execute("DELETE FROM custom_agents WHERE agent_id = ?", (agent_id,))
        if cur.rowcount == 0:
            raise HTTPException(404, "agent not found")
    return {"deleted": agent_id}
