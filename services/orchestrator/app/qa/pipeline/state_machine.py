"""QA suite/case run pipeline state machine."""
from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any

from app.qa import store
from app.qa.events import qa_events
from app.qa.executor import execute_case
from app.qa.reporter import build_run_summary
from app.qa.verifier import llm_verify_run_item

log = logging.getLogger("hiveade.qa.pipeline")

_active_runs: dict[str, bool] = {}
_lock = threading.Lock()


def cancel_run(run_id: str) -> bool:
    with _lock:
        if run_id in _active_runs:
            _active_runs[run_id] = False
            return True
    return False


def _is_cancelled(run_id: str) -> bool:
    with _lock:
        return run_id in _active_runs and not _active_runs[run_id]


def _execute_run_sync(run_id: str) -> None:
    run = store.get_run(run_id)
    if not run:
        return
    with _lock:
        _active_runs[run_id] = True

    store.update_run(run_id, state="running")
    qa_events.publish_sync({"type": "run_started", "run_id": run_id, "project_id": run["project_id"]})

    case_ids: list[tuple[str, int, bool]] = []
    if run.get("suite_id"):
        suite = store.get_suite(run["suite_id"])
        if suite:
            for item in suite.get("items") or []:
                case_ids.append(
                    (item["case_id"], item["order_index"], item.get("stop_on_failure", False))
                )
    elif run.get("case_id"):
        case_ids.append((run["case_id"], 0, False))

    any_failed = False
    for case_id, order_index, stop_on_fail in case_ids:
        if _is_cancelled(run_id):
            store.update_run(run_id, state="cancelled", finished=True)
            qa_events.publish_sync({"type": "run_finished", "run_id": run_id, "state": "cancelled"})
            return

        case = store.get_case(case_id)
        if not case:
            continue

        item = store.create_run_item(run_id, case_id, order_index)
        qa_events.publish_sync(
            {
                "type": "case_started",
                "run_id": run_id,
                "run_item_id": item["id"],
                "case_title": case["title"],
            }
        )
        store.update_run_item(item["id"], status="running")

        try:
            exec_result = execute_case(case, run["base_url"], item["id"])
            verdict = llm_verify_run_item(item["id"], case)
            final_status = "passed"
            if exec_result["status"] != "passed" or verdict.get("verdict") == "fail":
                final_status = "failed"
                any_failed = True

            store.update_run_item(
                item["id"],
                status=final_status,
                mechanical_verdict=exec_result.get("mechanical_verdict", ""),
                llm_verdict=verdict.get("verdict", ""),
                llm_confidence=verdict.get("confidence", 0),
                duration_ms=exec_result.get("duration_ms", 0),
                finished=True,
            )
            qa_events.publish_sync(
                {
                    "type": "case_result",
                    "run_id": run_id,
                    "run_item_id": item["id"],
                    "case_id": case_id,
                    "case_title": case["title"],
                    "status": final_status,
                    "project_id": run["project_id"],
                    "environment": run["environment"],
                    "duration_ms": exec_result.get("duration_ms", 0),
                    "llm_verdict": verdict.get("verdict"),
                    "llm_confidence": verdict.get("confidence"),
                }
            )
            if any_failed and stop_on_fail:
                break
        except Exception as exc:
            log.exception("case execution failed: %s", exc)
            store.update_run_item(
                item["id"],
                status="failed",
                error_message=str(exc),
                finished=True,
            )
            any_failed = True
            if stop_on_fail:
                break

    final_state = "failed" if any_failed else "passed"
    summary = build_run_summary(run_id)
    store.update_run(run_id, state=final_state, summary=summary, finished=True)
    qa_events.publish_sync(
        {"type": "run_finished", "run_id": run_id, "state": final_state, "project_id": run["project_id"]}
    )
    with _lock:
        _active_runs.pop(run_id, None)


async def start_run_async(run_id: str) -> None:
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, _execute_run_sync, run_id)


def start_run_background(run_id: str) -> None:
    threading.Thread(target=_execute_run_sync, args=(run_id,), daemon=True).start()
