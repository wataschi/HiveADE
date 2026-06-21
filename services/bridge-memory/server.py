#!/usr/bin/env python3
"""Bridge Memory FastMCP server — markdown notes, wikilinks, backlinks, graph."""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from naming import normalize_skill_title, note_slug
from rename import rename_note_file

MEMORY_DIR = Path(os.environ.get("MEMORY_DIR", ".hivememory"))
mcp = FastMCP("bridge-memory")

LINK_RE = re.compile(r"\[\[([^\]|#]+)(?:[#|][^\]]*)?\]\]")
TAG_LINE_RE = re.compile(r"^tags:\s*(.+)$", re.MULTILINE)
WORD_RE = re.compile(r"[\w\u0400-\u04FF]{4,}")


def _ensure() -> Path:
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    return MEMORY_DIR


def _path(note_id: str) -> Path:
    name = note_id if note_id.endswith(".md") else f"{note_id}.md"
    return _ensure() / Path(name).name


def _all_notes() -> list[Path]:
    return sorted(_ensure().glob("*.md"))


def _note_links(text: str) -> set[str]:
    return {m.group(1).strip().replace(".md", "") for m in LINK_RE.finditer(text)}


def _note_tags(text: str) -> list[str]:
    m = TAG_LINE_RE.search(text)
    if not m:
        return []
    raw = m.group(1).strip().strip("[]")
    return [t.strip().strip("'\"") for t in raw.split(",") if t.strip()]


def _is_skill_note(text: str, filename: str = "") -> bool:
    tags = {t.lower() for t in _note_tags(text)}
    if "skill" in tags:
        return True
    stem = Path(filename).stem.lower()
    return stem.startswith("skill-") or stem == "skills-index"


_SKILL_EDIT_HINT = (
    "\n\n[skill-note] Це skill-нотатка. Дотримуйся skill-authoring: "
    "title «SKILL: тригер → дія», slug skill-{kebab-case}; "
    "структура Помилка / Інструмент / ## Інструкція (WHEN/WHY/DO/NOT) / ## Звʼязки з [[skills-index]]. "
    "Якщо title змінено — rename_note(title=...) для slug; run_memory_guardian(full=true) теж перейменовує."
)

MAX_GET_NOTES = 50


@mcp.tool()
def create_note(title: str, content: str = "", tags: str = "") -> str:
    """Create a markdown note in BridgeMemory (NOT workspace files).

    Naming (skill-authoring, Anthropic-style):
    - Skills: title «SKILL: {trigger} → {action}» (≤60 chars), tags must include skill;
      filename auto skill-{kebab-case} (lowercase, hyphens, no paths/UUIDs).
    - Reports/research: title human-readable topic; tags research|analysis|report;
      filename {topic}-{type} kebab-case, NO skill- prefix.
    Body: Помилка/Інструмент/## Інструкція/## Звʼязки for skills. After create — add_link + [[wikilinks]]."""
    tag_list = [t.strip() for t in tags.split(",") if t.strip()]
    if "skill" in {t.lower() for t in tag_list} or title.strip().upper().startswith("SKILL:"):
        title = normalize_skill_title(title)
    base = note_slug(title, tags=tags)
    path = _ensure() / f"{base}.md"
    n = 1
    while path.exists():
        path = _ensure() / f"{base}-{n}.md"
        n += 1
    now = datetime.now(timezone.utc).isoformat()
    tags_line = f"tags: {', '.join(tag_list)}\n" if tag_list else ""
    body = f"---\ntitle: {title}\ncreated: {now}\n{tags_line}---\n\n{content}\n"
    path.write_text(body, encoding="utf-8")
    return str(path.relative_to(_ensure()))


def _read_note(note_id: str) -> tuple[str, str]:
    """Повертає (ім'я файлу, вміст або ERROR-рядок)."""
    p = _path(note_id)
    if not p.exists():
        return note_id, f"ERROR: note not found: {note_id}"
    text = p.read_text(encoding="utf-8")
    if _is_skill_note(text, p.name):
        text = text + _SKILL_EDIT_HINT
    return p.name, text


def _normalize_note_ids(note_id: str, note_ids: list[str] | None) -> list[str]:
    raw_ids: list[str] = []
    if note_ids:
        raw_ids.extend(str(n).strip() for n in note_ids if str(n).strip())
    elif note_id and note_id.strip():
        raw_ids.append(note_id.strip())
    seen: set[str] = set()
    out: list[str] = []
    for nid in raw_ids:
        key = Path(nid).name.replace(".md", "").lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(nid)
    return out


