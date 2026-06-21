#!/usr/bin/env python3
"""E2E smoke tests for vector memory + dev pipeline modules."""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "orchestrator"))

_ws = tempfile.mkdtemp(prefix="hiveade-ws-")
_mem = tempfile.mkdtemp(prefix="hiveade-mem-")
_db = str(Path(tempfile.mkdtemp()) / "test.db")

# Примусово — не setdefault (shell/.env можуть мати EMBEDDING_OFFLINE=false)
os.environ["HIVEADE_E2E"] = "1"
os.environ["EMBEDDING_OFFLINE"] = "true"
os.environ["EMBEDDING_DIMS"] = "64"
os.environ["HIVEADE_WORKSPACE"] = _ws
os.environ["MEMORY_DIR"] = _mem
os.environ["HIVEADE_DB"] = _db
os.environ["VECTOR_MEMORY_ENABLED"] = "true"

TEST_TIMEOUT_SECONDS = 30


def test_vector_store_reindex_and_search() -> None:
    from app.memory.vector_store import VectorMemoryStore

    mem_dir = os.environ["MEMORY_DIR"]
    note_path = Path(mem_dir) / "test-note.md"
    note_path.write_text(
        "---\ntitle: Test Note\ntags: research\n---\n\n# Test\n\nPython asyncio patterns for HiveADE.\n",
        encoding="utf-8",
    )
    store = VectorMemoryStore(db_path=os.environ["HIVEADE_DB"], memory_dir=mem_dir)
    assert store.reindex_note("test-note.md")
    hits = store.hybrid_search("asyncio python", limit=5)
    assert "test-note.md" in hits


def test_dev_intent_and_scope() -> None:
    from app.agents.intent import DevIntent, classify_dev_intent
    from app.pipeline.dev.plan_gates import dev_pipeline_state

    assert classify_dev_intent("Створи калькулятор web app") == DevIntent.APP_NEW
    assert classify_dev_intent("Додай кнопку в apps/foo") == DevIntent.APP_PATCH
    dev_pipeline_state.reset_for_message("s1", "Створи todo app")
    assert dev_pipeline_state.phase("s1") == "plan"
    ok = dev_pipeline_state.parse_scope_from_text(
        "s1",
        '{"allowed_files": ["apps/todo/src/app.js"], "rationale": "ui button"}',
    )
    assert ok
    assert dev_pipeline_state.phase("s1") == "implement"


def test_project_map_tool() -> None:
    from app.config import settings
    from app.sandbox.web_app_projects import init_web_app_project
    from app.workspace.project_map import get_project_map

    root = Path(settings.hiveade_workspace)
    result = init_web_app_project(root, slug="e2e-test", project_type="app-generic", title="E2E")
    assert "error" not in result
    mapped = get_project_map(path="apps/e2e-test")
    assert "e2e-test" in mapped or "files" in mapped


def main() -> int:
    tests = [
        test_vector_store_reindex_and_search,
        test_dev_intent_and_scope,
        test_project_map_tool,
    ]
    failed = 0
    for fn in tests:
        started = time.monotonic()
        try:
            fn()
            elapsed = time.monotonic() - started
            if elapsed > TEST_TIMEOUT_SECONDS:
                failed += 1
                print(f"FAIL {fn.__name__}: exceeded {TEST_TIMEOUT_SECONDS}s ({elapsed:.1f}s)")
            else:
                print(f"OK  {fn.__name__} ({elapsed:.2f}s)")
        except Exception as exc:
            failed += 1
            import traceback

            print(f"FAIL {fn.__name__}: {exc}")
            traceback.print_exc()
    print(f"{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
