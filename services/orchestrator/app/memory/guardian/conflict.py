"""Optimistic locking: guardian_hash у frontmatter."""
from __future__ import annotations

import hashlib
import re

from app.config import settings
from app.memory import parser as mp
from app.memory.guardian.store import _guardian_store

_HASH_RE = re.compile(r"^guardian_hash:\s*(.+)$", re.MULTILINE)


def content_fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def read_guardian_hash(text: str) -> str:
    m = _HASH_RE.search(text)
    return m.group(1).strip() if m else ""


def write_guardian_hash(text: str, digest: str) -> str:
    line = f"guardian_hash: {digest}\n"
    if _HASH_RE.search(text):
        return _HASH_RE.sub(f"guardian_hash: {digest}", text, count=1)
    if text.startswith("---"):
        end = text.find("---", 3)
        if end != -1:
            return text[:end] + line + text[end:]
    return f"---\n{line}---\n\n{text}"


def check_conflict(note: mp.ParsedNote) -> bool:
    """True якщо агент змінив нотатку після останнього Guardian hash."""
    if not settings.memory_guardian_conflict_detection:
        return False
    stored = _guardian_store.note_hash(note.note_id)
    if not stored:
        return False
    fm_hash = read_guardian_hash(note.raw)
    current = content_fingerprint(note.raw)
    if fm_hash and fm_hash != stored and fm_hash != current:
        return True
    if stored != current and _guardian_store.is_in_cooldown_for_note(note):
        row = _guardian_store._row(note.note_id)
        if row and row["touch_source"] == "agent":
            return True
    return False


def stamp_after_guardian(note: mp.ParsedNote, *, dry_run: bool = False) -> None:
    if dry_run:
        return
    digest = content_fingerprint(note.path.read_text(encoding="utf-8"))
    text = note.path.read_text(encoding="utf-8")
    note.path.write_text(write_guardian_hash(text, digest), encoding="utf-8")
    _guardian_store.set_note_hash(note.note_id, digest)


def handle_conflict(note: mp.ParsedNote) -> None:
    """Skip + re-touch + enqueue L1."""
    _guardian_store.touch_note(note.note_id, content_hash=content_fingerprint(note.raw), source="conflict")
    _guardian_store.set_note_state(note.note_id, "pending")
