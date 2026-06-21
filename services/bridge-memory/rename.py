"""Rename Memory notes + wikilink rewrite (mirror orchestrator app/memory/rename.py)."""
from __future__ import annotations

import re
from pathlib import Path

from naming import INDEX_NOTE, normalize_skill_title, skill_slug, slugify

_LINK_RE = re.compile(
    r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]+))?\]\]",
)


def _stem(note_id: str) -> str:
    return Path(note_id).name.replace(".md", "")


def _rewrite_wikilinks(memory_dir: Path, old_stem: str, new_stem: str) -> int:
    if old_stem == new_stem:
        return 0
    changed = 0
    for path in sorted(memory_dir.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        new_text = _LINK_RE.sub(
            lambda m: (
                f"[[{new_stem}|{m.group(2)}]]"
                if m.group(1).strip().replace(".md", "") == old_stem and m.group(2)
                else (f"[[{new_stem}]]" if m.group(1).strip().replace(".md", "") == old_stem else m.group(0))
            ),
            text,
        )
        new_text = new_text.replace(f"[[{old_stem}]]", f"[[{new_stem}]]")
        if new_text != text:
            path.write_text(new_text, encoding="utf-8")
            changed += 1
    return changed


def _unique_path(memory_dir: Path, stem: str) -> Path:
    path = memory_dir / f"{stem}.md"
    if not path.exists():
        return path
    n = 2
    while True:
        candidate = memory_dir / f"{stem}-{n}.md"
        if not candidate.exists():
            return candidate
        n += 1


def resolve_target_stem(note_id: str, new_note_id: str = "", title: str = "") -> str:
    old_stem = _stem(note_id)
    if new_note_id.strip():
        stem = _stem(new_note_id)
    elif title.strip():
        if old_stem.startswith("skill-") or title.upper().startswith("SKILL:"):
            stem = skill_slug(normalize_skill_title(title))
        else:
            stem = slugify(title)
    else:
        return ""
    if old_stem.startswith("skill-") and not stem.startswith("skill-"):
        stem = skill_slug(normalize_skill_title(title or stem))
    return stem[:64].strip("-")


def rename_note_file(
    memory_dir: Path,
    note_id: str,
    new_note_id: str = "",
    *,
    title: str = "",
    allow_suffix: bool = True,
) -> tuple[str, str | None]:
    old_stem = _stem(note_id)
    new_stem = resolve_target_stem(note_id, new_note_id, title)
    if not new_stem or new_stem == INDEX_NOTE:
        return note_id, "invalid new name (provide new_note_id or title)"
    if old_stem == new_stem:
        return f"{old_stem}.md", None

    src = memory_dir / f"{old_stem}.md"
    if not src.is_file():
        return note_id, f"note not found: {note_id}"

    dst = memory_dir / f"{new_stem}.md"
    if dst.exists() and dst.resolve() != src.resolve():
        if not allow_suffix:
            return note_id, f"target exists: {new_stem}.md"
        dst = _unique_path(memory_dir, new_stem)
    new_stem = dst.stem

    src.rename(dst)
    _rewrite_wikilinks(memory_dir, old_stem, new_stem)
    return f"{new_stem}.md", None
