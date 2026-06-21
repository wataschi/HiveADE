"""Семантичне групування нотаток і AI-злиття (Guardian + create_note)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from app.config import settings
from app.logging.structured import log_event
from app.memory import parser as mp
from app.memory.dedup import SimilarNote, find_similar_notes
from app.memory.search import search_notes_for_agent
from app.skills import notes as skill_notes

CancelCheck = Callable[[], bool]

_MERGE_SYSTEM = """You are the Memory librarian for HiveADE. Given similar markdown notes, decide whether to merge them into one canonical note.

Reply JSON only:
{
  "merge": true,
  "primary_id": "filename.md",
  "title": "human-readable title",
  "content_body": "full markdown body WITHOUT frontmatter",
  "delete_ids": ["other-filename.md"],
  "reason": "one sentence"
}

Rules:
- merge=true ONLY when notes cover the same topic, error, or research thread; combining reduces duplication.
- merge=false when topics differ meaningfully (keep separate).
- For skills: preserve ## Інструкція with WHEN/WHY/DO/NOT; merge best instructions; keep **Помилка:** and **Інструмент:**.
- For research/reports: synthesize facts, resolve contradictions explicitly, keep ## Звʼязки with [[wikilinks]].
- primary_id must be one of the input note ids; delete_ids must not include primary_id.
- content_body must be non-empty when merge=true.
- confidence: 0.0–1.0 how sure you are merge is safe.
"""

_BATCH_MERGE_SYSTEM = """You are the Memory librarian for HiveADE. Given MULTIPLE clusters of similar markdown notes, decide merges for each cluster.

Reply JSON only:
{
  "decisions": [
    {
      "cluster_index": 0,
      "merge": true,
      "primary_id": "filename.md",
      "title": "human-readable title",
      "content_body": "full markdown body WITHOUT frontmatter",
      "delete_ids": ["other-filename.md"],
      "confidence": 0.85,
      "reason": "one sentence"
    }
  ]
}

Rules:
- One decision per cluster_index provided.
- merge=true ONLY when notes cover the same topic/error/research thread.
- merge=false or confidence < 0.75 when topics differ or data loss risk.
- For skills: preserve ## Інструкція WHEN/WHY/DO/NOT.
- primary_id must be from that cluster; delete_ids must not include primary_id.
"""

_CREATE_DEDUP_SYSTEM = """You decide whether a NEW note should be created or merged into an EXISTING similar note in HiveADE Memory.

Reply JSON only:
{
  "action": "create" | "merge",
  "target_id": "existing.md or empty if create",
  "title": "title for merged note",
  "content_body": "full markdown body WITHOUT frontmatter (only if merge)",
  "reason": "brief"
}