@mcp.tool()
def get_note(note_id: str = "", note_ids: list[str] | None = None) -> str:
    """Read one or many notes by id or filename.

    Single note: note_id=\"skill-foo\" (or \"skill-foo.md\").
    Batch: note_ids=[\"skill-a\", \"skill-b\", ...] — усі нотатки одним запитом.
    Після list_notes(tag=\"skill\") передавай усі імена файлами в note_ids, не викликай get_note окремо для кожної.
    Skill notes (tag skill / skill-*.md) include an extra hint for update_note editing."""
    ids = _normalize_note_ids(note_id, note_ids)
    if not ids:
        return "ERROR: provide note_id (one note) or note_ids (list of notes)"
    if len(ids) > MAX_GET_NOTES:
        return f"ERROR: too many notes ({len(ids)}); max {MAX_GET_NOTES}. Split into batches."

    if len(ids) == 1:
        _, content = _read_note(ids[0])
        return content

    parts: list[str] = []
    for nid in ids:
        name, content = _read_note(nid)
        parts.append(f"=== {name} ===\n{content}")
    return "\n\n".join(parts)


@mcp.tool()
def update_note(note_id: str, content: str) -> str:
    """Replace the body of a note (frontmatter is preserved).

    For skill notes: keep # SKILL, Помилка, Інструмент, ## Інструкція (WHEN/WHY/DO/NOT),
    ## Звʼязки with [[skills-index]]. Edit instruction section — it drives chat hints.
    Follow skill-authoring guide in agent prompt."""
    if not (content or "").strip():
        return (
            "ERROR: empty content rejected — update_note не приймає порожній body. "
            "Передай повну структуру (H1, Помилка, Інструмент, ## Інструкція, ## Звʼязки)."
        )
    p = _path(note_id)
    if not p.exists():
        return f"ERROR: note not found: {note_id}"
    text = p.read_text(encoding="utf-8")
    if text.startswith("---"):
        end = text.find("---", 3)
        if end != -1:
            frontmatter = text[: end + 3]
            p.write_text(f"{frontmatter}\n\n{content}\n", encoding="utf-8")
            return f"updated {p.name}"
    p.write_text(f"{content}\n", encoding="utf-8")
    return f"updated {p.name}"


@mcp.tool()
def rename_note(note_id: str, new_note_id: str = "", title: str = "") -> str:
    """Rename a note file (kebab-case). Updates [[wikilinks]] in all notes and skills-index.

    After unifying title in frontmatter, call with title= or new_note_id= to align filename
    (skill-{kebab} from SKILL: title). Prefer run_memory_guardian(full=true) for batch."""
    new_id, err = rename_note_file(_ensure(), note_id, new_note_id, title=title)
    if err:
        return f"ERROR: {err}"
    if new_id == (note_id if note_id.endswith(".md") else f"{note_id}.md"):
        return f"unchanged {new_id}"
    return f"renamed {note_id} -> {new_id}"


@mcp.tool()
def delete_note(note_id: str) -> str:
    """Delete a note."""
    p = _path(note_id)
    if not p.exists():
        return f"ERROR: note not found: {note_id}"
    p.unlink()
    return f"deleted {p.name}"


@mcp.tool()
def list_notes(tag: str = "") -> str:
    """List all note filenames, optionally filtered by tag.

    tag=skill — лише скіли (уроки error→fix). Без skill — звіти, дослідження, інші нотатки."""
    names = []
    for p in _all_notes():
        if tag:
            if tag.strip().lower() not in [t.lower() for t in _note_tags(p.read_text(encoding="utf-8"))]:
                continue
        names.append(p.name)
    return "\n".join(names) if names else "(empty)"


@mcp.tool()
def search_notes(query: str) -> str:
    """Search note titles and bodies (case-insensitive).

    Для уроків/how-to — list_notes(tag=skill) або skills-index. Для звітів і фактів —
    search без фільтра skill. Скіли також підтягуються автоматично в чат (preflight);
    search_notes потрібен для звітів і контексту, не для заміни скілів."""
    q = query.lower()
    hits: list[str] = []
    for p in _all_notes():
        text = p.read_text(encoding="utf-8")
        if q in p.name.lower() or q in text.lower():
            hits.append(p.name)
    return "\n".join(hits) if hits else "(no matches)"


@mcp.tool()
def add_link(from_note: str, to_note: str, label: str | None = None) -> str:
    """Append a wikilink from one note to another. Call after create_note to wire the knowledge graph."""
    src = _path(from_note)
    if not src.exists():
        return f"ERROR: source not found: {from_note}"
    target = to_note.replace(".md", "")
    text = src.read_text(encoding="utf-8")
    if target in _note_links(text):
        return f"already linked {from_note} -> {target}"
    link = label or target
    line = f"\n- [[{link}]] -> [[{target}]]\n"
    with src.open("a", encoding="utf-8") as f:
        f.write(line)
    return f"linked {from_note} -> {target}"


