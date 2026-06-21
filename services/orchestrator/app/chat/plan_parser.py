"""Parse ## План / ## Summary blocks from agent replies for UI checklist."""
from __future__ import annotations

import re
from typing import Any, Literal

PlanStatus = Literal["done", "active", "pending"]

_PLAN_SECTION = re.compile(
    r"(?is)(?:^|\n)##\s*План[^\n]*\n(.*?)(?=\n##\s|\Z)"
)
_SUMMARY_SECTION = re.compile(
    r"(?is)(?:^|\n)##\s*Summary[^\n]*\n(.*?)(?=\n##\s|\Z)"
)
_PLAN_HEADER = re.compile(r"^##\s*План", re.I)
_SECTION_HEADER = re.compile(r"^##\s")


def _clean_item_text(raw: str) -> str:
    text = raw.strip()
    text = re.sub(r"^[-*•]\s+", "", text)
    text = re.sub(r"^\d+\.\s+", "", text)
    return text.strip()


def _parse_plan_line(line: str) -> dict[str, str] | None:
    s = line.strip()
    if not s or s.startswith("#"):
        return None

    status: PlanStatus = "pending"
    text = s

    if s.startswith("✅"):
        status = "done"
        text = _clean_item_text(s[1:])
    elif s.startswith("⏳"):
        status = "active"
        text = _clean_item_text(s[1:])
    elif re.match(r"^-\s*\[x\]", s, re.I):
        status = "done"
        text = _clean_item_text(re.sub(r"^-\s*\[x\]\s*", "", s, flags=re.I))
    elif re.match(r"^-\s*\[\s\]", s):
        status = "pending"
        text = _clean_item_text(re.sub(r"^-\s*\[\s\]\s*", "", s))
    elif s.startswith(("- ", "* ", "• ")):
        text = _clean_item_text(s)
    elif re.match(r"^\d+\.\s+", s):
        text = _clean_item_text(s)
    else:
        return None

    if not text:
        return None
    return {"text": text, "status": status}


def _lines_to_items(block: str) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for line in block.splitlines():
        item = _parse_plan_line(line)
        if item:
            items.append(item)
    return items


def parse_task_plan(text: str) -> dict[str, Any]:
    """Return structured plan for SSE plan_update events."""
    if not (text or "").strip():
        return {"items": [], "summary": None, "done_count": 0, "total": 0}

    summary: str | None = None
    sm = _SUMMARY_SECTION.search(text)
    if sm:
        raw = sm.group(1).strip()
        summary = raw[:600] if raw else None

    items: list[dict[str, str]] = []
    pm = _PLAN_SECTION.search(text)
    if pm:
        items = _lines_to_items(pm.group(1))
    else:
        in_plan = False
        for line in text.splitlines():
            if _PLAN_HEADER.match(line.strip()):
                in_plan = True
                continue
            if in_plan and _SECTION_HEADER.match(line.strip()):
                break
            if in_plan:
                item = _parse_plan_line(line)
                if item:
                    items.append(item)

    # Якщо немає явних маркерів — перший pending стає active.
    if items and not any(i["status"] == "active" for i in items):
        for item in items:
            if item["status"] == "pending":
                item["status"] = "active"
                break

    done_count = sum(1 for i in items if i["status"] == "done")
    return {
        "items": items,
        "summary": summary,
        "done_count": done_count,
        "total": len(items),
    }
