#!/usr/bin/env python3
"""HiveSpan smoke tests for orchestrator APIs."""
from __future__ import annotations

import os
import sys

import httpx

BASE = os.environ.get("HIVEADE_URL", "http://127.0.0.1:8000")


def main() -> int:
    errors: list[str] = []
    with httpx.Client(base_url=BASE, timeout=60.0) as client:
        r = client.get("/health")
        if r.status_code != 200 or r.json().get("status") != "ok":
            errors.append(f"health failed: {r.status_code} {r.text}")

        r = client.post(
            "/api/memory/notes",
            json={"title": "smoke", "content": "HiveSpan smoke test note"},
        )
        if r.status_code >= 400:
            errors.append(f"memory create failed: {r.status_code} {r.text}")

        r = client.get("/api/memory/notes")
        if r.status_code >= 400:
            errors.append(f"memory list failed: {r.status_code} {r.text}")
        else:
            notes = r.json().get("notes", [])
            if not notes:
                errors.append("memory list empty after create")

        r = client.post(
            "/api/kanban/tasks",
            json={"title": "smoke task", "priority": "P1", "column": "backlog"},
        )
        if r.status_code >= 400:
            errors.append(f"kanban create failed: {r.status_code} {r.text}")

        r = client.get("/api/kanban/board")
        if r.status_code >= 400:
            errors.append(f"kanban board failed: {r.status_code} {r.text}")
        else:
            cols = r.json().get("columns", [])
            if not cols:
                errors.append("kanban board has no columns")

        r = client.get("/api/files/list")
        if r.status_code >= 400:
            errors.append(f"files list failed: {r.status_code} {r.text}")

        r = client.get("/api/agents/roles")
        if r.status_code >= 400:
            errors.append(f"agents roles failed: {r.status_code} {r.text}")

        r = client.post("/api/agents/sessions")
        if r.status_code >= 400:
            errors.append(f"agents sessions failed: {r.status_code} {r.text}")

        r = client.get("/api/layout")
        if r.status_code >= 400:
            errors.append(f"layout list failed: {r.status_code} {r.text}")

        r = client.get("/api/llm/status")
        if r.status_code >= 400:
            errors.append(f"llm status failed: {r.status_code} {r.text}")
        elif "status" not in r.json():
            errors.append("llm status missing status field")

    if errors:
        print("SMOKE FAIL")
        for e in errors:
            print("-", e)
        return 1
    print("SMOKE OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