@mcp.tool()
def find_backlinks(note_id: str) -> str:
    """List notes that link to the given note via [[wikilinks]]."""
    target = Path(note_id).name.replace(".md", "")
    hits: list[str] = []
    for p in _all_notes():
        if p.name.replace(".md", "") == target:
            continue
        if target in _note_links(p.read_text(encoding="utf-8")):
            hits.append(p.name)
    return "\n".join(hits) if hits else "(no backlinks)"


@mcp.tool()
def suggest_connections(note_id: str, limit: int = 5) -> str:
    """Suggest related notes by content similarity (sparse graph — not generic tag clique)."""
    p = _path(note_id)
    if not p.exists():
        return f"ERROR: note not found: {note_id}"
    text = p.read_text(encoding="utf-8")
    self_name = p.name.replace(".md", "")
    tags = {t.lower() for t in _note_tags(text)}
    specific = tags - {"skill", "note", "notes", "research", "analysis", "report", "index", "doc", "memory"}
    linked = _note_links(text)

    stop = {
        "skill", "note", "memory", "when", "why", "error", "tool", "run_script",
        "instruction", "sandbox", "agent", "title", "created", "tags", "link", "links",
        "помилка", "інструкція", "звʼязки", "урок", "короткий",
    }

    def tokens(raw: str) -> set[str]:
        return {w.lower() for w in WORD_RE.findall(raw) if w.lower() not in stop}

    words = tokens(text)
    scored: list[tuple[float, str]] = []
    for other in _all_notes():
        other_name = other.name.replace(".md", "")
        if other_name == self_name or other_name in linked:
            continue
        other_text = other.read_text(encoding="utf-8")
        other_words = tokens(other_text)
        if not words or not other_words:
            continue
        union = words | other_words
        inter = words & other_words
        jacc = len(inter) / len(union) if union else 0.0
        other_tags = {t.lower() for t in _note_tags(other_text)}
        shared_spec = specific & (other_tags - {"skill", "note", "research", "index"})
        tag_boost = min(0.25, len(shared_spec) * 0.08)
        score = jacc + tag_boost
        if jacc >= 0.10 or (shared_spec and jacc >= 0.05):
            if score >= 0.18:
                scored.append((score, other.name))
    scored.sort(reverse=True)
    if not scored:
        return "(no suggestions)"
    return "\n".join(f"{name} (score={score:.2f})" for score, name in scored[: max(1, limit)])


@mcp.tool()
def get_graph() -> str:
    """Knowledge graph as JSON: nodes (notes) and edges (wikilinks)."""
    nodes = []
    edges = []
    names = {p.name.replace(".md", "") for p in _all_notes()}
    for p in _all_notes():
        text = p.read_text(encoding="utf-8")
        name = p.name.replace(".md", "")
        nodes.append({"id": name, "file": p.name, "tags": _note_tags(text)})
        for target in _note_links(text):
            if target in names:
                edges.append({"source": name, "target": target})
    return json.dumps({"nodes": nodes, "edges": edges}, ensure_ascii=False)


@mcp.tool()
def add_tag(note_id: str, tag: str) -> str:
    """Add a tag to a note's frontmatter."""
    p = _path(note_id)
    if not p.exists():
        return f"ERROR: note not found: {note_id}"
    tag = tag.strip()
    if not tag:
        return "ERROR: empty tag"
    text = p.read_text(encoding="utf-8")
    tags = _note_tags(text)
    if tag.lower() in [t.lower() for t in tags]:
        return f"tag '{tag}' already present"
    if TAG_LINE_RE.search(text):
        text = TAG_LINE_RE.sub(lambda m: f"tags: {m.group(1).strip()}, {tag}", text, count=1)
    elif text.startswith("---"):
        end = text.find("---", 3)
        if end != -1:
            text = f"{text[:end]}tags: {tag}\n{text[end:]}"
        else:
            text = f"tags: {tag}\n{text}"
    else:
        text = f"---\ntags: {tag}\n---\n\n{text}"
    p.write_text(text, encoding="utf-8")
    return f"tagged {p.name} with '{tag}'"


@mcp.tool()
def list_tags() -> str:
    """List all tags used across notes."""
    counts: dict[str, int] = {}
    for p in _all_notes():
        for t in _note_tags(p.read_text(encoding="utf-8")):
            counts[t] = counts.get(t, 0) + 1
    if not counts:
        return "(no tags)"
    return "\n".join(f"{t} ({n})" for t, n in sorted(counts.items(), key=lambda kv: -kv[1]))


if __name__ == "__main__":
    mcp.run()
