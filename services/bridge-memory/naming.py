"""Slug/title rules for Memory notes (keep in sync with orchestrator app/memory/naming.py)."""
from __future__ import annotations

import re

SKILL_PREFIX = "skill-"
MAX_SLUG_LEN = 64
MAX_SKILL_TITLE_LEN = 60

_SLUG_CLEAN = re.compile(r"[^\w\s-]", re.UNICODE)


def slugify(text: str, *, max_len: int = MAX_SLUG_LEN) -> str:
    s = _SLUG_CLEAN.sub("", text.lower())
    s = re.sub(r"[-\s]+", "-", s).strip("-")
    return (s[:max_len] if s else "note")


def skill_slug(title: str) -> str:
    raw = title.removeprefix("SKILL:").strip()
    core = slugify(raw)
    if core.startswith("skill-"):
        return core[:MAX_SLUG_LEN]
    if core == "note":
        return f"{SKILL_PREFIX}unnamed"[:MAX_SLUG_LEN]
    return f"{SKILL_PREFIX}{core}"[:MAX_SLUG_LEN]


def normalize_skill_title(title: str) -> str:
    t = title.strip()
    if t.upper().startswith("SKILL:"):
        t = t[6:].strip()
    if not t:
        t = "unnamed-trigger → fix"
    if len(t) > MAX_SKILL_TITLE_LEN:
        t = t[: MAX_SKILL_TITLE_LEN - 1].rstrip() + "…"
    return f"SKILL: {t}"


def note_slug(title: str, *, tags: str = "") -> str:
    tag_set = {t.strip().lower() for t in tags.split(",") if t.strip()}
    if "skill" in tag_set or title.strip().upper().startswith("SKILL:"):
        return skill_slug(title)
    return slugify(title)
