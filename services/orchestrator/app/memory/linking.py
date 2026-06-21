"""Евристики для wikilink — sparse graph, без «hairball».

Норма (Zettelkasten / PKM): 3–10 осмислених звʼязків на нотатку;
hub (skills-index) — до 20+. Загальні теги (skill, note) не мають
автоматично зʼєднувати всю базу.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.config import settings
from app.memory import parser as mp
from app.skills.signature import jaccard, tokens_from_text

# Теги без семантичної близькості — не використовувати для auto-link
GENERIC_TAGS = frozenset(
    {
        "skill",
        "note",
        "notes",
        "research",
        "analysis",
        "report",
        "index",
        "doc",
        "memory",
        "archive",
        "draft",
    }
)

# Слова, що зʼявляються в більшості нотаток HiveADE
LINK_STOPWORDS = frozenset(
    {
        "skill",
        "note",
        "notes",
        "memory",
        "hive",
        "hiveade",
        "hivespan",
        "when",
        "when:",
        "why",
        "why:",
        "instruction",
        "інструкція",
        "звʼязки",
        "звязки",
        "помилка",
        "error",
        "tool",
        "tools",
        "інструмент",
        "run_script",
        "script",
        "create",
        "update",
        "delete",
        "file",
        "files",
        "sandbox",
        "agent",
        "operator",
        "bridge",
        "markdown",
        "frontmatter",
        "title",
        "created",
        "tags",
        "index",
        "skills",
        "skills-index",
        "wiki",
        "wikilink",
        "link",
        "links",
        "content",
        "body",
        "section",
        "header",
        "короткий",
        "урок",
        "без",
        "this",
        "that",
        "with",
        "from",
        "have",
        "will",
        "your",
        "для",
        "або",
        "якщо",
        "після",
        "через",
        "також",
        "можна",
        "потрібно",
        "робити",
        "робить",
    }
)


def content_tokens(*, title: str = "", body: str = "", raw: str = "") -> set[str]:
    """Токени змісту з подвоєною вагою title."""
    text = raw or f"{title} {title} {body}"
    return {w for w in mp.note_words(text) if w not in LINK_STOPWORDS}


def skill_link_tokens(note: mp.ParsedNote) -> set[str]:
    """Для скілів — лише тригер помилки, tool і DO (без шаблону H1/Інструкція)."""
    parts = [note.title, note.error_core, note.tool]
    for line in note.instruction.splitlines():
        upper = line.strip().upper()
        if upper.startswith("DO:"):
            parts.append(line)
            break
    text = " ".join(p for p in parts if p)
    return {w for w in mp.note_words(text) if w not in LINK_STOPWORDS}


def specific_tags(tags: list[str]) -> set[str]:
    return {t.lower() for t in tags if t.lower() not in GENERIC_TAGS}


def link_candidate_score(
    source: mp.ParsedNote,
    target: mp.ParsedNote,
    *,
    min_jaccard: float | None = None,
) -> float:
    """0 = не повʼязувати; вище = сильніший звʼязок."""
    min_j = min_jaccard if min_jaccard is not None else settings.memory_link_min_jaccard

    if source.path.stem == target.path.stem:
        return 0.0

    ta = (
        skill_link_tokens(source)
        if source.is_skill
        else content_tokens(title=source.title, body=source.body, raw=source.raw)
    )
    tb = (
        skill_link_tokens(target)
        if target.is_skill
        else content_tokens(title=target.title, body=target.body, raw=target.raw)
    )
    if not ta or not tb:
        return 0.0

    union = ta | tb
    inter = ta & tb
    jacc = len(inter) / len(union) if union else 0.0

    spec_a = specific_tags(source.tags)
    spec_b = specific_tags(target.tags)
    shared_spec = spec_a & spec_b
    tag_boost = min(0.25, len(shared_spec) * 0.08)

    title_boost = 0.0
    if source.title.strip() and source.title.strip().lower() == target.title.strip().lower():
        title_boost = 0.35

    # Скіли: лише якщо схожа помилка або високий jaccard тіла (не шаблон)
    if source.is_skill and target.is_skill:
        err_j = 0.0
        if source.error_core and target.error_core:
            err_j = jaccard(
                tokens_from_text(source.error_core),
                tokens_from_text(target.error_core),
            )
            if err_j >= 0.35:
                return max(jacc + tag_boost, err_j)
        # Різні помилки + слабкий overlap — не звʼязувати
        if err_j < 0.22 and jacc < 0.35:
            return 0.0

    score = jacc + tag_boost + title_boost

    if shared_spec and jacc >= min_j * 0.5:
        return score
    if jacc >= min_j:
        return score
    return 0.0


def suggest_related(
    note: mp.ParsedNote,
    all_notes: list[mp.ParsedNote],
    *,
    limit: int | None = None,
    ignore_link_cap: bool = False,
    linked: set[str] | None = None,
) -> list[str]:
    """Кандидати на wikilink — лише сильні semantic/tag matches."""
    lim = limit if limit is not None else settings.memory_guardian_suggest_links_limit
    max_links = settings.memory_link_max_auto_links
    section_links = linked if linked is not None else mp.parse_links_section(note.body)
    if not ignore_link_cap and len(section_links) >= max_links:
        return []

    self_name = note.path.stem
    linked_set = section_links
    min_score = settings.memory_link_min_score
    scored: list[tuple[float, str]] = []

    for other in all_notes:
        other_name = other.path.stem
        if other_name == self_name or other_name in linked_set:
            continue
        if other_name == mp.INDEX_NOTE and note.is_skill:
            continue  # skills-index додається окремо в guardian
        score = link_candidate_score(note, other)
        if score >= min_score:
            scored.append((score, other.note_id))

    scored.sort(key=lambda x: (-x[0], x[1]))
    return [name for _, name in scored[: max(0, lim)]]


@dataclass
class GraphHealth:
    note_count: int
    edge_count: int
    avg_out_degree: float
    max_out_degree: int
    hub_notes: list[tuple[str, int]]
    orphan_count: int
    dense_notes: list[tuple[str, int]]
    generic_tag_clique_risk: bool

    def to_dict(self) -> dict:
        return {
            "note_count": self.note_count,
            "edge_count": self.edge_count,
            "avg_out_degree": round(self.avg_out_degree, 2),
            "max_out_degree": self.max_out_degree,
            "hub_notes": [{"id": n, "out_degree": d} for n, d in self.hub_notes[:10]],
            "orphan_count": self.orphan_count,
            "dense_notes": [{"id": n, "out_degree": d} for n, d in self.dense_notes[:15]],
            "generic_tag_clique_risk": self.generic_tag_clique_risk,
            "healthy": self.avg_out_degree <= 12 and len(self.dense_notes) <= max(3, self.note_count // 5),
        }


def analyze_graph(all_notes: list[mp.ParsedNote]) -> GraphHealth:
    """Метрики щільності графа для діагностики."""
    notes = [n for n in all_notes if n.path.stem != mp.INDEX_NOTE]
    names = {n.path.stem for n in notes}
    out_deg: dict[str, int] = {n.path.stem: 0 for n in notes}
    edge_count = 0

    for n in notes:
        for target in n.links:
            if target in names:
                out_deg[n.path.stem] = out_deg.get(n.path.stem, 0) + 1
                edge_count += 1

    degrees = list(out_deg.values())
    avg = sum(degrees) / len(degrees) if degrees else 0.0
    mx = max(degrees) if degrees else 0
    orphans = sum(1 for d in degrees if d == 0)
    dense = sorted(
        [(stem, d) for stem, d in out_deg.items() if d > settings.memory_link_max_auto_links],
        key=lambda x: -x[1],
    )
    hubs = sorted(out_deg.items(), key=lambda x: -x[1])[:5]

    skill_count = sum(1 for n in notes if n.is_skill)
    clique_risk = skill_count > 5 and avg > 8

    return GraphHealth(
        note_count=len(notes),
        edge_count=edge_count,
        avg_out_degree=avg,
        max_out_degree=mx,
        hub_notes=hubs,
        orphan_count=orphans,
        dense_notes=dense,
        generic_tag_clique_risk=clique_risk,
    )


@dataclass
class LinkRebuildResult:
    notes_touched: int = 0
    links_removed: int = 0
    links_kept: int = 0
    links_added: int = 0


def _note_by_stem(all_notes: list[mp.ParsedNote]) -> dict[str, mp.ParsedNote]:
    return {n.path.stem: n for n in all_notes}


def rebuild_note_links(
    note: mp.ParsedNote,
    all_notes: list[mp.ParsedNote],
    *,
    by_stem: dict[str, mp.ParsedNote] | None = None,
) -> tuple[int, int, int]:
    """Перебудувати ## Звʼязки: prune слабкі + додати сильні. Returns (removed, kept, added)."""
    if note.path.stem == mp.INDEX_NOTE:
        return 0, 0, 0

    stems = by_stem or _note_by_stem(all_notes)
    old_section = mp.parse_links_section(note.body)
    scored: list[tuple[float, str]] = []
    prune_min = settings.memory_link_prune_min_score
    add_min = settings.memory_link_min_score

    if note.is_skill and mp.INDEX_NOTE in stems:
        scored.append((1.0, mp.INDEX_NOTE))

    for target in old_section:
        if target == note.path.stem:
            continue
        if note.is_skill and target == mp.INDEX_NOTE:
            continue
        other = stems.get(target)
        if other is None:
            continue
        score = link_candidate_score(note, other)
        if score >= prune_min:
            scored.append((score, target))

    existing = {t for _, t in scored}
    for rel in suggest_related(note, all_notes, ignore_link_cap=True, linked=existing):
        stem = rel.replace(".md", "")
        if stem in existing or stem == note.path.stem:
            continue
        other = stems.get(stem)
        if other and link_candidate_score(note, other) >= add_min:
            scored.append((link_candidate_score(note, other), stem))
            existing.add(stem)

    max_l = settings.memory_link_max_auto_links
    mandatory = [t for _, t in scored if t == mp.INDEX_NOTE]
    rest = sorted((x for x in scored if x[1] != mp.INDEX_NOTE), key=lambda x: -x[0])
    final = mandatory + [t for _, t in rest[: max(0, max_l - len(mandatory))]]

    new_set = set(final)
    removed = len(old_section - new_set)
    added = len(new_set - old_section)
    kept = len(new_set & old_section)

    if new_set != old_section or mp.LINKS_HEADER not in note.body:
        text = note.path.read_text(encoding="utf-8")
        fm, body = "", text
        if text.startswith("---"):
            end = text.find("---", 3)
            if end != -1:
                fm = text[: end + 3]
                body = text[end + 3 :].lstrip("\n")
        body = mp.replace_links_section(body, final)
        note.path.write_text(f"{fm}\n\n{body.lstrip()}" if fm else body, encoding="utf-8")

    return removed, kept, added


def rebuild_all_note_links(all_notes: list[mp.ParsedNote]) -> LinkRebuildResult:
    """Повна перебудова wikilinks для всіх нотаток (full guardian pass)."""
    result = LinkRebuildResult()
    by_stem = _note_by_stem(all_notes)
    for note in all_notes:
        if note.path.stem == mp.INDEX_NOTE:
            continue
        fresh = mp.parse_note(note.path)
        old_section = mp.parse_links_section(fresh.body)
        removed, kept, added = rebuild_note_links(fresh, all_notes, by_stem=by_stem)
        if removed or added or old_section != mp.parse_links_section(
            mp.parse_note(note.path).body
        ):
            result.notes_touched += 1
        result.links_removed += removed
        result.links_kept += kept
        result.links_added += added
    return result
