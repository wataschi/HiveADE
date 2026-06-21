"""Topic Consolidator — thematic cluster → master synthesis note."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from app.config import settings
from app.logging.structured import log_event
from app.memory import parser as mp
from app.memory.guardian.operations import memory_dir, track_reindex
from app.memory.guardian.reporting import GuardianReport
from app.memory.guardian.store import _guardian_store
from app.memory.search import search_notes_for_agent

_CONSOLIDATE_SYSTEM = """You synthesize related research notes into one master markdown note for HiveADE Memory.

Reply JSON only:
{
  "master_title": "Master: Topic Name",
  "master_slug": "master-topic-kebab",
  "content_body": "full markdown WITHOUT frontmatter",
  "archive_ids": ["old-note.md"],
  "branch_ids": ["optional-branch.md"],
  "reason": "one sentence"
}

Rules:
- Preserve all verified facts; resolve contradictions explicitly.
- Include ## Звʼязки with [[wikilinks]] to branch notes if kept separate.
- archive_ids: superseded notes (do not delete — archive tag).
- content_body must be non-empty synthesis, not a bullet dump.
"""


@dataclass
class ConsolidationPlan:
    query: str
    master_title: str
    master_slug: str
    content_body: str
    source_ids: list[str] = field(default_factory=list)
    archive_ids: list[str] = field(default_factory=list)
    branch_ids: list[str] = field(default_factory=list)
    reason: str = ""


def find_topic_cluster(
    query: str,
    *,
    tag: str | None = "research",
    limit: int = 12,
) -> list[str]:
    hits = search_notes_for_agent(query, mode="hybrid", tag=tag, limit=limit, agent_threshold=False)
    return [h.note_id for h in hits if h.score >= settings.memory_semantic_min_score]


def llm_consolidation_plan(query: str, notes: list[mp.ParsedNote]) -> ConsolidationPlan | None:
    if len(notes) < 2:
        return None
    payload = {
        "query": query,
        "notes": [
            {
                "id": n.note_id,
                "title": n.title or n.path.stem,
                "tags": ", ".join(n.tags),
                "body": n.body.strip()[:2500],
            }
            for n in notes[:10]
        ],
    }
    from app.llm.sync_client import sync_chat_json

    try:
        data = sync_chat_json(
            system=_CONSOLIDATE_SYSTEM,
            user=json.dumps(payload, ensure_ascii=False),
            max_tokens=settings.memory_guardian_ai_max_tokens,
        )
    except Exception as exc:
        log_event("memory_consolidator_llm_failed", error=str(exc))
        return None
    if not data:
        return None
    body = str(data.get("content_body", "") or "").strip()
    slug = str(data.get("master_slug", "") or "").strip()
    title = str(data.get("master_title", "") or query).strip()
    if not body or not slug:
        return None
    if not slug.endswith(".md"):
        slug = f"{slug}.md"
    archive = [str(x).strip() for x in (data.get("archive_ids") or []) if str(x).strip()]
    archive = [a if a.endswith(".md") else f"{a}.md" for a in archive]
    branch = [str(x).strip() for x in (data.get("branch_ids") or []) if str(x).strip()]
    branch = [b if b.endswith(".md") else f"{b}.md" for b in branch]
    return ConsolidationPlan(
        query=query,
        master_title=title,
        master_slug=slug,
        content_body=body,
        source_ids=[n.note_id for n in notes],
        archive_ids=archive,
        branch_ids=branch,
        reason=str(data.get("reason", "") or ""),
    )


def _update_frontmatter_field(text: str, key: str, value: str) -> str:
    pattern = re.compile(rf"^{re.escape(key)}:\s*.+$", re.MULTILINE)
    line = f"{key}: {value}"
    if pattern.search(text):
        return pattern.sub(line, text, count=1)
    if text.startswith("---"):
        end = text.find("---", 3)
        if end != -1:
            return text[:end] + line + "\n" + text[end:]
    return f"---\n{line}\n---\n\n{text}"


def _ensure_tag(text: str, tag: str) -> str:
    tags = mp.parse_tags(text)
    if tag.lower() in [t.lower() for t in tags]:
        return text
    if mp.TAG_LINE_RE.search(text):
        return mp.TAG_LINE_RE.sub(
            lambda m: f"tags: {m.group(1).strip()}, {tag}",
            text,
            count=1,
        )
    return _update_frontmatter_field(text, "tags", tag)


def apply_consolidation(plan: ConsolidationPlan, *, dry_run: bool = False) -> GuardianReport:
    report = GuardianReport(dry_run=dry_run)
    root = memory_dir()
    master_path = root / Path(plan.master_slug).name

    if dry_run:
        report.plan("consolidate", plan.master_slug, reason=plan.reason)
        for aid in plan.archive_ids:
            report.plan("archive", aid, target_id=plan.master_slug, reason="superseded by master")
        return report

    now = mp.utc_now_iso()
    fm = (
        f"---\ntitle: {plan.master_title}\ncreated: {now}\n"
        f"tags: research, synthesis, master\n---"
    )
    master_path.write_text(f"{fm}\n\n{plan.content_body.rstrip()}\n", encoding="utf-8")
    report.repaired += 1
    track_reindex(report, master_path.name)

    master_stem = master_path.stem
    for nid in plan.archive_ids:
        path = root / Path(nid).name
        if not path.is_file():
            for p in root.rglob(Path(nid).name):
                path = p
                break
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        text = _ensure_tag(text, "archive")
        text = _update_frontmatter_field(text, "title", f"[archived] {mp.parse_note(path).title}")
        if mp.LINKS_HEADER not in text:
            text = text.rstrip() + f"\n\n{mp.LINKS_HEADER}\n\n- [[{master_stem}]]\n"
        else:
            text = text.rstrip() + f"\n- [[{master_stem}]]\n"
        path.write_text(text, encoding="utf-8")
        _guardian_store.set_note_state(path.name, "archived")
        track_reindex(report, path.name)
        report.record_action("archive")

    log_event(
        "memory_topic_consolidated",
        master=master_path.name,
        archived=len(plan.archive_ids),
        query=plan.query[:80],
    )
    return report


def run_topic_consolidation(
    query: str,
    *,
    dry_run: bool = False,
    tag: str | None = "research",
) -> GuardianReport:
    ids = find_topic_cluster(query, tag=tag)
    notes = []
    root = memory_dir()
    for nid in ids:
        p = root / Path(nid).name
        if not p.is_file():
            found = list(root.rglob(Path(nid).name))
            p = found[0] if found else p
        if p.is_file():
            notes.append(mp.parse_note(p))
    plan = llm_consolidation_plan(query, notes)
    report = GuardianReport(dry_run=dry_run)
    if not plan:
        report.errors.append("consolidator: no plan from LLM or insufficient notes")
        return report
    return apply_consolidation(plan, dry_run=dry_run)
