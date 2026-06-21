"""SHA-256 deduplication of tool calls within a research node."""
from __future__ import annotations

import hashlib
import json
from typing import Any


def normalize_args(args: dict[str, Any]) -> str:
    return json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)


def tool_call_hash(tool_name: str, args: dict[str, Any]) -> str:
    payload = f"{tool_name}:{normalize_args(args)}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def is_duplicate(seen: set[str], tool_name: str, args: dict[str, Any]) -> tuple[bool, str]:
    h = tool_call_hash(tool_name, args)
    if h in seen:
        return True, h
    seen.add(h)
    return False, h
