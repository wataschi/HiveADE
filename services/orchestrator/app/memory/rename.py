"""Перейменування нотаток Memory + оновлення wikilinks (спільна логіка з bridge-memory/rename.py)."""
from __future__ import annotations

import re
from pathlib import Path

from app.memory import parser as mp
from app.memory.naming import INDEX_NOTE, normalize_skill_title, note_slug, skill_slug, slugify

_LINK_RE = re.compile(
    r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]+))?\]\]",
)


def expected_stem(note: mp.ParsedNote) -> str:
    """Канонічний stem файлу з title/tags (H1 має пріоритет для скілів)."""
    if note.path.stem == INDEX_NOTE:
        return INDEX_NOTE
    if note.is_skill:
        return skill_slug(mp.effective_skill_title(note))
    canonical = mp.effective_note_title(note)
    if canonical.strip():
        tags = ",".join(note.tags)
        return note_slug(canonical, tags=tags)
    if note.title.strip():
        tags = ",".join(note.tags)
        return note_slug(note.title, tags=tags)
    return note.path.stem


def _stem(note_id: str) -> str:
    return Path(note_id).name.replace(".md", "")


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


def _rewrite_wikilinks(memory_dir: Path, old_stem: str, new_stem: str) -> int:
    """Замінити [[old]] на [[new]] у всіх .md; повертає кількість змінених файлів."""
    if old_stem == new_stem:
        return 0
    changed = 0
    for path in sorted(memory_dir.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        new_text = text

        def repl(m: re.Match[str]) -> str:
            target = m.group(1).strip().replace(".md", "")
            if target != old_stem:
                return m.group(0)
            label = m.group(2)
            if label:
                return f"[[{new_stem}|{label}]]"
            return f"[[{new_stem}]]"

        new_text = _LINK_RE.sub(repl, new_text)
        # skills-index: - [[old]] — title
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


def rename_note_file(
    memory_dir: Path,
    note_id: str,
    new_stem: str,
    *,
    allow_suffix: bool = True,
) -> tuple[str, str | None]:
    """Перейменувати файл. Повертає (new_note_id, error|None)."""
    old_stem = _stem(note_id)
    new_stem = new_stem.replace(".md", "").strip("-")
    if not new_stem or new_stem == INDEX_NOTE:
        return note_id, "invalid new name"
    if old_stem == new_stem:
        return f"{old_stem}.md", None

    if not new_stem.startswith("skill-") and old_stem.startswith("skill-"):
        from app.memory.naming import skill_slug, normalize_skill_title

        new_stem = skill_slug(normalize_skill_title(new_stem.replace("-", " ")))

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
