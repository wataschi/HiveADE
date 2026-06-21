"""Light middleware for interactive chat: soft-fail + tool result trimming."""
from __future__ import annotations

from typing import Any, Awaitable, Callable

from app.config import settings
from app.pipeline.research.middleware.soft_fail import wrap_tool_error

_TRIM_TOOLS = frozenset({"run_command", "run_tests", "run_script", "fetch_url", "get_server_logs"})


def trim_tool_result(tool_name: str, result: str) -> str:
    """Trim verbose tool output before it enters LLM context."""
    limit = settings.interactive_tool_result_max_chars
    if tool_name not in _TRIM_TOOLS or len(result) <= limit:
        return result
    head = result[: limit - 120]
    return (
        f"{head}\n\n[trimmed: {len(result) - len(head)} chars omitted from LLM context; "
        "full output remains in chat history.]"
    )


async def execute_interactive_tool(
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
        result = wrap_tool_error(tool_name, exc)
    return trim_tool_result(tool_name, result)
