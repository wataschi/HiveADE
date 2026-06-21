"""Post-mutation hooks: sync vector index after memory CRUD."""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from app.config import settings
from app.memory.vector_store import vector_store

log = logging.getLogger("hiveade.memory.hooks")

_MUTATING = frozenset(
    {
        "create_note",
        "update_note",
        "delete_note",
        "rename_note",
        "add_tag",
        "add_link",
    }
)
_RE_UPDATED = re.compile(r"^updated\s+(\S+)", re.I)
_RE_CREATED = re.compile(r"^(\S+\.md)")
_RE_DELETED = re.compile(r"^deleted\s+(\S+)", re.I)
_RE_RENAMED = re.compile(r"^renamed\s+\S+\s+->\s+(\S+)", re.I)
_RE_TAGGED = re.compile(r"^tagged\s+(\S+)", re.I)
_RE_LINKED = re.compile(r"^linked\s+(\S+)", re.I)


def _extract_note_id(tool_name: str, args: dict[str, Any], result: str) -> str | None:
    r = (result or "").strip()
    if r.startswith("ERROR"):
        return None
    if tool_name == "create_note":
        m = _RE_CREATED.match(r.splitlines()[0].strip())
        return m.group(1) if m else r.strip()
    if tool_name == "update_note":
        m = _RE_UPDATED.match(r)
        return m.group(1) if m else str(args.get("note_id", "") or "").strip() or None
    if tool_name == "delete_note":
        m = _RE_DELETED.match(r)
        return m.group(1) if m else None
    if tool_name == "rename_note":
        m = _RE_RENAMED.match(r)
        new_id = m.group(1) if m else str(args.get("new_note_id", "") or args.get("note_id", ""))
        old_id = str(args.get("note_id", "") or "").strip()
        if old_id and new_id:
            try:
                vector_store.rename_note(old_id, new_id)
            except Exception as exc:
                log.warning("vector rename failed: %s", exc)
        return new_id.strip() or None
    if tool_name in ("add_tag", "add_link"):
        m = _RE_TAGGED.match(r) or _RE_LINKED.match(r)
        if m:
            return m.group(1)
        return str(args.get("note_id", "") or args.get("from_note", "") or "").strip() or None
    return None


def after_memory_tool(tool_name: str, args: dict[str, Any], result: str) -> None:
    if tool_name in _MUTATING and not (result or "").strip().startswith("ERROR"):
        note_id = _extract_note_id(tool_name, args, result)
        if note_id:
            try:
                from app.memory.guardian import touch_note_from_agent

                touch_note_from_agent(note_id)
            except Exception as exc:
                log.warning("guardian touch failed for %s: %s", note_id, exc)

    if not settings.vector_memory_enabled or tool_name not in _MUTATING:
        return
    if tool_name == "delete_note":
        note_id = _extract_note_id(tool_name, args, result)
        if note_id:
            vector_store.mark_deleted(note_id)
        return
    note_id = _extract_note_id(tool_name, args, result)
    if not note_id:
        return
    try:
        vector_store.reindex_note(note_id)
        if tool_name == "add_link":
            to_note = str(args.get("to_note", "") or "").strip()
            if to_note:
                vector_store.reindex_note(to_note)
    except Exception as exc:
        log.warning("vector reindex failed for %s: %s", note_id, exc)


def reindex_note_sync(note_id: str) -> None:
    if settings.vector_memory_enabled:
        vector_store.reindex_note(note_id)


async def reindex_note_async(note_id: str) -> None:
    await asyncio.to_thread(reindex_note_sync, note_id)


def after_memory_tool_async(tool_name: str, args: dict[str, Any], result: str) -> None:
    """Fire-and-forget reindex (non-blocking for agent loop)."""
    if not settings.vector_memory_enabled:
        return
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(asyncio.to_thread(after_memory_tool, tool_name, args, result))
    except RuntimeError:
        after_memory_tool(tool_name, args, result)
