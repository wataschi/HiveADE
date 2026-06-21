#!/usr/bin/env python3
"""HiveSpan full functional test — exercises every subsystem end-to-end.

Run inside the orchestrator container:
    python /app/scripts/full_functional_test.py            # without LLM tests
    python /app/scripts/full_functional_test.py --with-llm # + chat and pipeline
"""
from __future__ import annotations

import asyncio
import json
import sys
import time

import httpx

BASE = "http://127.0.0.1:8000"
WS_BASE = "ws://127.0.0.1:8000"

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        PASS.append(name)
        print(f"  PASS  {name}")
    else:
        FAIL.append(f"{name} {detail}")
        print(f"  FAIL  {name}  {detail}")


def section(title: str) -> None:
    print(f"\n=== {title} ===")


def test_health(c: httpx.Client) -> None:
    section("Health & LLM")
    r = c.get("/health")
    check("GET /health", r.status_code == 200 and r.json().get("status") == "ok")
    r = c.get("/api/llm/status")
    data = r.json()
    check("GET /api/llm/status", r.status_code == 200 and "connected" in data, str(data))
    print(f"        llm connected={data.get('connected')} model={data.get('model')}")


def test_layout(c: httpx.Client) -> None:
    section("Layout API")
    r = c.post("/api/layout", json={"name": "fft", "layout": {"tabs": [1, 2]}})
    check("POST /api/layout", r.status_code == 200 and r.json().get("layout_id"))
    lid = r.json()["layout_id"]
    r = c.get("/api/layout")
    check("GET /api/layout", any(x["layout_id"] == lid for x in r.json()["layouts"]))
    r = c.get(f"/api/layout/{lid}")
    check("GET /api/layout/{id}", r.json()["layout"] == {"tabs": [1, 2]})
    r = c.put(f"/api/layout/{lid}", json={"name": "fft2", "layout": {"tabs": []}})
    check("PUT /api/layout/{id}", r.status_code == 200)


async def test_files(c: httpx.Client) -> None:
    section("Files API + watch WS")
    import websockets

    async with websockets.connect(f"{WS_BASE}/api/files/watch") as ws:
        r = c.post("/api/files/write", json={"path": "fft/test.txt", "content": "hello fft"})
        check("POST /api/files/write", r.status_code == 200)
        try:
            msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
            evts = msg.get("events", [])
            check(
                "WS /api/files/watch event",
                msg.get("type") == "changes"
                and any(e["path"] == "fft/test.txt" for e in evts),
                str(msg),
            )
        except asyncio.TimeoutError:
            check("WS /api/files/watch event", False, "timeout")
    r = c.get("/api/files/read", params={"path": "fft/test.txt"})
    check("GET /api/files/read", r.json().get("content") == "hello fft")
    r = c.get("/api/files/list")
    check("GET /api/files/list", any(f["path"] == "fft/test.txt" for f in r.json()["files"]))
    r = c.get("/api/files", params={"path": "fft"})
    check("GET /api/files (dir)", any(e["name"] == "test.txt" for e in r.json()["entries"]))
    r = c.get("/api/files/read", params={"path": "../../etc/passwd"})
    check("path escape blocked", r.status_code == 400)
    r = c.delete("/api/files/delete", params={"path": "fft/test.txt"})
    check("DELETE /api/files/delete", r.status_code == 200)


