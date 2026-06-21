from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.config import settings
from app.memory.local_api import call_tool as local_memory_call, list_note_dicts

router = APIRouter()


class NoteCreate(BaseModel):
    title: str
    content: str = ""


class NoteUpdate(BaseModel):
    content: str


class LinkCreate(BaseModel):
    from_note: str
    to_note: str
    label: str | None = None


class ToolCall(BaseModel):
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)


async def _memory_tool(request: Request, tool: str, arguments: dict[str, Any] | None = None) -> str:
    """MCP memory bridge або прямий доступ до volume."""
    host = getattr(request.app.state, "mcp", None)
    if host:
        return await host.call_tool(tool, arguments or {})
    return await asyncio.to_thread(local_memory_call, tool, arguments or {})


def _parse_note_names(text: str) -> list[dict[str, str]]:
    if text in ("(empty)", ""):
        return []
    notes: list[dict[str, str]] = []
    for line in text.splitlines():
        name = line.strip()
        if not name or name.startswith("ERROR"):
            continue
        title = name.replace(".md", "")
        notes.append({"id": name, "title": title, "path": name})
    return notes


@router.get("/notes")
async def list_notes(request: Request):
    text = await _memory_tool(request, "list_notes", {})
    notes = _parse_note_names(text)
    if not notes:
        direct = list_note_dicts()
        notes = direct
    try:
        from app.memory.guardian.store import _guardian_store

        ids = [n.get("id") or n.get("path") for n in notes if n.get("id") or n.get("path")]
        meta = _guardian_store.bulk_note_meta([i for i in ids if i])
        for n in notes:
            nid = n.get("id") or n.get("path")
            if nid and nid in meta:
                n["guardian"] = meta[nid]
    except Exception:
        pass
    return {"notes": notes}


@router.get("/notes/{note_id}")
async def get_note(note_id: str, request: Request):
    content = await _memory_tool(request, "get_note", {"note_id": note_id})
    if content.startswith("ERROR:"):
        raise HTTPException(404, content)
    indexed_at = None
    if settings.vector_memory_enabled:
        from app.memory.vector_store import vector_store

        indexed_at = vector_store.get_indexed_at(note_id)
    return {"id": note_id, "content": content, "indexed_at": indexed_at}


@router.post("/notes")
async def create_note(body: NoteCreate, request: Request):
    path = await _memory_tool(
        request,
        "create_note",
        {"title": body.title, "content": body.content},
    )
    return {"path": path, "title": body.title}


@router.put("/notes/{note_id}")
async def update_note(note_id: str, body: NoteUpdate, request: Request):
    """Замінити тіло нотатки (frontmatter зберігається)."""
    result = await _memory_tool(
        request,
        "update_note",
        {"note_id": note_id, "content": body.content},
    )
    if result.startswith("ERROR"):
        raise HTTPException(404, result)
    return {"result": result}


@router.get("/search")
async def search_notes(q: str, request: Request, mode: str = "hybrid", tag: str = ""):
    from app.memory.search import search_notes_for_agent

    tag_filter = tag.strip() or None
    hits = search_notes_for_agent(q, mode=mode, tag=tag_filter)
    return {
        "matches": [
            {
                "id": h.note_id,
                "title": h.title,
                "score": h.score,
                "snippet": h.snippet,
                "source": h.source,
                "citation": h.citation,
                "section": h.section,
                "chunk_index": h.chunk_index,
            }
            for h in hits
        ],
        "mode": mode,
    }


@router.get("/reindex/status")
async def reindex_status():
    from app.memory.vector_store import vector_store

    return vector_store.reindex_status()


@router.post("/reindex")
async def reindex_all():
    import asyncio

    from app.memory.vector_store import vector_store

    result = await asyncio.to_thread(vector_store.reindex_all)
    return result


@router.get("/graph")
async def get_graph(request: Request):
    """Knowledge graph: nodes (notes) + edges (wikilinks)."""
    text = await _memory_tool(request, "get_graph", {})
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = {"nodes": [], "edges": []}
    return data


@router.get("/graph/health")
async def get_graph_health():
    """Метрики щільності графа нотаток (діагностика over-linking)."""
    from app.memory import parser as mp
    from app.memory.linking import analyze_graph

    mem_dir = Path(settings.memory_dir)
    notes = [mp.parse_note(p) for p in sorted(mem_dir.glob("*.md")) if p.is_file()]
    health = analyze_graph(notes)
    return health.to_dict()


@router.get("/notes/{note_id}/backlinks")
async def get_backlinks(note_id: str, request: Request):
    text = await _memory_tool(request, "find_backlinks", {"note_id": note_id})
    if text.startswith("("):
        return {"backlinks": []}
    return {"backlinks": _parse_note_names(text)}


@router.get("/notes/{note_id}/suggestions")
async def get_suggestions(note_id: str, request: Request):
    text = await _memory_tool(request, "suggest_connections", {"note_id": note_id})
    if text.startswith("(") or text.startswith("ERROR"):
        return {"suggestions": []}
    suggestions = []
    for line in text.splitlines():
        name = line.split(" (score=")[0].strip()
        if name:
            suggestions.append({"id": name, "title": name.replace(".md", ""), "path": name})
    return {"suggestions": suggestions}


