"""HiveSpan orchestrator FastAPI application."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.middleware.admin_auth import AdminAuthMiddleware
from app.mcp.host import MCPHost
from app.routes import (
    agents,
    agents_config,
    auth,
    bookmarks,
    files,
    health,
    kanban,
    layout,
    llm,
    memory,
    ping,
    pipeline,
    prompts,
    qa,
    sandbox,
    skills,
    terminal,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    import asyncio
    import logging

    from app.qa.events import qa_events

    log = logging.getLogger("hiveade")
    qa_events.set_main_loop(asyncio.get_running_loop())
    host = MCPHost(settings)
    app.state.mcp = host
    app.state.mcp_ready = False
    try:
        await host.start()
        app.state.mcp_ready = bool(host._tools)
        if host.failed_servers:
            log.warning("MCP partial startup; failed: %s", sorted(host.failed_servers))
    except Exception as exc:
        log.exception("MCP startup failed (memory fallback active): %s", exc)
    from app.memory.guardian import start_memory_guardian, stop_memory_guardian

    start_memory_guardian()
    from app.memory.startup import start_vector_memory_tasks

    await start_vector_memory_tasks()
    try:
        from app.memory.guardian import _load_all_notes

        notes = _load_all_notes()
        total_bytes = sum(n.path.stat().st_size for n in notes if n.path.is_file())
        log.info(
            "Memory ready: dir=%s notes=%d bytes=%d",
            settings.memory_dir,
            len(notes),
            total_bytes,
        )
        yield
    finally:
        from app.sandbox.processes import process_manager

        await stop_memory_guardian()
        process_manager.stop_all()
        if app.state.mcp_ready or host._tools:
            await host.stop()


app = FastAPI(title="HiveSpan Orchestrator", version="0.1.0", lifespan=lifespan)

origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins if origins != ["*"] else ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(AdminAuthMiddleware)

app.include_router(health.router)
app.include_router(ping.router, tags=["ping"])
app.include_router(auth.router, prefix="/api/auth", tags=["auth"])
app.include_router(llm.router, prefix="/api/llm", tags=["llm"])
app.include_router(agents.router, prefix="/api/agents", tags=["agents"])
app.include_router(agents_config.router, prefix="/api/agents-config", tags=["agents-config"])
app.include_router(prompts.router, prefix="/api/prompts", tags=["prompts"])
app.include_router(pipeline.router, prefix="/api/pipeline", tags=["pipeline"])
app.include_router(layout.router, prefix="/api/layout", tags=["layout"])
app.include_router(memory.router, prefix="/api/memory", tags=["memory"])
app.include_router(kanban.router, prefix="/api/kanban", tags=["kanban"])
app.include_router(bookmarks.router, prefix="/api/bookmarks", tags=["bookmarks"])
app.include_router(qa.router, prefix="/api/qa", tags=["qa"])
app.include_router(files.router, prefix="/api/files", tags=["files"])
app.include_router(sandbox.router, prefix="/api/sandbox", tags=["sandbox"])
app.include_router(skills.router, prefix="/api/skills", tags=["skills"])
app.include_router(terminal.router, prefix="/api/terminal", tags=["terminal"])

from app.ui_static import mount_ui

mount_ui(app, settings.ui_dist_dir)
