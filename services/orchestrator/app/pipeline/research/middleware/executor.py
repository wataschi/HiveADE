"""Research-aware tool execution wrapper."""
from __future__ import annotations

from typing import Any, Awaitable, Callable

from app.pipeline.research.middleware.context import research_context
from app.pipeline.research.middleware.injection_scan import scan_fetched_content
from app.pipeline.research.middleware.soft_fail import wrap_tool_error
from app.pipeline.research.middleware.tool_dedup import is_duplicate

_FETCH_TOOLS = frozenset({"fetch_url", "fetch_url_js", "web_search"})


async def execute_research_tool(
    execute_fn: Callable[..., Awaitable[str]],
    tool_name: str,
    args: dict[str, Any],
    *,
    host: Any,
    worktree_cwd: str | None = None,
    client_id: str = "default",
    terminal_id: str | None = None,
    session_id: str | None = None,
) -> str:
    ctx = research_context()
    if ctx is not None:
        dup, _ = is_duplicate(ctx.tool_hashes, tool_name, args)
        if dup:
            return (
                f"ERROR: duplicate tool call blocked (same {tool_name} with identical arguments). "
                "Use different parameters or another approach."
            )

    try:
        result = await execute_fn(
            host,
            tool_name,
            args,
            worktree_cwd=worktree_cwd,
            client_id=client_id,
            terminal_id=terminal_id,
            session_id=session_id,
        )
    except Exception as exc:
        return wrap_tool_error(tool_name, exc)

    if tool_name in _FETCH_TOOLS and result and not result.startswith("ERROR:"):
        result, _ = scan_fetched_content(result)

    return result
