"""Skill-нотатки в BridgeMemory: створення, читання інструкцій, звʼязки.

Оркестратор має прямий доступ до memory-каталогу (volume /data/memory),
тож нотатки пишуться у форматі bridge-memory напряму. Нотатка — канонічне
джерело інструкції скіла: користувач редагує/видаляє її в Memory-панелі,
і зміни одразу впливають на хінти в чаті.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

from app.config import settings
from app.memory.naming import normalize_skill_title, skill_slug

SKILL_PREFIX = "skill-"
INDEX_NOTE = "skills-index"
INSTRUCTION_HEADER = "## Інструкція"
LINKS_HEADER = "## Звʼязки"

_LINK_RE = re.compile(r"\[\[([^\]|#]+)(?:[#|][^\]]*)?\]\]")
_SECTION_RE = re.compile(r"^##\s+", re.MULTILINE)


def _dir() -> Path:
    d = Path(settings.memory_dir)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def note_path(note_id: str) -> Path:
    name = note_id if note_id.endswith(".md") else f"{note_id}.md"
    return _dir() / Path(name).name


def _strip_frontmatter(text: str) -> str:
    if text.startswith("---"):
        end = text.find("---", 3)
        if end != -1:
            return text[end + 3 :].lstrip("\n")
    return text


def _ensure_index() -> None:
    p = note_path(INDEX_NOTE)
    if p.exists():
        return
    body = (
        f"---\ntitle: Skills Index\ncreated: {_now()}\ntags: skill, index\n---\n\n"
        "# Skills Index\n\n"
        "Автоматично вивчені скіли (error→fix). Кожен скіл — окрема нотатка,\n"
        "яку можна редагувати або видалити: текст розділу «Інструкція»\n"
        "інʼєктується агенту в контекст при повторі схожої помилки.\n\n"
        "## Скіли\n"
    )
    p.write_text(body, encoding="utf-8")


def _append_line(note_id: str, line: str) -> None:
    p = note_path(note_id)
    if not p.exists():
        return
    with p.open("a", encoding="utf-8") as f:
        f.write(line)


def create_skill_note(
    *,
    title: str,
    instruction: str,
    error_core: str,
    error_kind: str,
    tool: str,
    related_note_ids: list[str] | None = None,
) -> str:
    """Створити skill-нотатку зі звʼязками; повертає note_id (filename.md)."""
    _ensure_index()
    title = normalize_skill_title(title).removeprefix("SKILL:").strip()
    base = skill_slug(f"SKILL: {title}")
    path = _dir() / f"{base}.md"
    n = 1
    while path.exists():
        path = _dir() / f"{base}-{n}.md"
        n += 1
    name = path.stem

    tags = ", ".join(t for t in ("skill", error_kind, tool) if t)
    link_lines = [f"- [[{INDEX_NOTE}]]"]
    related = [r for r in (related_note_ids or []) if r]
    for rel in related:
        link_lines.append(f"- [[{rel.replace('.md', '')}]]")

    body = (
        f"---\ntitle: SKILL: {title}\ncreated: {_now()}\ntags: {tags}\n---\n\n"
        f"# SKILL: {title}\n\n"
        f"**Помилка:** `{error_core}`\n\n"
        f"**Інструмент:** `{tool}`\n\n"
        f"{INSTRUCTION_HEADER}\n\n"
        f"{instruction}\n\n"
        f"{LINKS_HEADER}\n\n" + "\n".join(link_lines) + "\n"
    )
    path.write_text(body, encoding="utf-8")

    _append_line(INDEX_NOTE, f"- [[{name}]] — {title}\n")
    for rel in related:
        _append_line(rel, f"- [[{name}]]\n")
    from app.memory.hooks import reindex_note_sync

    reindex_note_sync(path.name)
    return path.name


def update_instruction(note_id: str, instruction: str) -> bool:
    """Оновити розділ «Інструкція» у skill-нотатці (авто-оновлення з error→fix)."""
    p = note_path(note_id)
    if not p.exists():
        return False
    text = p.read_text(encoding="utf-8")
    body = _strip_frontmatter(text)
    idx = body.find(INSTRUCTION_HEADER)
    if idx == -1:
        return False
    section_start = idx + len(INSTRUCTION_HEADER)
    m = _SECTION_RE.search(body[section_start:])
    section_end = section_start + m.start() if m else len(body)
    new_body = (
        body[:section_start]
        + "\n\n"
        + instruction.strip()
        + "\n\n"
        + body[section_end:].lstrip("\n")
    )
    if text.startswith("---"):
        end = text.find("---", 3)
        if end != -1:
            p.write_text(text[: end + 3] + "\n" + new_body, encoding="utf-8")
            from app.memory.hooks import reindex_note_sync

            reindex_note_sync(p.name)
            return True
    p.write_text(new_body, encoding="utf-8")
    from app.memory.hooks import reindex_note_sync

    reindex_note_sync(p.name)
    return True


def read_instruction(note_id: str) -> str | None:
    """Текст розділу «Інструкція» (або все тіло). None — нотатку видалено."""
    p = note_path(note_id)
    if not p.exists():
        return None
    body = _strip_frontmatter(p.read_text(encoding="utf-8"))
    idx = body.find(INSTRUCTION_HEADER)
    if idx != -1:
        section = body[idx + len(INSTRUCTION_HEADER) :]
        m = _SECTION_RE.search(section)
        if m:
            section = section[: m.start()]
        text = section.strip()
    else:
        text = body.strip()
    return text[: settings.skills_instruction_max_chars]


def linked_skill_notes(note_id: str) -> list[str]:
    """note_id інших skill-нотаток, на які посилається ця нотатка."""
    p = note_path(note_id)
    if not p.exists():
        return []
    self_name = p.stem
    out: list[str] = []
    for m in _LINK_RE.finditer(p.read_text(encoding="utf-8")):
        target = m.group(1).strip().replace(".md", "")
        if target.startswith(SKILL_PREFIX) and target != self_name and target != INDEX_NOTE:
            name = f"{target}.md"
            if name not in out:
                out.append(name)
    return out


def delete_note_file(note_id: str) -> bool:
    p = note_path(note_id)
    if not p.exists():
        return False
    p.unlink()
    return True
