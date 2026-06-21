#!/usr/bin/env python3
"""Smoke tests for QA panel API."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import uuid

# Allow running from repo root
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "services", "orchestrator"))

os.environ.setdefault("QA_DB", os.path.join(tempfile.gettempdir(), f"qa_smoke_{uuid.uuid4().hex}.db"))
os.environ.setdefault("QA_EVIDENCE_DIR", os.path.join(tempfile.gettempdir(), "qa_evidence_smoke"))

from app.qa import store  # noqa: E402
from app.qa.designer import generate_cases_from_exploration  # noqa: E402
from app.qa.explorer import run_exploration  # noqa: E402

errors: list[str] = []


def ok(name: str) -> None:
    print(f"  OK  {name}")


def fail(name: str, detail: str) -> None:
    errors.append(f"{name}: {detail}")
    print(f" FAIL {name} — {detail}")


def main() -> int:
    print("QA module smoke tests\n")
    store.init_db()

    try:
        p = store.create_project(
            "Smoke Test Project",
            "https://example.com",
            base_url_prod="https://example.com",
        )
        ok(f"create_project id={p['id'][:8]}")
    except Exception as exc:
        fail("create_project", str(exc))
        return 1

    pid = p["id"]
    case = store.create_case(
        pid,
        "Manual smoke case",
        steps=[
            {
                "order": 1,
                "action": "navigate",
                "expected": "Page loads",
                "data": "https://example.com",
                "provenance": {"verified": True, "exploration_id": "manual"},
            }
        ],
        status="ready",
    )
    ok(f"create_case id={case['id'][:8]}")

    suite = store.create_suite(pid, "Smoke suite", items=[{"case_id": case["id"], "order_index": 0}])
    ok(f"create_suite id={suite['id'][:8]}")

    exp = store.create_exploration(pid, "https://example.com", "smoke homepage", environment="test")
    ok(f"create_exploration id={exp['id'][:8]}")

    # Exploration may fail without network/playwright in CI — still test store path
    try:
        run_exploration(exp["id"])
        exp2 = store.get_exploration(exp["id"])
        ok(f"run_exploration state={exp2['state']}")
        if exp2["state"] == "completed":
            cases = generate_cases_from_exploration(exp["id"], "smoke")
            ok(f"generate_cases count={len(cases)}")
    except Exception as exc:
        fail("run_exploration", str(exc))

    activity = store.get_activity_feed(limit=5)
    ok(f"activity_feed count={len(activity)}")

    history = store.get_run_history(limit=5)
    ok(f"run_history count={len(history)}")

    print()
    if errors:
        print(f"FAILED ({len(errors)} errors)")
        for e in errors:
            print(f"  - {e}")
        return 1
    print("All QA smoke checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
