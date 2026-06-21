"""Hybrid test case step execution."""
from __future__ import annotations

import time
from typing import Any

from app.qa.browser import QABrowserSession, run_step
from app.qa import store


def execute_case(
    case: dict[str, Any],
    base_url: str,
    run_item_id: str,
) -> dict[str, Any]:
    """Run all steps for a test case; persist step results."""
    steps = case.get("steps") or []
    start = time.monotonic()
    all_passed = True
    step_results: list[dict[str, Any]] = []

    viewport = {"width": 1280, "height": 720}
    with QABrowserSession(base_url, viewport=viewport) as session:
        for step in steps:
            result = run_step(session, step)
            sr = store.create_step_result(
                run_item_id,
                step.get("order", len(step_results) + 1),
                result["action"],
                result["expected"],
                result["actual"],
                result["status"],
                result.get("evidence"),
            )
            step_results.append(sr)
            if result["status"] != "passed":
                all_passed = False
                break

    duration_ms = int((time.monotonic() - start) * 1000)
    return {
        "status": "passed" if all_passed else "failed",
        "duration_ms": duration_ms,
        "step_results": step_results,
        "mechanical_verdict": "pass" if all_passed else "fail",
    }