def test_memory(c: httpx.Client) -> None:
    section("Memory (12 MCP tools)")
    r = c.post("/api/memory/notes", json={"title": "FFT Alpha", "content": "alpha links to [[fft-beta]]"})
    check("create_note (REST)", r.status_code == 200)
    r = c.post("/api/memory/notes", json={"title": "FFT Beta", "content": "beta core note about testing pipeline"})
    check("create_note 2", r.status_code == 200)
    r = c.get("/api/memory/notes/fft-alpha")
    check("get_note", "alpha links" in r.json().get("content", ""))
    r = c.post("/api/memory/tool", json={"tool": "update_note", "arguments": {"note_id": "fft-beta", "content": "beta updated body about testing pipeline"}})
    check("update_note (tool)", "updated" in r.json().get("result", ""))
    r = c.get("/api/memory/notes/fft-beta")
    check("update persisted", "beta updated body" in r.json().get("content", ""))
    r = c.get("/api/memory/search", params={"q": "fft"})
    check("search_notes", len(r.json().get("matches", [])) >= 2)
    r = c.post("/api/memory/links", json={"from_note": "fft-beta", "to_note": "fft-alpha"})
    check("add_link", "linked" in r.json().get("result", ""))
    r = c.get("/api/memory/notes/fft-beta/backlinks")
    check("find_backlinks", any("fft-alpha" in b["id"] for b in r.json()["backlinks"]))
    r = c.post("/api/memory/tool", json={"tool": "add_tag", "arguments": {"note_id": "fft-alpha", "tag": "testing"}})
    check("add_tag", "tagged" in r.json().get("result", ""))
    r = c.get("/api/memory/tags")
    check("list_tags", any(t["tag"] == "testing" for t in r.json()["tags"]))
    r = c.post("/api/memory/tool", json={"tool": "list_notes", "arguments": {"tag": "testing"}})
    check("list_notes by tag", "fft-alpha" in r.json().get("result", ""))
    r = c.get("/api/memory/graph")
    g = r.json()
    has_edge = any(e["source"] == "fft-alpha" and e["target"] == "fft-beta" for e in g["edges"])
    has_back = any(e["source"] == "fft-beta" and e["target"] == "fft-alpha" for e in g["edges"])
    check("get_graph nodes+edges", has_edge and has_back, str(g["edges"])[:200])
    r = c.get("/api/memory/notes/fft-alpha/suggestions")
    check("suggest_connections (endpoint)", r.status_code == 200)
    for nid in ("fft-alpha", "fft-beta"):
        r = c.delete(f"/api/memory/notes/{nid}")
        check(f"delete_note {nid}", r.status_code == 200)


def test_kanban(c: httpx.Client) -> int:
    section("Kanban (DnD, колонки, CRUD)")
    ids = []
    for title in ("fft task one", "fft task two", "fft task three"):
        r = c.post("/api/kanban/tasks", json={"title": title, "priority": "P1", "column": "todo"})
        check(f"create '{title}'", r.status_code == 200 and r.json().get("id"))
        ids.append(r.json()["id"])
    r = c.post("/api/kanban/tasks", json={"title": "fft legacy", "priority": "P0", "column": "backlog"})
    check("legacy column accepted (backlog→todo)", r.status_code == 200)
    legacy_id = r.json()["id"]
    r = c.get(f"/api/kanban/tasks/{legacy_id}")
    check("legacy mapped to todo", r.json()["column"] == "todo")

    r = c.patch(f"/api/kanban/tasks/{ids[0]}", json={"priority": "P0", "description": "fft desc"})
    check("PATCH fields", r.json()["task"]["priority"] == "P0" and r.json()["task"]["description"] == "fft desc")

    r = c.patch(f"/api/kanban/tasks/{ids[2]}/move", json={"column": "in_progress"})
    check("move to in_progress", "in_progress" in r.json()["result"])
    # DnD ordering: move task two before task one inside todo
    r = c.patch(f"/api/kanban/tasks/{ids[1]}/move", json={"column": "todo", "before_id": ids[0]})
    check("move with before_id", r.status_code == 200)
    r = c.get("/api/kanban/board")
    cols = {col["id"]: [card["id"] for card in col["cards"]] for col in r.json()["columns"]}
    check("board columns todo/in_progress/in_review/complete", list(cols.keys()) == ["todo", "in_progress", "in_review", "complete"])
    todo_order = cols["todo"]
    check("DnD ordering applied", todo_order.index(ids[1]) < todo_order.index(ids[0]), str(todo_order))
    r = c.get("/api/kanban/ready")
    check("GET /ready", any(t["id"] == ids[0] for t in r.json()["ready"]))
    for tid in (ids[1], ids[2], legacy_id):
        c.delete(f"/api/kanban/tasks/{tid}")
    return ids[0]  # used later for pipeline run


