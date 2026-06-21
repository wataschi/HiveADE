"""Deterministic chat context compression (sliding window + session summary)."""
from __future__ import annotations

import json
from typing import Any

from app.sessions.store import session_store

_SUMMARY_MAX_CHARS = 2500
_FILE_TOOLS = frozenset({"write_file", "patch_file", "read_file", "read_file_range", "delete_file"})
_NOTE_TOOLS = frozenset({"create_note", "update_note"})


def _parse_tool_message(content: str) -> dict[str, Any] | None:
    try:
        obj = json.loads(content)
    except (json.JSONDecodeError, TypeError):
        return None
    if isinstance(obj, dict) and "tool" in obj:
        return obj
    return None


def build_session_summary(session_id: str, *, scan_limit: int = 200) -> str:
    """Extract goals, touched files, and notes from full session history (no LLM)."""
    rows = session_store.get_messages(session_id, limit=scan_limit)
    if not rows:
        return ""

    first_user = session_store.get_first_user_message(session_id)
    goal = ""
    if first_user:
        goal = str(first_user.get("content", "")).strip()
        if len(goal) > 240:
            goal = goal[:237] + "…"

    files: list[str] = []
    notes: list[str] = []
    tools_used: set[str] = set()

    for row in rows:
        role = row.get("role")
        if role == "user":
            continue
        if role == "assistant":
            continue
        if role != "tool":
            continue
        parsed = _parse_tool_message(str(row.get("content", "")))
        if not parsed:
            continue
        tool = str(parsed.get("tool", ""))
        args = parsed.get("args") or {}
        tools_used.add(tool)
        if tool in _FILE_TOOLS and isinstance(args.get("path"), str):
            path = args["path"].strip()
            if path and path not in files:
                files.append(path)
        if tool in _NOTE_TOOLS:
            note_id = args.get("note_id") or args.get("title") or args.get("name")
            if isinstance(note_id, str) and note_id.strip():
                label = note_id.strip()
                if label not in notes:
                    notes.append(label)

    lines: list[str] = ["[session-summary]"]
    if goal:
        lines.append(f"Goal: {goal}")
    if files:
        shown = files[:12]
        extra = len(files) - len(shown)
        tail = f" (+{extra} more)" if extra > 0 else ""
        lines.append(f"Files: {', '.join(shown)}{tail}")
    if notes:
        shown = notes[:8]
        extra = len(notes) - len(shown)
        tail = f" (+{extra} more)" if extra > 0 else ""
        lines.append(f"Notes: {', '.join(shown)}{tail}")
    if tools_used:
        lines.append(f"Tools used: {', '.join(sorted(tools_used)[:16])}")

    summary = "\n".join(lines)
    if len(summary) > _SUMMARY_MAX_CHARS:
        summary = summary[: _SUMMARY_MAX_CHARS - 1] + "…"
    return summary if len(lines) > 1 else ""


def should_compress(session_id: str, history_limit: int) -> bool:
    rows = session_store.get_messages(session_id, limit=history_limit + 1)
    return len(rows) > history_limit


def summary_block_for_session(session_id: str, history_limit: int) -> str:
    if not should_compress(session_id, history_limit):
        return ""
    return build_session_summary(session_id)
