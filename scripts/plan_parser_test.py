"""Тест парсера плану (app/chat/plan_parser.py)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "orchestrator"))

from app.chat.plan_parser import parse_task_plan  # noqa: E402

SAMPLE = """## Summary
Зроблено: проаналізовано скіли.
Блокери: guardian.

## План (оновлений)
✅ Виявити дублікати та проблемні скіли
✅ Виконати масове перейменування
⏳ Запустити Memory Guardian
"""

failed = 0
plan = parse_task_plan(SAMPLE)
assert plan["total"] == 3, plan
assert plan["done_count"] == 2, plan
assert plan["items"][2]["status"] == "active", plan
assert "guardian" in (plan["summary"] or "").lower(), plan
print("OK  parse sample plan")

empty = parse_task_plan("просто текст без плану")
assert empty["total"] == 0, empty
print("OK  empty text")

checkbox = parse_task_plan("## План\n- [x] done\n- [ ] todo\n")
assert checkbox["items"][0]["status"] == "done", checkbox
assert checkbox["items"][1]["status"] == "active", checkbox
print("OK  checkbox plan")

print("\nPASS" if not failed else "\nFAIL")
sys.exit(1 if failed else 0)
