"""Пошук схожих нотаток і dedup при create_note."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.config import settings
from app.memory import parser as mp
from app.memory.search import search_notes_for_agent
from app.skills.signature import jaccard, tokens_from_text


@dataclass
class SimilarNote:
    note_id: str
    score: float
    title: str
    excerpt: str
    is_skill: bool


def _note_excerpt(note_id: str, *, max_chars: int = 1200) -> tuple[str, str, bool]:
    path = Path(settings.memory_dir) / (note_id if note_id.endswith(".md") else f"{note_id}.md")
    if not path.is_file():
        return note_id, "", False
    raw = path.read_text(encoding="utf-8")
    parsed = mp.parse_note(path)
    body = mp.strip_frontmatter(raw).strip()
    excerpt = body[:max_chars]
    if len(body) > max_chars:
        excerpt += "…"
    return parsed.title or note_id, excerpt, parsed.is_skill


def find_similar_notes(
    title: str,
    content: str,
    tags: str = "",
    *,
    limit: int | None = None,
) -> list[SimilarNote]:
    """Гібридний пошук кандидатів на дублікат (vector + keyword)."""
    if not settings.vector_memory_enabled and not content.strip():
        return []
    lim = limit or settings.memory_create_dedup_search_limit
    query = f"{title}\n{(content or '')[:2500]}".strip()
    if not query:
        return []
    tag = "skill" if "skill" in {t.strip().lower() for t in tags.split(",") if t.strip()} else None
    hits = search_notes_for_agent(
        query,
        mode="hybrid",
        tag=tag,
        limit=lim,
        agent_threshold=False,
    )
    out: list[SimilarNote] = []
    is_skill_create = bool(tag) or title.upper().startswith("SKILL:")
    for hit in hits:
        _, excerpt, is_skill = _note_excerpt(hit.note_id)
        if is_skill_create != is_skill:
            continue
        out.append(
            SimilarNote(
                note_id=hit.note_id,
                score=hit.score,
                title=hit.title or hit.note_id,
                excerpt=excerpt,
                is_skill=is_skill,
            )
        )
    return out


def heuristic_same_topic(
    title: str,
    content: str,
    similar: SimilarNote,
) -> bool:
    """Швидка перевірка без LLM для дуже схожих нотаток."""
    ta = tokens_from_text(f"{title}\n{content[:2000]}")
    tb = tokens_from_text(f"{similar.title}\n{similar.excerpt[:2000]}")
    return jaccard(ta, tb) >= settings.memory_guardian_duplicate_threshold


def should_block_create(similar: list[SimilarNote]) -> SimilarNote | None:
    if not similar:
        return None
    best = similar[0]
    if best.score >= settings.memory_create_dedup_block_threshold:
        return best
    return None
