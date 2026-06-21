from fastapi import APIRouter, Request

router = APIRouter()


@router.get("/health")
async def health(request: Request):
    from app.config import settings
    from app.memory.guardian import _load_all_notes

    notes = _load_all_notes()
    host = getattr(request.app.state, "mcp", None)
    mcp: dict = {"ready": bool(getattr(request.app.state, "mcp_ready", False))}
    if host:
        mcp["failed_servers"] = sorted(host.failed_servers)
        mcp["memory_via_mcp"] = "memory" not in host.failed_servers and "list_notes" in host._tool_index
        mcp["memory_via_local"] = "__local__" in host._tool_index.values() or bool(
            host.failed_servers & {"memory"}
        )
        mcp["tool_count"] = len(host._tools)
    return {
        "status": "ok",
        "service": "hivespan-orchestrator",
        "memory_dir": settings.memory_dir,
        "memory_notes": len(notes),
        "vector_memory": _vector_health(),
        "mcp": mcp,
    }


def _vector_health() -> dict:
    from app.config import settings

    if not settings.vector_memory_enabled:
        return {"enabled": False}
    try:
        from app.memory.vector_store import vector_store

        stats = vector_store.index_stats()
        stale = vector_store.index_needs_rebuild()
        return {
            "enabled": True,
            "offline": settings.embedding_offline,
            "model": stats["expected_model"],
            "dims": stats["expected_dims"],
            "indexed_notes": stats["indexed_notes"],
            "md_notes": stats.get("md_notes", 0),
            "chunks": stats["chunks"],
            "schema_version": stats.get("schema_version", 0),
            "stale_index": stale,
            "auto_reindex": stale,
            "retrieval_policies": ["qa", "auto", "research", "aggregate"],
            "query_expansion": settings.memory_query_expansion_enabled,
            "freshness_decay": settings.memory_freshness_enabled,
        }
    except Exception as exc:
        return {"enabled": True, "error": str(exc)}