Rules:
- action=merge when the new content clearly extends or duplicates an existing note on the same topic/error.
- action=create when the new note is a distinct topic or scenario.
- For skills: same error signature → merge; different tool/context → create.
- content_body must synthesize old + new when merging.
"""


@dataclass
class MergePlan:
    merge: bool
    primary_id: str
    title: str
    content_body: str
    delete_ids: list[str] = field(default_factory=list)
    reason: str = ""
    confidence: float = 1.0


@dataclass
class CreateDedupPlan:
    action: str  # create | merge
    target_id: str
    title: str
    content_body: str
    reason: str = ""


class UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def _note_summary(note: mp.ParsedNote, *, max_body: int = 500) -> dict[str, str]:
    body = note.body.strip()
    if len(body) > max_body:
        body = body[: max_body - 1] + "…"
    return {
        "id": note.note_id,
        "title": note.title or note.path.stem,
        "tags": ", ".join(note.tags),
        "is_skill": str(note.is_skill).lower(),
        "body": body,
    }


def build_semantic_clusters(
    notes: list[mp.ParsedNote],
    *,
    threshold: float | None = None,
    cancel_check: CancelCheck | None = None,
    exclude_stems: set[str] | None = None,
) -> list[list[mp.ParsedNote]]:
    """Кластери через vector/hybrid search (звʼязні компоненти)."""
    thr = threshold if threshold is not None else settings.memory_guardian_semantic_threshold
    skip = exclude_stems or set()
    filtered = [
        n for n in notes if n.path.stem != mp.INDEX_NOTE and n.path.stem not in skip
    ]
    if len(filtered) < 2:
        return []
    index = {n.note_id: i for i, n in enumerate(filtered)}
    uf = UnionFind(len(filtered))

    for i, note in enumerate(filtered):
        if cancel_check and cancel_check():
            break
        query = f"{note.title}\n{note.body[:600]}".strip()
        if not query:
            continue
        hits = search_notes_for_agent(
            query,
            mode="hybrid",
            limit=settings.memory_guardian_semantic_search_limit,
            agent_threshold=False,
        )
        for hit in hits:
            if hit.score < thr:
                continue
            j = index.get(hit.note_id)
            if j is None or j == i:
                continue
            if filtered[i].is_skill != filtered[j].is_skill:
                continue
            uf.union(i, j)

    groups: dict[int, list[mp.ParsedNote]] = {}
    for i, note in enumerate(filtered):
        root = uf.find(i)
        groups.setdefault(root, []).append(note)

    clusters = [g for g in groups.values() if len(g) >= 2]
    clusters.sort(key=len, reverse=True)
    max_c = settings.memory_guardian_semantic_max_clusters
    max_n = settings.memory_guardian_semantic_max_notes_per_cluster
    trimmed: list[list[mp.ParsedNote]] = []
    for cluster in clusters[:max_c]:
        if len(cluster) > max_n:
            trimmed.append(cluster[:max_n])
        else:
            trimmed.append(cluster)
    return trimmed


def llm_merge_cluster(notes: list[mp.ParsedNote]) -> MergePlan | None:
    plans, calls, tokens = llm_merge_clusters_batch([notes])
    return plans[0] if plans else None


def _parse_merge_decision(data: dict, notes: list[mp.ParsedNote]) -> MergePlan | None:
    if not data or not data.get("merge"):
        return None
    primary = str(data.get("primary_id", "") or "").strip()
    body = str(data.get("content_body", "") or "").strip()
    if not primary or not body:
        return None
    valid_ids = {n.note_id for n in notes}
    if primary not in valid_ids and f"{primary}.md" not in valid_ids:
        primary = notes[0].note_id
    if not primary.endswith(".md"):
        primary = f"{primary}.md"
    delete = [str(x).strip() for x in (data.get("delete_ids") or []) if str(x).strip()]
    delete = [d if d.endswith(".md") else f"{d}.md" for d in delete if d != primary]
    confidence = float(data.get("confidence", 0.8) or 0.8)
    return MergePlan(
        merge=True,
        primary_id=primary,
        title=str(data.get("title", "") or "").strip(),
        content_body=body,
        delete_ids=delete,
        reason=str(data.get("reason", "") or ""),
        confidence=confidence,
    )


def llm_merge_clusters_batch(
    clusters: list[list[mp.ParsedNote]],
) -> tuple[list[MergePlan], int, int]:
    """Batch LLM: 1–2 calls for up to N clusters. Returns (plans, llm_calls, tokens_est)."""
    if not settings.memory_guardian_semantic_enabled or not clusters:
        return [], 0, 0

    batch_size = max(1, settings.memory_guardian_llm_batch_clusters)
    all_plans: list[MergePlan] = []
    llm_calls = 0
    tokens_est = 0

    for offset in range(0, len(clusters), batch_size):
        batch = clusters[offset : offset + batch_size]
        payload = {
            "clusters": [
                {
                    "cluster_index": i,
                    "notes": [_note_summary(n) for n in cluster],
                }
                for i, cluster in enumerate(batch)
            ]
        }
        from app.llm.sync_client import sync_chat_json

        try:
            data = sync_chat_json(
                system=_BATCH_MERGE_SYSTEM,
                user=json.dumps(payload, ensure_ascii=False),
                max_tokens=settings.memory_guardian_ai_max_tokens,
            )
        except Exception as exc:
            log_event("memory_semantic_batch_llm_failed", error=str(exc), clusters=len(batch))
            continue

        llm_calls += 1
        tokens_est += len(json.dumps(payload)) // 4 + 800

        if not data:
            continue

        decisions = data.get("decisions") or []
        if not decisions and data.get("merge"):
            plan = _parse_merge_decision(data, batch[0])
            if plan:
                all_plans.append(plan)
            continue

        for dec in decisions:
            idx = int(dec.get("cluster_index", -1))
            if idx < 0 or idx >= len(batch):
                continue
            plan = _parse_merge_decision(dec, batch[idx])
            if plan:
                all_plans.append(plan)

    return all_plans, llm_calls, tokens_est


def llm_merge_cluster_legacy(notes: list[mp.ParsedNote]) -> MergePlan | None:
    if not settings.memory_guardian_semantic_enabled:
        return None
    if len(notes) < 2:
        return None
    payload = {"notes": [_note_summary(n) for n in notes]}
    from app.llm.sync_client import sync_chat_json

    try:
        data = sync_chat_json(
            system=_MERGE_SYSTEM,
            user=json.dumps(payload, ensure_ascii=False),
            max_tokens=settings.memory_guardian_ai_max_tokens,
        )
    except Exception as exc:
        log_event("memory_semantic_merge_llm_failed", error=str(exc), count=len(notes))
        return None
    if not data or not data.get("merge"):
        return None
    primary = str(data.get("primary_id", "") or "").strip()
    body = str(data.get("content_body", "") or "").strip()
    if not primary or not body:
        return None
    delete = [str(x).strip() for x in (data.get("delete_ids") or []) if str(x).strip()]
    delete = [d if d.endswith(".md") else f"{d}.md" for d in delete if d != primary]
    return MergePlan(
        merge=True,
        primary_id=primary if primary.endswith(".md") else f"{primary}.md",
        title=str(data.get("title", "") or "").strip(),
        content_body=body,
        delete_ids=delete,
        reason=str(data.get("reason", "") or ""),
        confidence=float(data.get("confidence", 0.85) or 0.85),
    )


def llm_create_dedup_plan(
    title: str,
    content: str,
    tags: str,
    similar: list[SimilarNote],
) -> CreateDedupPlan | None:
    if not settings.memory_create_dedup_ai_enabled:
        return None
    payload = {
        "new_note": {"title": title, "tags": tags, "body": (content or "")[:3000]},
        "candidates": [
            {
                "id": s.note_id,
                "score": round(s.score, 3),
                "title": s.title,
                "body": s.excerpt[:2000],
            }
            for s in similar[:5]
        ],
    }
    from app.llm.sync_client import sync_chat_json

    try:
        data = sync_chat_json(
            system=_CREATE_DEDUP_SYSTEM,
            user=json.dumps(payload, ensure_ascii=False),
            max_tokens=settings.memory_guardian_ai_max_tokens,
        )
    except Exception as exc:
        log_event("memory_create_dedup_llm_failed", error=str(exc))
        return None
    if not data:
        return None
    action = str(data.get("action", "create") or "create").lower()
    target = str(data.get("target_id", "") or "").strip()
    if target and not target.endswith(".md"):
        target = f"{target}.md"
    return CreateDedupPlan(
        action=action,
        target_id=target,
        title=str(data.get("title", "") or title).strip(),
        content_body=str(data.get("content_body", "") or "").strip(),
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


def apply_merged_content(
    memory_dir: Path,
    plan: MergePlan,
    *,
    reindex_callback: Callable[[str], None] | None = None,
) -> list[str]:
    """Записати злитий вміст у primary і видалити delete_ids. Повертає список видалених id."""
    primary_path = memory_dir / Path(plan.primary_id).name
    if not primary_path.is_file():
        return []
    text = primary_path.read_text(encoding="utf-8")
    note = mp.parse_note(primary_path)
    if plan.title:
        text = _update_frontmatter_field(text, "title", plan.title)
    if text.startswith("---"):
        end = text.find("---", 3)
        if end != -1:
            primary_path.write_text(f"{text[: end + 3]}\n\n{plan.content_body.rstrip()}\n", encoding="utf-8")
        else:
            primary_path.write_text(f"{plan.content_body.rstrip()}\n", encoding="utf-8")
    else:
        primary_path.write_text(f"{plan.content_body.rstrip()}\n", encoding="utf-8")

    if note.is_skill and "WHEN:" in plan.content_body.upper():
        skill_notes.update_instruction(primary_path.name, plan.content_body)

    deleted: list[str] = []
    primary_stem = primary_path.stem
    for nid in plan.delete_ids:
        if nid == plan.primary_id:
            continue
        sec_path = memory_dir / Path(nid).name
        if not sec_path.is_file():
            continue
        sec = mp.parse_note(sec_path)
        if sec.is_skill:
            from app.skills.store import skill_store

            skill_store.merge_note_ids(primary_path.name, sec_path.name)
            index_path = skill_notes.note_path(mp.INDEX_NOTE)
            if index_path.is_file():
                text = index_path.read_text(encoding="utf-8")
                new_lines = [ln for ln in text.splitlines() if f"[[{sec_path.stem}]]" not in ln]
                if new_lines != text.splitlines():
                    index_path.write_text("\n".join(new_lines) + ("\n" if new_lines else ""), encoding="utf-8")
        _rewrite_links_to_primary(memory_dir, sec_path.stem, primary_stem)
        sec_path.unlink(missing_ok=True)
        deleted.append(sec_path.name)

    if reindex_callback:
        reindex_callback(primary_path.name)
        for d in deleted:
            reindex_callback(d)
    return deleted


def _rewrite_links_to_primary(memory_dir: Path, old_stem: str, new_stem: str) -> None:
    link_re = re.compile(
        r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]+))?\]\]",
    )
    for path in memory_dir.glob("*.md"):
        text = path.read_text(encoding="utf-8")

        def repl(m: re.Match[str]) -> str:
            target = m.group(1).strip().replace(".md", "")
            if target != old_stem:
                return m.group(0)
            label = m.group(2)
            if label:
                return f"[[{new_stem}|{label}]]"
            return f"[[{new_stem}]]"

        new_text = link_re.sub(repl, text)
        if new_text != text:
            path.write_text(new_text, encoding="utf-8")


def run_semantic_merge_pass(
    notes: list[mp.ParsedNote],
    *,
    cancel_check: CancelCheck | None = None,
    on_cluster: Callable[[MergePlan], None] | None = None,
    on_merged: Callable[[MergePlan, list[str]], None] | None = None,
    on_hitl_pending: Callable[[MergePlan], None] | None = None,
    exclude_stems: set[str] | None = None,
    dry_run: bool = False,
    approve_merge: bool = False,
) -> tuple[int, int, list[str], int, int]:
    """Повертає (clusters_processed, notes_merged, errors, llm_calls, tokens_est)."""
    if not settings.memory_guardian_semantic_enabled:
        return 0, 0, [], 0, 0
    from app.memory.guardian.policies import NotePolicy

    memory_dir = Path(settings.memory_dir)
    clusters = build_semantic_clusters(notes, cancel_check=cancel_check, exclude_stems=exclude_stems)
    if not clusters:
        return 0, 0, [], 0, 0

    plans, llm_calls, tokens_est = llm_merge_clusters_batch(clusters)
    merged = 0
    processed = 0
    errors: list[str] = []
    min_conf = settings.memory_guardian_merge_min_confidence

    plan_by_cluster: dict[int, MergePlan] = {}
    for i, cluster in enumerate(clusters):
        for plan in plans:
            if any(n.note_id == plan.primary_id for n in cluster):
                plan_by_cluster[i] = plan
                break

    for i, cluster in enumerate(clusters):
        if cancel_check and cancel_check():
            break
        plan = plan_by_cluster.get(i)
        if not plan or not plan.merge:
            continue
        if plan.confidence < min_conf:
            if on_hitl_pending:
                on_hitl_pending(plan)
            continue

        primary_note = next((n for n in cluster if n.note_id == plan.primary_id), cluster[0])
        if NotePolicy.should_hitl_merge(primary_note, len(cluster)) and not approve_merge:
            if on_hitl_pending:
                on_hitl_pending(plan)
            continue

        processed += 1
        if dry_run:
            if on_merged:
                on_merged(plan, plan.delete_ids)
            merged += len(plan.delete_ids)
            continue

        try:
            deleted = apply_merged_content(memory_dir, plan, reindex_callback=None)
            merged += len(deleted)
            if on_merged:
                on_merged(plan, deleted)
            elif on_cluster:
                on_cluster(plan)
            log_event(
                "memory_semantic_merged",
                primary=plan.primary_id,
                deleted=len(deleted),
                reason=plan.reason[:120],
                confidence=plan.confidence,
            )
        except OSError as exc:
            errors.append(f"{plan.primary_id}: {exc}")

    return processed, merged, errors, llm_calls, tokens_est
