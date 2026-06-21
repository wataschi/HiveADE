"""Convert tool exceptions into normal tool responses (SoftFail)."""
from __future__ import annotations


def wrap_tool_error(tool_name: str, exc: BaseException) -> str:
    return f"ERROR: {tool_name} failed: {exc}. Adapt your approach or try an alternative source."


def is_soft_error_result(result: str) -> bool:
    return result.strip().startswith("ERROR:")