def test_agents_config(c: httpx.Client) -> None:
    section("Custom agents (CRUD)")
    r = c.get("/api/agents-config/tools")
    tools = r.json()["tools"]
    check("GET tools list", len(tools) >= 20, str(len(tools)))
    r = c.get("/api/agents-config")
    names = [a["name"] for a in r.json()["agents"]]
    check("builtin roles present", all(n in names for n in ("scout", "researcher", "analyst", "reviewer")))
    r = c.post("/api/agents-config", json={
        "name": "fft-agent", "system_prompt": "Ти тестовий агент.",
        "allowed_tools": ["list_board", "list_notes"], "model": "default"})
    check("POST create custom agent", r.status_code == 200)
    aid = r.json()["agent_id"]
    r = c.post("/api/agents-config", json={"name": "fft-agent", "system_prompt": "x", "allowed_tools": []})
    check("duplicate name → 409", r.status_code == 409)
    r = c.post("/api/agents-config", json={"name": "scout", "system_prompt": "x", "allowed_tools": []})
    check("builtin name → 400", r.status_code == 400)
    r = c.post("/api/agents-config", json={"name": "fft-bad", "system_prompt": "x", "allowed_tools": ["rm_rf"]})
    check("unknown tool → 400", r.status_code == 400)
    r = c.put(f"/api/agents-config/{aid}", json={
        "name": "fft-agent", "system_prompt": "Оновлений промпт.",
        "allowed_tools": ["list_board"], "model": "fast"})
    check("PUT update", r.json()["model"] == "fast" and r.json()["allowed_tools"] == ["list_board"])
    r = c.get("/api/agents/roles")
    check("custom role in /api/agents/roles", "fft-agent" in r.json()["roles"])
    r = c.delete(f"/api/agents-config/{aid}")
    check("DELETE custom agent", r.status_code == 200)


def test_prompts(c: httpx.Client) -> None:
    section("Prompts library")
    r = c.post("/api/prompts", json={"title": "FFT Промпт", "body": "Перевір модуль X", "tags": ["test", "fft"]})
    check("POST create prompt", r.status_code == 200)
    pid = r.json()["prompt_id"]
    r = c.get("/api/prompts", params={"q": "fft"})
    check("GET ?q= search", any(p["prompt_id"] == pid for p in r.json()["prompts"]))
    r = c.put(f"/api/prompts/{pid}", json={"title": "FFT Промпт 2", "body": "Onovleno", "tags": ["fft"]})
    check("PUT update prompt", r.json()["title"] == "FFT Промпт 2")
    r = c.delete(f"/api/prompts/{pid}")
    check("DELETE prompt", r.status_code == 200)


async def test_terminal() -> None:
    section("Terminal PTY (сесії, OSC 133, replay)")
    import websockets

    sid = "fft-term"
    async with websockets.connect(f"{WS_BASE}/api/terminal/ws?session_id={sid}") as ws:
        await ws.send(json.dumps({"t": "r", "rows": 24, "cols": 100}))
        await ws.send(json.dumps({"t": "i", "d": "echo fft-marker-$((40+2))\n"}))
        buf = ""
        try:
            while "fft-marker-42" not in buf or "\x1b]133;D" not in buf:
                buf += await asyncio.wait_for(ws.recv(), timeout=5)
        except asyncio.TimeoutError:
            pass
        check("echo output", "fft-marker-42" in buf)
        for marker, name in [("A", "prompt"), ("B", "input"), ("C", "pre-exec"), ("D", "exit")]:
            check(f"OSC 133;{marker} ({name})", f"\x1b]133;{marker}" in buf)

    async with httpx.AsyncClient(base_url=BASE) as ac:
        r = await ac.get("/api/terminal/sessions")
        check("session alive after disconnect", any(s["session_id"] == sid and s["alive"] for s in r.json()["sessions"]))

    # Reconnect — buffer replay
    async with websockets.connect(f"{WS_BASE}/api/terminal/ws?session_id={sid}") as ws:
        buf = ""
        try:
            while "fft-marker-42" not in buf:
                buf += await asyncio.wait_for(ws.recv(), timeout=5)
        except asyncio.TimeoutError:
            pass
        check("reconnect replay buffer", "fft-marker-42" in buf)

    async with httpx.AsyncClient(base_url=BASE) as ac:
        r = await ac.delete(f"/api/terminal/sessions/{sid}")
        check("DELETE session", r.json()["closed"] is True)
        r = await ac.get("/api/terminal/sessions")
        check("session removed", not any(s["session_id"] == sid for s in r.json()["sessions"]))


