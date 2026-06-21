"""Structured JSON logging for agent/pipeline observability."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger("hiveade.agent")


def log_event(event: str, **fields: Any) -> None:
    payload = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "event": event,
        **fields,
    }
    logger.info(json.dumps(payload, ensure_ascii=False, default=str))


def sanitize_sandbox_output(text: str, max_len: int = 65536) -> str:
    if len(text) <= max_len:
        return text
    return text[: max_len - 20] + "\n...[truncated]"
