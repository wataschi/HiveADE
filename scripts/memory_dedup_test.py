"""Офлайн-тест dedup при create_note (без LLM)."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp(prefix="hiveade-dedup-test-"))
os.environ["HIVEADE_DB"] = str(_tmp / "test.db")
os.environ["MEMORY_DIR"] = str(_tmp / "memory")
os.environ["EMBEDDING_OFFLINE"] = "true"
os.environ["VECTOR_MEMORY_ENABLED"] = "true"
os.environ["MEMORY_CREATE_DEDUP_ENABLED"] = "true"
os.environ["MEMORY_CREATE_DEDUP_AI_ENABLED"] = "false"
os.environ["MEMORY_CREATE_DEDUP_BLOCK_THRESHOLD"] = "0.70"
os.environ["MEMORY_GUARDIAN_DUPLICATE_THRESHOLD"] = "0.65"

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "orchestrator"))

from app.memory.local_api import call_tool  # noqa: E402
from app.memory.vector_store import vector_store  # noqa: E402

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


def main() -> int:
    mem = Path(os.environ["MEMORY_DIR"])
    mem.mkdir(parents=True, exist_ok=True)

    existing = mem / "research-uah-forecast.md"
    existing.write_text(
        "---\ntitle: UAH Forecast\ntags: research\n---\n\n"
        "# UAH Forecast\n\nКурс гривні: базовий сценарій 42 UAH/USD.\n",
        encoding="utf-8",
    )
    vector_store.reindex_all()

    result = call_tool(
        "create_note",
        {
            "title": "UAH Forecast update",
            "content": "# UAH Forecast\n\nКурс гривні: базовий сценарій 42 UAH/USD. Додатковий ризик девальвації.",
            "tags": "research",
        },
    )
    check("dedup: merges or hints", "research-uah-forecast" in result, result)
    note_count = len(list(mem.glob("research-uah*.md")))
    check("dedup: no extra duplicate file", note_count == 1, f"count={note_count}")

    before = len(list(mem.glob("*.md")))
    forced = call_tool(
        "create_note",
        {
            "title": "UAH side note",
            "content": "Окремий сценарій.",
            "tags": "research",
            "force_create": True,
        },
    )
    check("force_create: new file", ".md" in forced, forced)
    check("force_create: file count increased", len(list(mem.glob("*.md"))) == before + 1)

    print(f"\n{PASSED} passed, {FAILED} failed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    raise SystemExit(main())
