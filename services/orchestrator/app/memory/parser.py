"""Парсинг markdown-нотаток BridgeMemory (спільний для guardian і скілів)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

LINK_RE = re.compile(r"\[\[([^\]|#]+)(?:[#|][^\]]*)?\]\]")
TAG_LINE_RE = re.compile(r"^tags:\s*(.+)$", re.MULTILINE)
TITLE_LINE_RE = re.compile(r"^title:\s*(.+)$", re.MULTILINE)
CREATED_LINE_RE = re.compile(r"^created:\s*(.+)$", re.MULTILINE)
WORD_RE = re.compile(r"[\w\u0400-\u04FF]{4,}")
_SECTION_RE = re.compile(r"^##\s+", re.MULTILINE)

SKILL_PREFIX = "skill-"
INDEX_NOTE = "skills-index"
INSTRUCTION_HEADER = "## Інструкція"
LINKS_HEADER = "## Звʼязки"
ERROR_LINE_RE = re.compile(r"\*\*Помилка:\*\*\s*`([^`]+)`")
TOOL_LINE_RE = re.compile(r"\*\*Інструмент:\*\*\s*`([^`]+)`")


@dataclass
class ParsedNote:
    path: Path
    note_id: str
    raw: str
    title: str = ""
    created: str = ""
    tags: list[str] = field(default_factory=list)
    body: str = ""
    links: set[str] = field(default_factory=set)
    is_skill: bool = False
    error_core: str = ""
    tool: str = ""
    instruction: str = ""
    has_instruction_section: bool = False
    has_links_section: bool = False
    has_error_field: bool = False
    has_tool_field: bool = False
    has_skill_heading: bool = False
    instruction_has_when: bool = False
    instruction_has_why: bool = False
    instruction_has_do: bool = False


def strip_frontmatter(text: str) -> str:
    if text.startswith("---"):
        end = text.find("---", 3)
        if end != -1:
            return text[end + 3 :].lstrip("\n")
    return text


def parse_tags(text: str) -> list[str]:
    m = TAG_LINE_RE.search(text)
    if not m:
        return []
    raw = m.group(1).strip().strip("[]")
    return [t.strip().strip("'\"") for t in raw.split(",") if t.strip()]


def parse_links(text: str) -> set[str]:
    return {m.group(1).strip().replace(".md", "") for m in LINK_RE.finditer(text)}


def parse_links_section(body: str) -> set[str]:
    """Wikilinks лише з блоку ## Звʼязки."""
    idx = body.find(LINKS_HEADER)
    if idx == -1:
        return set()
    section_start = idx + len(LINKS_HEADER)
    m = _SECTION_RE.search(body[section_start:])
    section_end = section_start + m.start() if m else len(body)
    block = body[section_start:section_end]
    return parse_links(block)


def replace_links_section(body: str, targets: list[str]) -> str:
    """Перезаписати ## Звʼязки списком - [[stem]] (dedupe, stable order)."""
    stems: list[str] = []
    seen: set[str] = set()
    for t in targets:
        stem = t.replace(".md", "").strip()
        if stem and stem not in seen:
            seen.add(stem)
            stems.append(stem)
    lines = "\n".join(f"- [[{s}]]" for s in stems)
    block = f"{LINKS_HEADER}\n\n{lines}\n" if lines else f"{LINKS_HEADER}\n\n"

    if LINKS_HEADER in body:
        idx = body.find(LINKS_HEADER)
        section_start = idx + len(LINKS_HEADER)
        m = _SECTION_RE.search(body[section_start:])
        section_end = section_start + m.start() if m else len(body)
        tail = body[section_end:].lstrip("\n")
        new_body = body[:idx].rstrip() + "\n\n" + block
        if tail:
            new_body += "\n" + tail.lstrip("\n")
        return new_body.rstrip() + "\n"

    return body.rstrip() + "\n\n" + block


def is_skill_note(text: str, filename: str = "") -> bool:
    tags = {t.lower() for t in parse_tags(text)}
    if "skill" in tags:
        return True
    stem = Path(filename).stem.lower()
    return stem.startswith(SKILL_PREFIX) or stem == INDEX_NOTE


def _extract_section(body: str, header: str) -> tuple[str, bool]:
    idx = body.find(header)
    if idx == -1:
        return "", False
    section_start = idx + len(header)
    m = _SECTION_RE.search(body[section_start:])
    section_end = section_start + m.start() if m else len(body)
    return body[section_start:section_end].strip(), True


