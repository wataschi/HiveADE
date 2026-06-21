"""Прямий доступ до Memory на volume (fallback коли MCP bridge-memory недоступний)."""
from __future__ import annotations

import json
import re
from pathlib import Path

from app.config import settings
from app.memory import parser as mp
from app.memory.hooks import after_memory_tool
from app.memory.naming import normalize_skill_title, note_slug
from app.memory.rename import rename_note_file, resolve_target_stem
from app.memory.search import search_notes_hybrid

TAG_LINE_RE = re.compile(r"^tags:\s*(.+)$", re.MULTILINE)
LINK_RE = re.compile(r"\[\[([^\]|#]+)(?:[#|][^\]]*)?\]\]")
WORD_RE = re.compile(r"[\w\u0400-\u04FF]{4,}")

MEMORY_TOOL_NAMES = frozenset(
    {
        "create_note",
        "get_note",
        "update_note",
        "delete_note",
        "rename_note",
        "list_notes",
        "search_notes",
        "add_link",
        "find_backlinks",
        "suggest_connections",
        "get_graph",
        "add_tag",
        "list_tags",
    }
)


def _dir() -> Path:
    d = Path(settings.memory_dir)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _path(note_id: str) -> Path:
    name = note_id if note_id.endswith(".md") else f"{note_id}.md"
    return _dir() / Path(name).name


def _all_paths() -> list[Path]:
    return sorted(_dir().glob("*.md"))


def _tags(text: str) -> list[str]:
    m = TAG_LINE_RE.search(text)
    if not m:
        return []
    raw = m.group(1).strip().strip("[]")
    return [t.strip().strip("'\"") for t in raw.split(",") if t.strip()]


def _skill_hint(text: str, filename: str) -> str:
    extra = ""
    try:
        from app.memory.guardian import _guardian_store

        until = _guardian_store.cooldown_until_iso(filename)
        if until:
            extra = (
                f"\n\n[guardian-cooldown] Повна перевірка Guardian пропущена до {until}. "
                "Дозволено лише дозапис (add_link, append). force=true для run_memory_guardian."
            )
    except Exception:
        pass
    if not mp.is_skill_note(text, filename):
        return text + extra if extra and extra not in text else text
    hint = (
        "\n\n[skill-note] Це skill-нотатка. Дотримуйся skill-authoring: "
        "title «SKILL: тригер → дія», slug skill-{kebab-case}; "
        "rename_note(title=…) після зміни title."
    )
    out = text + hint if hint not in text else text
    return out + extra if extra and extra not in out else out


def call_tool(tool_name: str, arguments: dict) -> str:
    """Синхронний виклик memory-інструменту напряму на volume."""
    args = arguments or {}
    result = _call_tool_inner(tool_name, args)
    after_memory_tool(tool_name, args, result)
    return result


def _create_note_raw(title: str, content: str, tags: str) -> str:
    tag_list = [t.strip() for t in tags.split(",") if t.strip()]
    if "skill" in {t.lower() for t in tag_list} or title.upper().startswith("SKILL:"):
        title = normalize_skill_title(title)
    base = note_slug(title, tags=tags)
    path = _dir() / f"{base}.md"
    n = 1
    while path.exists():
        path = _dir() / f"{base}-{n}.md"
        n += 1
    now = mp.utc_now_iso()
    tags_line = f"tags: {', '.join(tag_list)}\n" if tag_list else ""
    path.write_text(
        f"---\ntitle: {title}\ncreated: {now}\n{tags_line}---\n\n{content}\n",
        encoding="utf-8",
    )
    return path.name


def _merge_into_existing(note_id: str, title: str, content: str, *, reason: str = "") -> str:
    p = _path(note_id)
    if not p.is_file():
        return _create_note_raw(title, content, "")
    text = p.read_text(encoding="utf-8")
    if text.startswith("---"):
        end = text.find("---", 3)
        if end != -1:
            p.write_text(f"{text[: end + 3]}\n\n{content.rstrip()}\n", encoding="utf-8")
            suffix = f" [merged into existing; {reason}]" if reason else " [merged into existing]"
            return f"{p.name}{suffix}"
    p.write_text(f"{content.rstrip()}\n", encoding="utf-8")
    return f"{p.name} [merged into existing]"