@router.delete("/notes/{note_id}")
async def delete_note(note_id: str, request: Request):
    result = await _memory_tool(request, "delete_note", {"note_id": note_id})
    if result.startswith("ERROR"):
        raise HTTPException(404, result)
    return {"result": result}


@router.get("/tags")
async def list_tags(request: Request):
    text = await _memory_tool(request, "list_tags", {})
    tags = []
    if not text.startswith("("):
        for line in text.splitlines():
            if "(" in line:
                name, _, count = line.rpartition(" (")
                tags.append({"tag": name.strip(), "count": int(count.rstrip(")")) if count.rstrip(")").isdigit() else 0})
    return {"tags": tags}


@router.post("/links")
async def add_link(body: LinkCreate, request: Request):
    args: dict[str, Any] = {"from_note": body.from_note, "to_note": body.to_note}
    if body.label:
        args["label"] = body.label
    result = await _memory_tool(request, "add_link", args)
    return {"result": result}


@router.post("/tool")
async def call_tool(body: ToolCall, request: Request):
    return {"result": await _memory_tool(request, body.tool, body.arguments)}


@router.get("/guardian/status")
async def guardian_status():
    """Стан фонового циклу та поточного проходу Guardian."""
    from app.memory.guardian import guardian_runtime_status

    return guardian_runtime_status()


@router.post("/guardian/start")
async def guardian_start():
    """Запустити фоновий цикл Guardian (ідемпотентно)."""
    from app.memory.guardian import guardian_runtime_status, start_memory_guardian

    start_memory_guardian()
    return guardian_runtime_status()


@router.post("/guardian/stop")
async def guardian_stop():
    """Зупинити фоновий цикл і скасувати поточний проход."""
    from app.memory.guardian import guardian_runtime_status, stop_memory_guardian

    await stop_memory_guardian(cancel_pass=True)
    return guardian_runtime_status()


@router.post("/guardian/cancel")
async def guardian_cancel_pass():
    """Скасувати лише поточний проход (фоновий цикл лишається)."""
    from app.memory.guardian import guardian_runtime_status, request_guardian_pass_cancel

    request_guardian_pass_cancel()
    return guardian_runtime_status()


@router.post("/guardian/run")
async def guardian_run_now(
    full: bool = True,
    force: bool = False,
    dry_run: bool = False,
    approve_merge: bool = False,
):
    """Примусовий проход Guardian; dry_run=true — план без запису."""
    import asyncio

    from app.memory.guardian import guardian_report_dict, run_guardian_pass
    from app.memory.guardian.pass_state import reset_pass_cancel, set_pass_state

    reset_pass_cancel()
    set_pass_state(
        running=True,
        full=full,
        dry_run=dry_run,
        phase="starting",
        phase_label="Підготовка",
        scanned=0,
        total=0,
        cancel_requested=False,
    )

    def _run():
        return run_guardian_pass(
            full=full,
            force=force,
            dry_run=dry_run,
            approve_merge=approve_merge,
        )

    report = await asyncio.to_thread(_run)
    set_pass_state(running=False, phase="idle")
    return guardian_report_dict(report)


@router.post("/guardian/schedule")
async def guardian_schedule(
    full: bool = False,
    force: bool = False,
    dry_run: bool = False,
    approve_merge: bool = False,
):
    """D2: поставити проход у чергу (не блокує agent loop)."""
    from app.memory.guardian.worker import schedule_pass, worker_status

    job_id = schedule_pass(
        full=full,
        force=force,
        dry_run=dry_run,
        approve_merge=approve_merge,
        job_type="scheduled",
    )
    return {"job_id": job_id, **worker_status()}


@router.post("/guardian/consolidate")
async def guardian_consolidate(q: str, dry_run: bool = True):
    """C5: Topic Consolidator — thematic cluster → master note."""
    import asyncio

    from app.memory.guardian.consolidator import run_topic_consolidation
    from app.memory.guardian import guardian_report_dict

    report = await asyncio.to_thread(run_topic_consolidation, q, dry_run=dry_run)
    return guardian_report_dict(report)


@router.post("/guardian/migrate-hierarchy")
async def guardian_migrate_hierarchy(dry_run: bool = True):
    """D1: міграція до ієрархічного сховища."""
    import asyncio

    from app.memory.guardian.paths import apply_hierarchy_migration, plan_hierarchy_migration

    plan = plan_hierarchy_migration()
    result = await asyncio.to_thread(apply_hierarchy_migration, plan, dry_run=dry_run)
    return {"dry_run": dry_run, "plan_moves": len(plan.moves), **result}


@router.get("/guardian/dry-run-plan")
async def guardian_dry_run_plan(full: bool = True, force: bool = False):
    """A3: preview змін без запису."""
    import asyncio

    from app.memory.guardian import guardian_report_dict, run_guardian_pass

    report = await asyncio.to_thread(run_guardian_pass, full=full, force=force, dry_run=True)
    return guardian_report_dict(report)
