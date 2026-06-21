"""Agent-oriented retrieval: policy, query expansion, rerank, freshness, citations."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum

from app.config import settings
from app.memory import parser as mp
from app.memory.vector_store import vector_store

_WORD_RE = re.compile(r"[\w\u0400-\u04FF]{3,}")
_DOMAIN_RE = re.compile(
    r"(?:https?://)?(?:www\.)?(?P<domain>[\w-]+(?:\.[\w-]+)+)",
    re.IGNORECASE,
)
_SNIPPET_MAX = 480


@dataclass
class NoteSearchHit:
    note_id: str
    title: str
    score: float
    snippet: str
    source: str = "hybrid"
    chunk_index: int | None = None
    chunk_id: str = ""
    section: str = ""
    citation: str = ""
    created: str = ""


class RetrievalPolicy(str, Enum):
    QA = "qa"
    AUTO = "auto"
    RESEARCH = "research"
    AGGREGATE = "aggregate"


_POLICY_LIMITS: dict[RetrievalPolicy, int] = {
    RetrievalPolicy.QA: 3,
    RetrievalPolicy.AUTO: 5,
    RetrievalPolicy.RESEARCH: 8,
    RetrievalPolicy.AGGREGATE: 6,
}

_POLICY_MODES: dict[RetrievalPolicy, str] = {
    RetrievalPolicy.QA: "hybrid",
    RetrievalPolicy.AUTO: "hybrid",
    RetrievalPolicy.RESEARCH: "hybrid",
    RetrievalPolicy.AGGREGATE: "semantic",
}


@dataclass
class RetrievalOptions:
    policy: RetrievalPolicy = RetrievalPolicy.AUTO
    mode: str | None = None
    tag: str | None = None
    exclude_tag: str | None = None
    limit: int | None = None
    include_backlinks: bool = False
    min_score: float | None = None


def is_domain_brand_query(query: str) -> bool:
    """Запит містить URL або домен (brand/domain research)."""
    return bool(_DOMAIN_RE.search((query or "").strip()))


def resolve_search_mode(query: str, mode: str | None) -> str:
    """Для domain/brand-запитів hybrid → keyword (точніший match доменів)."""
    m = (mode or "hybrid").strip().lower()
    if m in ("auto", "hybrid") and is_domain_brand_query(query):
        return "keyword"
    if m == "auto":
        return "hybrid"
    return m


def policy_limit(policy: RetrievalPolicy) -> int:
    return _POLICY_LIMITS.get(policy, settings.vector_search_top_k)


def _filter_by_exclude_tag(names: list[str], exclude_tag: str | None) -> list[str]:
    if not exclude_tag:
        return names
    ex = exclude_tag.lower()
    filtered: list[str] = []
    for name in names:
        path = vector_store._note_path(name)
        if not path.is_file():
            continue
        tags = mp.parse_tags(path.read_text(encoding="utf-8", errors="replace")[:800])
        if ex in [t.lower() for t in tags]:
            continue
        if ex == "skill" and mp.is_skill_note("", name):
            continue
        filtered.append(name)
    return filtered


def _trim_snippet(text: str, max_chars: int = _SNIPPET_MAX) -> str:
    s = re.sub(r"\s+", " ", (text or "").strip())
    if len(s) <= max_chars:
        return s
    return s[: max_chars - 1].rstrip() + "…"


def _keyword_snippet(note_id: str, query: str) -> tuple[str, float]:
    path = vector_store._note_path(note_id)
    if not path.is_file():
        return "", 0.0
    raw = path.read_text(encoding="utf-8", errors="replace")
    body = mp.strip_frontmatter(raw)
    q = query.lower()
    idx = body.lower().find(q) if q else -1
    if idx >= 0:
        start = max(0, idx - 120)
        end = min(len(body), idx + len(query) + 200)
        return _trim_snippet(body[start:end]), 0.5
    parsed = mp.parse_note(path)
    return _trim_snippet(f"{parsed.title}. {body[:300]}"), 0.35


def expand_query(query: str) -> list[str]:
    """Розширення коротких запитів для кращого recall."""
    q = (query or "").strip()
    if not q:
        return []
    if not settings.memory_query_expansion_enabled:
        return [q]
    words = _WORD_RE.findall(q)
    variants = [q]
    if len(words) <= 4:
        variants.append(f"{q} overview summary")
    if len(words) <= 2:
        variants.append(f"{q} analysis report findings")
    # dedupe preserving order
    seen: set[str] = set()
    out: list[str] = []
    for v in variants:
        key = v.lower()
        if key not in seen:
            seen.add(key)
            out.append(v)
    return out[: settings.memory_query_expansion_max]


def _parse_dt(iso: str) -> datetime | None:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def freshness_boost(created_iso: str) -> float:
    """Множник 0.85–1.0: новіші нотатки трохи вище."""
    if not settings.memory_freshness_enabled:
        return 1.0
    dt = _parse_dt(created_iso)
    if not dt:
        return 1.0
    age_days = max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 86400.0)
    half_life = max(30.0, float(settings.memory_freshness_half_life_days))
    # 0 days → 1.0; half_life → ~0.92; very old → floor 0.85
    decay = 0.85 + 0.15 * (0.5 ** (age_days / half_life))
    return max(0.85, min(1.0, decay))


def _lexical_rerank_score(query: str, snippet: str, title: str) -> float:
    q_tokens = {w.lower() for w in _WORD_RE.findall(query)}
    if not q_tokens:
        return 0.0
    text = f"{title} {snippet}".lower()
    hits = sum(1 for t in q_tokens if t in text)
    return hits / len(q_tokens)


def _citation(note_id: str, chunk_index: int | None, section: str = "") -> str:
    base = note_id if note_id.endswith(".md") else f"{note_id}.md"
    if section:
        safe = re.sub(r"\s+", "-", section.lower())[:40]
        return f"[[{base}#{safe}]]"
    if chunk_index is not None:
        return f"[[{base}#chunk-{chunk_index}]]"
    return f"[[{base}]]"


def _note_meta(note_id: str) -> tuple[str, str, str]:
    path = vector_store._note_path(note_id)
    if not path.is_file():
        return note_id, "", ""
    parsed = mp.parse_note(path)
    return parsed.title or note_id, parsed.created or "", parsed.note_id


def _graph_neighbors(note_ids: list[str], limit: int = 3) -> list[str]:
    if not note_ids or limit <= 0:
        return []
    extra: list[str] = []
    seen = set(note_ids)
    with vector_store._conn() as con:
        for nid in note_ids[:3]:
            for row in con.execute(
                "SELECT to_id FROM vec_note_links WHERE from_id = ? LIMIT 5",
                (nid,),
            ).fetchall():
                tid = row["to_id"]
                if tid not in seen:
                    seen.add(tid)
                    extra.append(tid)
            for row in con.execute(
                "SELECT from_id FROM vec_note_links WHERE to_id = ? LIMIT 5",
                (nid,),
            ).fetchall():
                fid = row["from_id"]
                if fid not in seen:
                    seen.add(fid)
                    extra.append(fid)
            if len(extra) >= limit:
                break
    return extra[:limit]


def retrieve(
    query: str,
    options: RetrievalOptions | None = None,
) -> list[NoteSearchHit]:
    """Еталонний retrieval для агентного чату."""
    opts = options or RetrievalOptions()
    q = (query or "").strip()
    if not q:
        return []

    lim = opts.limit or policy_limit(opts.policy)
    mode = resolve_search_mode(q, opts.mode or _POLICY_MODES[opts.policy])

    # Semantic: multi-query expansion → best chunk per note
    best_chunks: dict[str, dict] = {}
    if settings.vector_memory_enabled and mode in ("hybrid", "semantic"):
        for variant in expand_query(q):
            for hit in vector_store.semantic_search(
                variant,
                tag=opts.tag,
                exclude_tag=opts.exclude_tag,
                limit=lim * 5,
            ):
                prev = best_chunks.get(hit.note_id)
                if prev is None or hit.score > prev["score"]:
                    best_chunks[hit.note_id] = {
                        "score": hit.score,
                        "text": hit.text,
                        "chunk_index": hit.chunk_index,
                        "chunk_id": hit.chunk_id,
                        "section": hit.section or "",
                        "created": hit.created_at or "",
                        "title": hit.title or hit.note_id,
                    }

    if mode == "keyword" or not settings.vector_memory_enabled:
        kw = vector_store.keyword_search(q, tag=opts.tag, exclude_tag=opts.exclude_tag, limit=lim * 4)
        ranked = [n for n, _ in kw]
        kw_scores = {n: s for n, s in kw}
    elif mode == "semantic":
        ranked = sorted(best_chunks.keys(), key=lambda n: -best_chunks[n]["score"])
        kw_scores = {}
    else:
        ranked = vector_store.hybrid_search(
            q,
            tag=opts.tag,
            exclude_tag=opts.exclude_tag,
            limit=lim * 4,
        )
        kw_scores = dict(
            vector_store.keyword_search(q, tag=opts.tag, exclude_tag=opts.exclude_tag, limit=lim * 4)
        )

    if opts.include_backlinks and opts.policy is RetrievalPolicy.RESEARCH:
        ranked = ranked + _graph_neighbors(ranked[:3], limit=2)

    ranked = _filter_by_exclude_tag(ranked, opts.exclude_tag)
    # dedupe preserving order
    seen_ids: set[str] = set()
    unique_ranked: list[str] = []
    for nid in ranked:
        if nid not in seen_ids:
            seen_ids.add(nid)
            unique_ranked.append(nid)

    hits: list[NoteSearchHit] = []
    for note_id in unique_ranked:
        title, created, _ = _note_meta(note_id)
        if note_id in best_chunks:
            meta = best_chunks[note_id]
            sem_score = meta["score"]
            kw_score = kw_scores.get(note_id, 0.0)
            lex = _lexical_rerank_score(q, meta["text"], title or meta["title"])
            fresh = freshness_boost(meta["created"] or created)
            score = (sem_score * 0.72 + lex * 0.18 + min(kw_score, 3.0) * 0.03) * fresh
            snippet = _trim_snippet(meta["text"])
            chunk_index = meta["chunk_index"]
            section = meta["section"]
            source = "hybrid" if mode == "hybrid" else "semantic"
            chunk_id = meta["chunk_id"]
        else:
            snippet, base = _keyword_snippet(note_id, q)
            kw_score = kw_scores.get(note_id, 0.0)
            lex = _lexical_rerank_score(q, snippet, title)
            fresh = freshness_boost(created)
            score = (base * 0.5 + lex * 0.35 + min(kw_score, 3.0) * 0.05) * fresh
            chunk_index = None
            section = ""
            source = "keyword"
            chunk_id = ""
        if not snippet:
            continue
        hits.append(
            NoteSearchHit(
                note_id=note_id,
                title=title or note_id,
                score=round(score, 3),
                snippet=snippet,
                source=source,
                chunk_index=chunk_index,
                chunk_id=chunk_id,
                section=section,
                citation=_citation(note_id, chunk_index, section),
                created=created,
            )
        )

    hits.sort(key=lambda h: -h.score)
    hits = hits[:lim]
    if opts.min_score is not None:
        hits = [h for h in hits if h.score >= opts.min_score]
    return hits


def format_hits_for_agent(hits: list[NoteSearchHit], *, policy: RetrievalPolicy | None = None) -> str:
    if not hits:
        return "(no relevant matches)"
    pol = policy.value if policy else "agent"
    lines = [f"[memory-search policy={pol} hits={len(hits)}]"]
    for h in hits:
        sec = f", §{h.section}" if h.section else ""
        lines.append(f"{h.citation} (score={h.score:.2f}, {h.source}{sec})")
        lines.append(f"> {h.snippet}")
        lines.append("")
    return "\n".join(lines).rstrip()