def extract_h1_skill_title(body: str) -> str:
    """Заголовок # SKILL: … з тіла (пріоритетніший за frontmatter після ручного edit)."""
    for line in body.splitlines():
        s = line.strip()
        if s.startswith("# SKILL:"):
            return s.removeprefix("#").strip()
        if s.startswith("# ") and ("→" in s or "->" in s):
            return s.removeprefix("#").strip()
    return ""


def effective_skill_title(note: ParsedNote) -> str:
    """Канонічний title для slug/rename: H1 > frontmatter > stem."""
    from app.memory.naming import normalize_skill_title

    h1 = extract_h1_skill_title(note.body)
    if h1:
        return normalize_skill_title(h1)
    if note.title.strip() and note.title != note.path.stem:
        return normalize_skill_title(note.title)
    stem_title = note.path.stem.removeprefix(SKILL_PREFIX).replace("-", " ")
    return normalize_skill_title(stem_title or note.path.stem)


def extract_h1_title(body: str) -> str:
    """Перший заголовок # … (не SKILL)."""
    for line in body.splitlines():
        s = line.strip()
        if s.startswith("# ") and not s.upper().startswith("# SKILL:"):
            return s.removeprefix("#").strip()
    return ""


def effective_note_title(note: ParsedNote) -> str:
    """Канонічний title для звичайних нотаток: H1 > frontmatter > stem."""
    if note.is_skill:
        return effective_skill_title(note)
    h1 = extract_h1_title(note.body)
    if h1:
        return h1
    if note.title.strip() and note.title != note.path.stem:
        return note.title.strip()
    return note.path.stem.replace("-", " ")


def sync_h1_title(body: str, title: str, *, is_skill: bool = False) -> str:
    """Вирівняти H1 з канонічним title."""
    if is_skill:
        from app.memory.naming import normalize_skill_title

        canonical = normalize_skill_title(title)
        heading = f"# {canonical}\n"
    else:
        heading = f"# {title.strip()}\n"
    stripped = body.lstrip()
    if stripped.startswith("#"):
        first_end = body.find("\n")
        rest = body[first_end + 1 :] if first_end != -1 else ""
        return heading + rest.lstrip("\n")
    return heading + "\n" + body.lstrip()


def body_is_effectively_empty(body: str) -> bool:
    """Тіло без змісту (лише заголовок / пробіли)."""
    text = body.strip()
    if not text:
        return True
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return True
    if len(lines) == 1 and lines[0].startswith("#"):
        return True
    return len(text) < 24 and not any(
        k in text for k in ("**Помилка:**", INSTRUCTION_HEADER, "WHEN:", "DO:")
    )


def parse_note(path: Path) -> ParsedNote:
    raw = path.read_text(encoding="utf-8")
    title_m = TITLE_LINE_RE.search(raw)
    created_m = CREATED_LINE_RE.search(raw)
    tags = parse_tags(raw)
    body = strip_frontmatter(raw)
    instruction, has_inst = _extract_section(body, INSTRUCTION_HEADER)
    inst_upper = instruction.upper()
    error_m = ERROR_LINE_RE.search(body)
    tool_m = TOOL_LINE_RE.search(body)
    note = ParsedNote(
        path=path,
        note_id=path.name,
        raw=raw,
        title=(title_m.group(1).strip() if title_m else path.stem),
        created=(created_m.group(1).strip() if created_m else ""),
        tags=tags,
        body=body,
        links=parse_links(raw),
        is_skill=is_skill_note(raw, path.name),
        error_core=error_m.group(1).strip() if error_m else "",
        tool=tool_m.group(1).strip() if tool_m else "",
        instruction=instruction,
        has_instruction_section=has_inst,
        has_links_section=LINKS_HEADER in body,
        has_error_field=bool(error_m),
        has_tool_field=bool(tool_m),
        has_skill_heading=body.lstrip().startswith("# SKILL:"),
        instruction_has_when="WHEN:" in inst_upper,
        instruction_has_why="WHY:" in inst_upper,
        instruction_has_do="DO:" in inst_upper,
    )
    return note


def note_words(text: str) -> set[str]:
    return {w.lower() for w in WORD_RE.findall(text)}


def suggest_related(
    note: ParsedNote,
    all_notes: list[ParsedNote],
    *,
    limit: int = 3,
) -> list[str]:
    """Кандидати на wikilink — делегує до app.memory.linking (sparse graph)."""
    from app.memory.linking import suggest_related as _suggest

    return _suggest(note, all_notes, limit=limit)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