async def test_chat_sse(with_llm: bool) -> None:
    section("Agent chat + SSE")
    if not with_llm:
        print("  SKIP  (--with-llm не задано)")
        return
    async with httpx.AsyncClient(base_url=BASE, timeout=300) as ac:
        r = await ac.post("/api/agents/sessions")
        sid = r.json()["session_id"]
        check("POST /api/agents/sessions", bool(sid))

        events: list[dict] = []

        async def reader() -> None:
            async with ac.stream("GET", f"/api/agents/sessions/{sid}/stream") as resp:
                async for line in resp.aiter_lines():
                    if line.startswith("data: "):
                        evt = json.loads(line[6:])
                        events.append(evt)
                        if evt.get("type") == "done":
                            return

        reader_task = asyncio.create_task(reader())
        await asyncio.sleep(0.5)
        r = await ac.post(
            f"/api/agents/sessions/{sid}/chat/stream",
            json={"message": "Викличи інструмент list_board і коротко підсумуй стан дошки.", "role": "scout", "session_id": sid},
        )
        data = r.json()
        check("chat/stream reply non-empty", bool(data.get("reply")), str(data)[:200])
        try:
            await asyncio.wait_for(reader_task, timeout=30)
        except asyncio.TimeoutError:
            reader_task.cancel()
        types = {e.get("type") for e in events}
        check("SSE events received", "done" in types, str(types))
        if "tool_start" in types:
            check("SSE tool events", "tool_done" in types)
        r = await ac.get(f"/api/agents/sessions/{sid}/messages")
        msgs = r.json()["messages"]
        check("session history persisted", len(msgs) >= 2)


async def test_pipeline_run(c: httpx.Client, task_id: int, with_llm: bool) -> None:
    section("Kanban → Run agent → Pipeline")
    if not with_llm:
        print("  SKIP  (--with-llm не задано)")
        c.delete(f"/api/kanban/tasks/{task_id}")
        return
    r = c.post(f"/api/kanban/tasks/{task_id}/run", json={})
    data = r.json()
    check("POST /tasks/{id}/run", r.status_code == 200 and data.get("pipeline_id"), str(data))
    pid = data["pipeline_id"]
    r = c.get(f"/api/kanban/tasks/{task_id}")
    check("task → in_progress", r.json()["column"] == "in_progress")

    phases_seen: set[str] = set()
    deadline = time.time() + 600
    state = "running"
    while time.time() < deadline:
        r = c.get(f"/api/pipeline/{pid}/status")
        st = r.json()
        phases_seen.add(st["phase"])
        state = st["state"]
        if state in ("done", "failed", "cancelled") or st.get("pending_hitl"):
            break
        time.sleep(5)
    print(f"        phases={sorted(phases_seen)} state={state}")
    check("pipeline progressed beyond intake", bool(phases_seen - {"intake"}), str(phases_seen))

    if state == "awaiting_hitl":
        # Approve once and keep polling briefly
        r = c.post(f"/api/pipeline/{pid}/approve", json={"approved": True})
        check("HITL approve", r.status_code == 200)
        deadline = time.time() + 300
        while time.time() < deadline:
            st = c.get(f"/api/pipeline/{pid}/status").json()
            state = st["state"]
            if state in ("done", "failed", "cancelled", "awaiting_hitl"):
                break
            time.sleep(5)
    check("pipeline reached terminal/hitl state", state in ("done", "failed", "awaiting_hitl"), state)
    r = c.get(f"/api/kanban/tasks/{task_id}")
    col = r.json()["column"]
    check("task moved out of todo", col in ("in_progress", "in_review"), col)
    c.post(f"/api/pipeline/{pid}/cancel")
    c.delete(f"/api/kanban/tasks/{task_id}")


def main() -> int:
    with_llm = "--with-llm" in sys.argv
    c = httpx.Client(base_url=BASE, timeout=120)

    test_health(c)
    test_layout(c)
    asyncio.run(test_files(c))
    test_memory(c)
    pipeline_task_id = test_kanban(c)
    test_agents_config(c)
    test_prompts(c)
    asyncio.run(test_terminal())
    asyncio.run(test_chat_sse(with_llm))
    asyncio.run(test_pipeline_run(c, pipeline_task_id, with_llm))

    print(f"\n{'='*50}")
    print(f"PASS: {len(PASS)}   FAIL: {len(FAIL)}")
    for f in FAIL:
        print(f"  FAIL: {f}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