def _create_note_with_dedup(title: str, content: str, tags: str, *, force_create: bool = False) -> str:
    if force_create or not settings.memory_create_dedup_enabled:
        return _create_note_raw(title, content, tags)

    from app.memory.guardian.dedup_gate import DedupGate
    from app.memory.semantic_merge import MergePlan, apply_merged_content
    from app.memory.hooks import reindex_note_sync

    decision = DedupGate.evaluate(title, content, tags)
    if decision.action == "create":
        created = _create_note_raw(title, content, tags)
        similar = __import__("app.memory.dedup", fromlist=["find_similar_notes"]).find_similar_notes(
            title, content, tags
        )
        if similar and similar[0].score >= settings.memory_create_dedup_threshold:
            hint_ids = ", ".join(s.note_id for s in similar[:3])
            return (
                f"{created}\n"
                f"[dedup-hint] Схожі нотатки: {hint_ids} (best={similar[0].score:.2f}). "
                "Розглянь update_note або run_memory_guardian(full=true, dry_run=true)."
            )
        return created

    target = decision.target_id
    if decision.content_body.strip() and _path(target).is_file():
        merge_plan = MergePlan(
            merge=True,
            primary_id=target,
            title=decision.title or title,
            content_body=decision.content_body,
            delete_ids=[],
            reason=decision.reason,
        )
        apply_merged_content(_dir(), merge_plan, reindex_callback=reindex_note_sync)
        return f"{target} [dedup-merge; {decision.reason or 'merged'}]"

    return _merge_into_existing(target, title, content, reason=decision.reason or f"score={decision.score:.2f}")


def _call_tool_inner(tool_name: str, args: dict) -> str:
    if tool_name == "list_notes":
        tag = str(args.get("tag", "") or "").strip().lower()
        names: list[str] = []
        for p in _all_paths():
            if tag:
                text = p.read_text(encoding="utf-8")
                if tag not in [t.lower() for t in _tags(text)]:
                    continue
            names.append(p.name)
        return "\n".join(names) if names else "(empty)"

    if tool_name == "get_note":
        note_id = str(args.get("note_id", "") or "").strip()
        note_ids = args.get("note_ids")
        ids: list[str] = []
        if note_ids:
            ids.extend(str(n).strip() for n in note_ids if str(n).strip())
        elif note_id:
            ids.append(note_id)
        if not ids:
            return "ERROR: provide note_id or note_ids"
        if len(ids) == 1:
            p = _path(ids[0])
            if not p.is_file():
                return f"ERROR: note not found: {ids[0]}"
            return _skill_hint(p.read_text(encoding="utf-8"), p.name)
        parts: list[str] = []
        for nid in ids[:50]:
            p = _path(nid)
            if not p.is_file():
                parts.append(f"=== {nid} ===\nERROR: note not found: {nid}")
            else:
                parts.append(f"=== {p.name} ===\n{_skill_hint(p.read_text(encoding='utf-8'), p.name)}")
        return "\n\n".join(parts)

    if tool_name == "search_notes":
        q = str(args.get("query", "") or "").strip()
        tag = str(args.get("tag", "") or "").strip() or None
        mode = str(args.get("mode", "hybrid") or "hybrid")
        from app.memory.search import format_agent_search_hits, search_notes_for_agent

        policy = str(args.get("policy", "auto") or "auto")
        hits = search_notes_for_agent(q, mode=mode, tag=tag, policy=policy)
        return format_agent_search_hits(hits)

    if tool_name == "create_note":
        title = str(args.get("title", "") or "").strip()
        content = str(args.get("content", "") or "")
        tags = str(args.get("tags", "") or "")
        force_create = bool(args.get("force_create", False))
        if not title:
            return "ERROR: title required"
        return _create_note_with_dedup(title, content, tags, force_create=force_create)

    if tool_name == "update_note":
        note_id = str(args.get("note_id", "") or "")
        content = str(args.get("content", "") or "")
        if not content.strip():
            return "ERROR: empty content rejected"
        p = _path(note_id)
        if not p.is_file():
            return f"ERROR: note not found: {note_id}"
        text = p.read_text(encoding="utf-8")
        if text.startswith("---"):
            end = text.find("---", 3)
            if end != -1:
                p.write_text(f"{text[: end + 3]}\n\n{content}\n", encoding="utf-8")
                return f"updated {p.name}"
        p.write_text(f"{content}\n", encoding="utf-8")
        return f"updated {p.name}"

    if tool_name == "delete_note":
        p = _path(str(args.get("note_id", "")))
        if not p.is_file():
            return f"ERROR: note not found: {args.get('note_id')}"
        p.unlink()
        return f"deleted {p.name}"

    if tool_name == "rename_note":
        note_id = str(args.get("note_id", "") or "")
        new_id = str(args.get("new_note_id", "") or "")
        title = str(args.get("title", "") or "")
        stem = resolve_target_stem(note_id, new_id, title)
        if not stem:
            return "ERROR: provide new_note_id or title"
        new_name, err = rename_note_file(_dir(), note_id, stem)
        if err:
            return f"ERROR: {err}"
        old_name = note_id if note_id.endswith(".md") else f"{note_id}.md"
        if new_name == old_name:
            return f"unchanged {new_name}"
        return f"renamed {note_id} -> {new_name}"

    if tool_name == "get_graph":
        nodes = []
        edges = []
        names = {p.stem for p in _all_paths()}
        for p in _all_paths():
            text = p.read_text(encoding="utf-8")
            nodes.append({"id": p.stem, "file": p.name, "tags": _tags(text)})
            for target in {m.group(1).strip().replace(".md", "") for m in LINK_RE.finditer(text)}:
                if target in names:
                    edges.append({"source": p.stem, "target": target})
        return json.dumps({"nodes": nodes, "edges": edges}, ensure_ascii=False)

    if tool_name == "list_tags":
        counts: dict[str, int] = {}
        for p in _all_paths():
            for t in _tags(p.read_text(encoding="utf-8")):
                counts[t] = counts.get(t, 0) + 1
        if not counts:
            return "(no tags)"
        return "\n".join(f"{t} ({n})" for t, n in sorted(counts.items(), key=lambda kv: -kv[1]))

    return f"ERROR: local memory tool not implemented: {tool_name}"


