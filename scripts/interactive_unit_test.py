"""Offline unit tests for interactive chat mode (no LLM/server).

Run in container:
    docker compose exec orchestrator python /app/scripts/interactive_unit_test.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp(prefix="hiveade-interactive-test-"))
os.environ.setdefault("HIVEADE_DB", str(_tmp / "test.db"))
os.environ.setdefault("HIVEADE_WORKSPACE", str(_tmp / "workspace"))
os.environ.setdefault("MEMORY_DIR", str(_tmp / "memory"))
os.environ.setdefault("KANBAN_DB", str(_tmp / "kanban.db"))

sys.path.insert(0, "/app")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "orchestrator"))

from app.agents.context_compress import build_session_summary  # noqa: E402
from app.agents.intent import (  # noqa: E402
    ChatMode,
    classify_intent,
    is_web_app_request,
    sampling_for_mode,
    split_thinking_content,
)
from app.agents.interactive_middleware import trim_tool_result  # noqa: E402
from app.security.output_guard import validate_text_output  # noqa: E402
from app.sandbox.artifacts import artifact_store, execute_artifact_tool  # noqa: E402
from app.sandbox.web_app_tools import execute_web_app_tool  # noqa: E402
from app.sessions.store import session_store  # noqa: E402
from app.workspace.files import delete_file, patch_file, read_file_range  # noqa: E402

PASSED = 0
FAILED = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"  OK  {name}")
    else:
        FAILED += 1
        print(f"FAIL  {name} {detail}")


def test_llm_thinking_mode() -> None:
    from app.config import settings
    from app.llm.thinking import merge_thinking_extra_body, should_disable_thinking

    old = settings.llm_thinking_mode
    settings.llm_thinking_mode = "tools_off"
    check("tools_off + tools", should_disable_thinking(tools=[{}], interactive=True))
    check("tools_off interactive", should_disable_thinking(tools=None, interactive=True))
    settings.llm_thinking_mode = "research_on"
    check("research_on agent", should_disable_thinking(tools=None, interactive=True, research_mode=False))
    check("research_on pipeline", not should_disable_thinking(tools=None, interactive=True, research_mode=True))
    settings.llm_thinking_mode = old
    body = merge_thinking_extra_body(None, disable_thinking=True)
    check("extra_body thinking off", body and body.get("chat_template_kwargs", {}).get("enable_thinking") is False)
    check("continue_assistant final turn", body and body.get("continue_assistant_turn") is True)
    tool_body = merge_thinking_extra_body(None, disable_thinking=True, tool_round=True)
    check("no continue_assistant tool round", tool_body and "continue_assistant_turn" not in tool_body)
    from app.llm.thinking import messages_for_thinking_control

    tool_msgs = [{"role": "user", "content": "hi"}, {"role": "tool", "content": "x", "tool_call_id": "1"}]
    check(
        "no prefill after tool",
        len(messages_for_thinking_control(tool_msgs, disable_thinking=True, tool_round=True)) == 2,
    )
    user_msgs = [{"role": "user", "content": "hi"}]
    check(
        "prefill before reply",
        len(messages_for_thinking_control(user_msgs, disable_thinking=True, tool_round=False)) == 2,
    )


def test_reasoning_loop_guard() -> None:
    from app.agents.reasoning_guard import detect_reasoning_loop

    looped = "\n".join(["Step 1: Read index.html.\nLet's execute."] * 8)
    check("detects step1 loop", detect_reasoning_loop(looped))
    check("short ok", not detect_reasoning_loop("## План\n1. init chess-2p"))


def test_web_app_plan_gate() -> None:
    from app.sandbox.web_app_plan import (
        advance_after_blocked_write,
        looks_like_code_dump,
        preflight_block_tool,
        should_require_plan,
        web_app_plan_state,
    )

    check("new game needs plan", should_require_plan("Напиши гру в шахи для двох"))
    check("fix skips plan", not should_require_plan("Виправ chess — verify failed, немає дошки"))
    check("bundle preview skips plan", not should_require_plan("Збери превʼю"))
    web_app_plan_state.reset_for_user_message("test-sid", "Напиши калькулятор html")
    check("blocks init in phase 1", preflight_block_tool("test-sid", "init_web_app_project") is not None)
    blocked = preflight_block_tool(
        "test-sid",
        "init_web_app_project",
        {"slug": "kanban-board", "title": "Kanban", "type": "app-generic"},
    )
    check("blocked init mentions slug", blocked and "kanban-board" in blocked)
    inject = advance_after_blocked_write(
        "test-sid",
        "init_web_app_project",
        {"slug": "kanban-board", "title": "Kanban", "type": "app-generic"},
    )
    check("advance after blocked init", inject and "init_web_app_project" in inject)
    check("phase executing after advance", web_app_plan_state.phase("test-sid") == "executing")
    check("detects code fence", looks_like_code_dump("```html\n" + "x" * 200))
    check("allows short text", not looks_like_code_dump("## План\n1. init"))
    check("allows search in phase 1", preflight_block_tool("test-sid", "search_code") is None)
    web_app_plan_state.mark_executing("test-sid")
    check("allows init in phase 2", preflight_block_tool("test-sid", "init_web_app_project") is None)
    web_app_plan_state.clear("test-sid")


def test_web_app_stuck_nudge() -> None:
    from app.sandbox.web_app_plan import (
        nudge_for_empty_tool_turn,
        web_app_plan_state,
    )

    web_app_plan_state.reset_for_user_message("nudge-sid", "Напиши калькулятор html")
    check(
        "plan nudge after list only",
        nudge_for_empty_tool_turn("nudge-sid", ["list_web_app_projects"]) is not None,
    )
    web_app_plan_state.mark_executing("nudge-sid")
    check(
        "execute nudge",
        "init_web_app_project" in (nudge_for_empty_tool_turn("nudge-sid", ["search_code"]) or ""),
    )
    check(
        "no nudge after write",
        nudge_for_empty_tool_turn("nudge-sid", ["patch_file"]) is None,
    )
    web_app_plan_state.clear("nudge-sid")


def test_intent_classifier() -> None:
    check("fast: search query", classify_intent("знайди нотатку про деплой") is ChatMode.FAST)
    check("fast: kanban card not app", not is_web_app_request("створи задачу в kanban для деплою"))
    check("analytical: debug", classify_intent("fix this python traceback") is ChatMode.ANALYTICAL)
    check("analytical: chess game", classify_intent("Напиши гру в шахи для 2 гравців") is ChatMode.ANALYTICAL)
    check("web app suffix", is_web_app_request("Напиши гру в шахи"))
    check("kanban web app", is_web_app_request("Напиши канбан дошку інтерактивну"))
    check("todo generic", is_web_app_request("Створи todo-лист з localStorage"))
    check("multi-file", is_web_app_request("Зроби мультифайловий додаток з трьома js модулями"))
    check("script app", is_web_app_request("Напиши додаток зі скриптами для аналізу CSV"))
    check("analytical: code fence", classify_intent("```python\nprint(1)\n```") is ChatMode.ANALYTICAL)
    fast_sampling = sampling_for_mode(ChatMode.FAST)
    check("fast sampling temperature", fast_sampling.get("temperature") == 0.7)
    analytical_sampling = sampling_for_mode(ChatMode.ANALYTICAL)
    check("analytical presence_penalty", analytical_sampling.get("presence_penalty") == 0.0)


def test_split_thinking() -> None:
    think_open = "<" + "think" + ">"
    think_close = "</" + "think" + ">"
    raw = f"{think_open}internal{think_close}\nHello user"
    thinking, visible = split_thinking_content(raw)
    check("thinking extracted", "internal" in thinking)
    check("visible reply", visible == "Hello user")


def test_patch_and_range() -> None:
    root = Path(os.environ["HIVEADE_WORKSPACE"])
    root.mkdir(parents=True, exist_ok=True)
    sample = root / "sample.txt"
    sample.write_text("alpha\nbeta\ngamma", encoding="utf-8")

    ranged = json.loads(read_file_range(root, "sample.txt", offset=6, limit=4))
    check("read_file_range content", ranged.get("content") == "beta")
    check("read_file_range total", ranged.get("total_chars") == 16)

    ok = patch_file(root, "sample.txt", "beta", "BETA")
    check("patch_file ok", ok.startswith("patched"))
    check("patch_file applied", "BETA" in sample.read_text(encoding="utf-8"))

    ambiguous = patch_file(root, "sample.txt", "a", "x")
    check("patch ambiguous", ambiguous.startswith("ERROR"))


def test_artifact_store() -> None:
    raw = execute_artifact_tool(
        "render_web_app",
        {"html": "<h1 id='t'>Hi</h1>", "title": "Demo", "app_id": "demo-app"},
    )
    data = json.loads(raw)
    check("artifact json", "app_id" in data and "url" in data)
    item = artifact_store.get(data["app_id"])
    check("artifact stored", item is not None and "postMessage" in item.html)
    check("artifact title", item is not None and item.title == "Demo")

    raw2 = execute_artifact_tool(
        "render_web_app",
        {"html": "<h1 id='t'>Hi v2</h1>", "title": "Demo", "app_id": "demo-app"},
    )
    data2 = json.loads(raw2)
    check("artifact same id on update", data2["app_id"] == data["app_id"])
    check("artifact replaced flag", data2.get("replaced") is True)
    item2 = artifact_store.get(data2["app_id"])
    check("artifact v2 stored", item2 is not None and "Hi v2" in item2.html)

    raw_patch = execute_artifact_tool(
        "patch_web_app",
        {"app_id": data2["app_id"], "search": "Hi v2", "replace": "Hi patched"},
    )
    patch_data = json.loads(raw_patch)
    check("patch json", patch_data.get("patched") is True)
    item3 = artifact_store.get(patch_data["app_id"])
    check("patch applied", item3 is not None and "Hi patched" in item3.html and "Hi v2" not in item3.html)

    raw3 = execute_artifact_tool(
        "render_web_app",
        {"html": "<p>session a</p>", "title": "S"},
        session_id="chat-1",
    )
    raw4 = execute_artifact_tool(
        "render_web_app",
        {"html": "<p>session b</p>", "title": "S"},
        session_id="chat-1",
    )
    d3, d4 = json.loads(raw3), json.loads(raw4)
    check("session same slot", d3["app_id"] == d4["app_id"])
    check("session content updated", "session b" in artifact_store.get(d4["app_id"]).html)

    listed = artifact_store.list_active()
    check("list includes demo app", any(a["app_id"] == patch_data["app_id"] for a in listed))
    check("list includes session app", any(a["app_id"] == d4["app_id"] for a in listed))

    stop_raw = execute_artifact_tool("stop_web_app", {"app_id": patch_data["app_id"]})
    stop_data = json.loads(stop_raw)
    check("stop_web_app ok", stop_data.get("stopped") is True)
    listed2 = artifact_store.list_active()
    check("demo app removed from list", not any(a["app_id"] == patch_data["app_id"] for a in listed2))
    check("list_servers session artifact", any(a["app_id"] == d4["app_id"] for a in listed2))
    check("artifact entry shape", listed2[0].get("kind") == "artifact" and "url" in listed2[0])

    check("artifact delete", artifact_store.delete(d4["app_id"]))
    check("artifact gone", artifact_store.get(d4["app_id"]) is None)
    check("list empty after delete", not artifact_store.list_active())


def test_web_app_projects() -> None:
    root = Path(os.environ["HIVEADE_WORKSPACE"])
    raw_init = execute_web_app_tool(
        "init_web_app_project",
        {
            "slug": "chess-two-player",
            "type": "game-chess",
            "title": "Шахи для двох",
            "app_id": "chess-two-player",
        },
    )
    init = json.loads(raw_init)
    check("init project slug", init.get("slug") == "chess-two-player")
    check("init project path", init.get("path") == "apps/chess-two-player")
    proj_md = root / "apps" / "chess-two-player" / "PROJECT.md"
    check("PROJECT.md exists", proj_md.is_file())
    check("src/index.html exists", (root / "apps" / "chess-two-player" / "src" / "index.html").is_file())
    check("shared dom-ready seeded", (root / "apps" / "_shared" / "dom-ready.js").is_file())

    raw_bundle = execute_web_app_tool(
        "bundle_web_app",
        {"app_id": "chess-two-player"},
        session_id="test-session",
    )
    bundle = json.loads(str(raw_bundle).split("\n\n[")[0])
    check("bundle url", "url" in bundle and bundle.get("html_bundled") is True)
    check("bundle path", bundle.get("path") == "apps/chess-two-player")
    item = artifact_store.get("chess-two-player")
    check("artifact after bundle", item is not None and "board" in item.html.lower())
    check("bundle has verify fields", "verified" in bundle and "verify_iteration" in bundle)

    raw_get = execute_web_app_tool(
        "get_web_app",
        {"app_id": "chess-two-player", "path": "src/game.js", "limit": 2000},
    )
    got = json.loads(raw_get)
    check("get_web_app content", "render" in str(got.get("content", "")).lower() or "error" not in got)

    raw_list = execute_web_app_tool("list_web_app_projects", {})
    listed = json.loads(raw_list)
    check("list projects", any(p.get("app_id") == "chess-two-player" for p in listed.get("projects", [])))


def test_context_summary() -> None:
    sid = session_store.create_session("test-client", "operator")
    session_store.append_message(sid, "user", "Build a timer app")
    session_store.append_message(
        sid,
        "tool",
        json.dumps(
            {"tool": "write_file", "args": {"path": "app.html"}, "result": "wrote app.html"},
            ensure_ascii=False,
        ),
    )
    summary = build_session_summary(sid)
    check("summary mentions goal", "timer" in summary.lower())
    check("summary mentions file", "app.html" in summary)


def test_output_guard_allows_script_in_fences() -> None:
    html = "```html\n<script>alert(1)</script>\n```\nГра готова — натисніть ▶"
    ok, reason = validate_text_output(html)
    check("script in fence allowed", ok, reason)
    ok2, reason2 = validate_text_output("<script>alert(1)</script> short note")
    check("script outside fence allowed (UI sanitizes)", ok2, reason2)


def test_trim_tool_result() -> None:
    long_out = "x" * 5000
    trimmed = trim_tool_result("run_command", long_out)
    check("trimmed shorter", len(trimmed) < len(long_out))
    check("trim marker", "[trimmed:" in trimmed)


async def test_parallel_tool_gather() -> None:
    calls: list[str] = []

    async def fake_execute(_host, tool_name, _args, **_kw):
        calls.append(tool_name)
        await asyncio.sleep(0.05)
        return f"ok:{tool_name}"

    async def run_parallel(names: list[str]) -> list[str]:
        results = await asyncio.gather(*[fake_execute(None, n, {}) for n in names])
        return list(results)

    out = await run_parallel(["read_file", "list_files"])
    check("parallel gather count", len(out) == 2)
    check("parallel gather order preserved", out[0].endswith("read_file"))


def test_delete_path() -> None:
    root = Path(os.environ["HIVEADE_WORKSPACE"])
    root.mkdir(parents=True, exist_ok=True)
    nested = root / "apps" / "tmp-del" / "src"
    nested.mkdir(parents=True)
    (nested / "a.js").write_text("x", encoding="utf-8")
    out = delete_file(root, "apps/tmp-del")
    check("delete directory", out.startswith("deleted directory"))
    check("directory gone", not (root / "apps" / "tmp-del").exists())
    f = root / "solo.txt"
    f.write_text("y", encoding="utf-8")
    out2 = delete_file(root, "solo.txt")
    check("delete file", out2.startswith("deleted solo"))
    check("file gone", not f.exists())


def main() -> int:
    print("interactive_unit_test.py")
    test_intent_classifier()
    test_llm_thinking_mode()
    test_reasoning_loop_guard()
    test_web_app_plan_gate()
    test_web_app_stuck_nudge()
    test_split_thinking()
    test_patch_and_range()
    test_artifact_store()
    test_web_app_projects()
    test_context_summary()
    test_output_guard_allows_script_in_fences()
    test_trim_tool_result()
    test_delete_path()
    asyncio.run(test_parallel_tool_gather())
    print(f"\n{PASSED} passed, {FAILED} failed")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
