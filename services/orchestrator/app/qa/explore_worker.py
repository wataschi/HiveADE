"""Background exploration worker — safe thread entry + watchdog."""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

from app.config import settings
from app.qa import store
from app.qa.events import qa_events
from app.qa.explorer import run_exploration

log = logging.getLogger("hiveade.qa.explore_worker")


def _publish_progress(
    exploration_id: str,
    detail: str,
    *,
    project_id: str | None = None,
) -> None:
    entry = {"action": "status", "detail": detail}
    store.append_exploration_log(exploration_id, entry)
    qa_events.publish_sync(
        {
            "type": "exploration_action",
            "exploration_id": exploration_id,
            "project_id": project_id,
            "action": "status",
            "detail": entry,
            "summary": detail,
        }
    )


def _watchdog(exploration_id: str, timeout_sec: int) -> None:
    time.sleep(max(30, timeout_sec))
    exp = store.get_exploration(exploration_id)
    if not exp:
        return
    if exp["state"] not in ("pending", "exploring"):
        return
    msg = f"Explore timeout після {timeout_sec}s — перевірте LLM (LLM_BASE_URL) і Playwright"
    log.error("exploration %s watchdog: %s", exploration_id[:8], msg)
    store.update_exploration(
        exploration_id,
        state="failed",
        error_message=msg,
        exploration_log=(exp.get("exploration_log") or [])
        + [{"action": "error", "detail": msg}],
    )
    qa_events.publish_sync(
        {
            "type": "exploration_failed",
            "exploration_id": exploration_id,
            "project_id": exp.get("project_id"),
            "error": msg,
            "summary": msg,
        }
    )


def run_exploration_safe(exploration_id: str, host: Any | None) -> None:
    """Thread target: never leave exploration stuck in exploring without error."""
    exp = store.get_exploration(exploration_id)
    if not exp:
        return
    project_id = exp.get("project_id")
    timeout = max(120, int(settings.qa_explore_timeout_seconds))
    watchdog = threading.Thread(
        target=_watchdog,
        args=(exploration_id, timeout),
        daemon=True,
        name=f"qa-explore-watchdog-{exploration_id[:8]}",
    )
    watchdog.start()
    try:
        _publish_progress(exploration_id, "Worker запущено…", project_id=project_id)
        if exp["state"] == "pending":
            store.update_exploration(exploration_id, state="exploring")
        run_exploration(exploration_id, host=host)
    except Exception as exc:
        log.exception("exploration worker failed %s: %s", exploration_id[:8], exc)
        cur = store.get_exploration(exploration_id)
        if cur and cur["state"] in ("pending", "exploring"):
            store.update_exploration(
                exploration_id,
                state="failed",
                error_message=str(exc),
                exploration_log=(cur.get("exploration_log") or [])
                + [{"action": "error", "detail": str(exc)}],
            )
            qa_events.publish_sync(
                {
                    "type": "exploration_failed",
                    "exploration_id": exploration_id,
                    "project_id": project_id,
                    "error": str(exc),
                    "summary": str(exc),
                }
            )


def start_exploration_background(exploration_id: str, host: Any | None) -> None:
    threading.Thread(
        target=run_exploration_safe,
        args=(exploration_id, host),
        daemon=True,
        name=f"qa-explore-{exploration_id[:8]}",
    ).start()
