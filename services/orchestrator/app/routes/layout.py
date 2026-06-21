"""UI layout persistence (Phase H — workspace panes)."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.sessions.store import session_store

router = APIRouter()


class LayoutBody(BaseModel):
    name: str = "default"
    layout: dict = Field(default_factory=dict)


@router.get("")
async def list_layouts():
    with session_store._conn() as con:
        rows = con.execute(
            "SELECT layout_id, name, updated_at FROM ui_layouts ORDER BY updated_at DESC"
        ).fetchall()
    return {
        "layouts": [
            {"layout_id": r["layout_id"], "name": r["name"], "updated_at": r["updated_at"]}
            for r in rows
        ]
    }


@router.get("/{layout_id}")
async def get_layout(layout_id: str):
    with session_store._conn() as con:
        row = con.execute(
            "SELECT layout_id, name, layout_json, updated_at FROM ui_layouts WHERE layout_id = ?",
            (layout_id,),
        ).fetchone()
    if not row:
        raise HTTPException(404, "layout not found")
    return {
        "layout_id": row["layout_id"],
        "name": row["name"],
        "layout": json.loads(row["layout_json"]),
        "updated_at": row["updated_at"],
    }


@router.post("")
async def save_layout(body: LayoutBody):
    lid = str(uuid.uuid4())
    ts = datetime.now(timezone.utc).isoformat()
    with session_store._conn() as con:
        con.execute(
            """
            INSERT INTO ui_layouts (layout_id, name, layout_json, updated_at)
            VALUES (?, ?, ?, ?)
            """,
            (lid, body.name, json.dumps(body.layout), ts),
        )
    return {"layout_id": lid, "name": body.name, "updated_at": ts}


@router.put("/{layout_id}")
async def update_layout(layout_id: str, body: LayoutBody):
    ts = datetime.now(timezone.utc).isoformat()
    with session_store._conn() as con:
        cur = con.execute(
            """
            UPDATE ui_layouts SET name = ?, layout_json = ?, updated_at = ?
            WHERE layout_id = ?
            """,
            (body.name, json.dumps(body.layout), ts, layout_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(404, "layout not found")
    return {"layout_id": layout_id, "name": body.name, "updated_at": ts}
