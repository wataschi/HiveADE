"""API вивчених скілів: перегляд, вимкнення, видалення."""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.skills import notes as skill_notes
from app.skills.store import skill_store

router = APIRouter()


class SkillToggle(BaseModel):
    enabled: bool


def _serialize(row: dict) -> dict:
    return {
        "skill_id": row["skill_id"],
        "title": row["title"],
        "tool": row["tool"],
        "error_kind": row["error_kind"],
        "error_core": row["error_core"],
        "tokens": json.loads(row["tokens_json"] or "[]"),
        "instruction": row["instruction"],
        "note_id": row["note_id"],
        "use_count": row["use_count"],
        "hit_count": row["hit_count"],
        "enabled": bool(row["enabled"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


@router.get("")
async def list_skills():
    return {"skills": [_serialize(s) for s in skill_store.list_skills()]}


@router.get("/{skill_id}")
async def get_skill(skill_id: str):
    skill = skill_store.get_skill(skill_id)
    if not skill:
        raise HTTPException(404, f"skill not found: {skill_id}")
    return _serialize(skill)


@router.patch("/{skill_id}")
async def toggle_skill(skill_id: str, body: SkillToggle):
    if not skill_store.set_enabled(skill_id, body.enabled):
        raise HTTPException(404, f"skill not found: {skill_id}")
    return {"skill_id": skill_id, "enabled": body.enabled}


@router.delete("/{skill_id}")
async def delete_skill(skill_id: str):
    skill = skill_store.get_skill(skill_id)
    if not skill or not skill_store.delete_skill(skill_id):
        raise HTTPException(404, f"skill not found: {skill_id}")
    if skill["note_id"]:
        skill_notes.delete_note_file(skill["note_id"])
    return {"deleted": skill_id}
