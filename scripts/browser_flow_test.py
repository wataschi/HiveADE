#!/usr/bin/env python3
"""End-to-end UI flow tests via nginx proxy (simulates browser)."""
from __future__ import annotations

import json
import os
import sys

import httpx

BASE = os.environ.get("HIVEADE_UI_URL", "http://127.0.0.1:8080")
errors: list[str] = []
passed: list[str] = []


def check(name: str, ok: bool, detail: str = ""):
    if ok:
        passed.append(name)
        print(f"  OK  {name}" + (f" — {detail}" if detail else ""))
    else:
        errors.append(f"{name}: {detail}")
        print(f" FAIL {name} — {detail}")


def main() -> int:
    print(f"HiveSpan browser-flow tests @ {BASE}\n")
    with httpx.Client(base_url=BASE, timeout=120.0) as c:
        # 1. Static UI
        r = c.get("/")
        check("UI index", r.status_code == 200 and "HiveSpan" in r.text or len(r.content) > 100,
              f"status={r.status_code}")

        # 2. LLM status (topbar indicator)
        r = c.get("/api/llm/status")
        data = r.json()
        check("LLM status", r.status_code == 200 and "status" in data,
              f"connected={data.get('connected')} model={data.get('model')}")

        # 3. Memory flow
        r = c.post("/api/memory/notes", json={"title": "flow-test", "content": "browser flow note body"})
        check("Memory create", r.status_code < 400, r.text[:120])
        r = c.get("/api/memory/notes")
        notes = r.json().get("notes", [])
        check("Memory list", any("flow-test" in str(n.get("title", "")) for n in notes),
              f"count={len(notes)}")

        # 4. Kanban flow
        r = c.post("/api/kanban/tasks", json={
            "title": "Flow test task", "priority": "P1", "column": "backlog", "description": "e2e"
        })
        check("Kanban create", r.status_code < 400, r.text[:120])
        r = c.get("/api/kanban/board")
        cols = r.json().get("columns", [])
        cards = sum(len(col.get("cards", [])) for col in cols)
        check("Kanban board", len(cols) >= 4 and cards > 0, f"columns={len(cols)} cards={cards}")

        r = c.get("/api/kanban/ready")
        check("Kanban ready", r.status_code == 200)

        # 5. Files / editor flow
        r = c.get("/api/files/list")
        check("Files list", r.status_code == 200)

        r = c.post("/api/files/write", json={
            "path": "flow-test/hello.md",
            "content": "# Hello from flow test\n"
        })
        check("Files write", r.status_code == 200, r.text[:80])

        r = c.get("/api/files/read", params={"path": "flow-test/hello.md"})
        check("Files read", r.status_code == 200 and "Hello" in r.json().get("content", ""))

        r = c.get("/api/files/list")
        files = r.json().get("files", [])
        check("Files list after write", any("flow-test" in f.get("path", "") for f in files))

        # 6. Agent chat (all roles)
        for role in ("scout", "researcher", "analyst", "reviewer"):
            r = c.post("/api/agents/chat", json={"message": f"Коротко: хто ти ({role})?", "role": role})
            body = r.json() if r.status_code == 200 else {}
            reply = body.get("reply", "")
            check(f"Agent chat [{role}]", r.status_code == 200 and len(reply.strip()) > 10,
                  reply[:80].replace("\n", " "))

        # 7. Agent roles endpoint
        r = c.get("/api/agents/roles")
        check("Agent roles", r.status_code == 200 and "scout" in r.json().get("roles", []))

        # 8. Health via proxy
        r = c.get("/api/../health")  # nginx may normalize; try direct orchestrator path
        # Actually health is not under /api - skip

    print(f"\n{len(passed)} passed, {len(errors)} failed")
    if errors:
        print("\nFailures:")
        for e in errors:
            print(" -", e)
        return 1
    print("\nALL FLOWS OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
