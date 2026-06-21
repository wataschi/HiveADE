#!/usr/bin/env python3
"""HiveSpan pipeline E2E tests (API structure; LLM optional)."""
from __future__ import annotations

import os
import sys

import httpx

BASE = os.environ.get("HIVEADE_URL", "http://127.0.0.1:8000")


def main() -> int:
    errors: list[str] = []
    with httpx.Client(base_url=BASE, timeout=120.0) as client:
        r = client.get("/health")
        if r.status_code != 200:
            errors.append(f"health: {r.status_code}")

        r = client.post("/api/agents/sessions")
        if r.status_code >= 400:
            errors.append(f"session create: {r.status_code}")
        else:
            sid = r.json().get("session_id")
            if not sid:
                errors.append("session_id missing")

        r = client.get("/api/pipeline/nonexistent/status")
        if r.status_code != 404:
            errors.append(f"pipeline 404 expected, got {r.status_code}")

        r = client.post(
            "/api/kanban/tasks",
            json={"title": "pipeline e2e", "priority": "P1", "column": "backlog"},
        )
        task_id = None
        if r.status_code >= 400:
            errors.append(f"kanban create: {r.status_code}")
        else:
            task_id = r.json().get("id") or r.json().get("task_id")

        r = client.get("/api/layout")
        if r.status_code >= 400:
            errors.append(f"layout list: {r.status_code}")

        if os.environ.get("RUN_PIPELINE_E2E_LLM") == "1":
            r = client.post(
                "/api/pipeline/start",
                json={"goal": "Smoke pipeline test", "task_id": task_id},
                timeout=600.0,
            )
            if r.status_code >= 400:
                errors.append(f"pipeline start: {r.status_code} {r.text}")
            else:
                data = r.json()
                if not data.get("pipeline_id"):
                    errors.append("pipeline_id missing")
                if data.get("state") not in ("running", "awaiting_hitl", "done", "failed"):
                    errors.append(f"unexpected pipeline state: {data.get('state')}")

    if errors:
        print("PIPELINE E2E FAIL")
        for e in errors:
            print("-", e)
        return 1
    print("PIPELINE E2E OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