def list_note_dicts() -> list[dict[str, str]]:
    text = call_tool("list_notes", {})
    if text in ("(empty)", "") or text.startswith("ERROR"):
        return []
    out: list[dict[str, str]] = []
    for line in text.splitlines():
        name = line.strip()
        if name:
            out.append({"id": name, "title": name.replace(".md", ""), "path": name})
    return out


# Мінімальні схеми для агента, коли MCP memory bridge недоступний.
LOCAL_TOOL_SPECS: dict[str, dict] = {
    "list_notes": {
        "description": "List all note filenames, optionally filtered by tag.",
        "input_schema": {
            "type": "object",
            "properties": {"tag": {"type": "string"}},
        },
    },
    "get_note": {
        "description": "Read one or many notes by id or filename.",
        "input_schema": {
            "type": "object",
            "properties": {
                "note_id": {"type": "string"},
                "note_ids": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
    "search_notes": {
        "description": (
            "Search Memory notes (hybrid: semantic + keyword + graph boost). "
            "Returns note ids with relevance score and best-matching snippet. "
            "Hits below relevance threshold return (no relevant matches). "
            "Domain/brand queries (e.g. syvi.com.ua) auto-use mode=keyword when mode=hybrid. "
            "Use mode=keyword for exact terms; mode=semantic for paraphrase."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "mode": {
                    "type": "string",
                    "enum": ["hybrid", "semantic", "keyword"],
                    "description": "Default hybrid",
                },
                "tag": {"type": "string", "description": "Filter by tag, e.g. research"},
                "policy": {
                    "type": "string",
                    "enum": ["qa", "auto", "research", "aggregate"],
                    "description": "Retrieval policy (limits/snippets)",
                },
            },
            "required": ["query"],
        },
    },
    "create_note": {
        "description": (
            "Create a markdown note. Dedup: similar notes may merge via AI instead of duplicating. "
            "Set force_create=true to skip dedup."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "content": {"type": "string"},
                "tags": {"type": "string"},
                "force_create": {
                    "type": "boolean",
                    "description": "Skip semantic dedup and always create a new file",
                },
            },
            "required": ["title"],
        },
    },
    "update_note": {
        "description": "Replace note body (frontmatter preserved).",
        "input_schema": {
            "type": "object",
            "properties": {
                "note_id": {"type": "string"},
                "content": {"type": "string"},
            },
            "required": ["note_id", "content"],
        },
    },
    "rename_note": {
        "description": "Rename note file and update wikilinks.",
        "input_schema": {
            "type": "object",
            "properties": {
                "note_id": {"type": "string"},
                "new_note_id": {"type": "string"},
                "title": {"type": "string"},
            },
            "required": ["note_id"],
        },
    },
    "delete_note": {
        "description": "Delete a note.",
        "input_schema": {
            "type": "object",
            "properties": {"note_id": {"type": "string"}},
            "required": ["note_id"],
        },
    },
    "get_graph": {
        "description": "Knowledge graph nodes and edges.",
        "input_schema": {"type": "object", "properties": {}},
    },
    "list_tags": {
        "description": "List tags with counts.",
        "input_schema": {"type": "object", "properties": {}},
    },
}
