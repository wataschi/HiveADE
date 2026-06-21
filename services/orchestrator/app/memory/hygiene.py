"""Перевірка та виправлення назв, метаданих і wikilinks (Guardian hygiene pass)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.config import settings
from app.memory import parser as mp
from app.memory.linking import suggest_related
from app.memory.rename import expected_stem

_LINK_INLINE = re.compile(
    r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]+))?\]\]",
)


@dataclass
class HygieneResult:
    changed: bool = False
    metadata_changed: bool = False
    title_synced: bool = False
    tags_synced: bool = False
    links_added: int = 0
    links_removed: int = 0
    slug_mismatch: bool = False


def normalize_tags(tags: list[str], *, note: mp.ParsedNote) -> list[str]:
    """Dedupe, lowercase; додати очікувані теги за типом нотатки."""
    seen: set[str] = set()
    out: list[str] = []
    for raw in tags:
        t = raw.strip()
        if not t:
            continue
        key = t.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(key)

    stem = note.path.stem.lower()
    if note.is_skill and "skill" not in seen:
        out.insert(0, "skill")
        seen.add("skill")
    elif stem.startswith("research-") and "research" not in seen:
        out.append("research")
        seen.add("research")
    elif not out and not note.is_skill:
        out.append("note")
    return out


def note_needs_hygiene(
    note: mp.ParsedNote,
    valid_stems: set[str],
    all_notes: list[mp.ParsedNote],
    *,
    skip_auto_links: bool = False,
) -> bool:
    if note.path.stem == mp.INDEX_NOTE:
        return False

    canonical = mp.effective_note_title(note)
    fm_title = note.title.strip()
    h1 = (
        mp.extract_h1_skill_title(note.body)
        if note.is_skill
        else mp.extract_h1_title(note.body)
    )

    if canonical and fm_title and fm_title != canonical:
        return True
    if canonical and h1 and h1 != canonical and not note.is_skill:
        return True
    if not note.created:
        return True

    norm_tags = normalize_tags(note.tags, note=note)
    if [t.lower() for t in note.tags] != norm_tags:
        return True

    if note.path.stem != expected_stem(note):
        return True

    section = mp.parse_links_section(note.body)
    if note.path.stem in section:
        return True
    for target in section:
        if target not in valid_stems:
            return True

    if note.is_skill and mp.INDEX_NOTE not in section and mp.INDEX_NOTE in valid_stems:
        return True

    if not skip_auto_links and not section and not note.is_skill:
        if suggest_related(note, all_notes, limit=1):
            return True

    if not note.has_links_section and (section or note.links):
        return True

    for target in note.links:
        if target not in valid_stems and target != note.path.stem:
            return True

    return False


def note_health_score(
    note: mp.ParsedNote,
    valid_stems: set[str],
    *,
    store: Any | None = None,
) -> int:
    """Вищий score → пріоритетніший для Guardian."""
    if note.path.stem == mp.INDEX_NOTE:
        return 0
    score = 0
    if not note.created:
        score += 25
    if note.path.stem != expected_stem(note):
        score += 30
    if not note.tags:
        score += 10
    section = mp.parse_links_section(note.body)
    if not section and not note.is_skill:
        score += 12
    for target in section:
        if target not in valid_stems:
            score += 22
            break
    if store is not None and hasattr(store, "_row"):
        row = store._row(note.note_id)
        if row is not None:
            if not row["last_verified_at"]:
                score += 18
            elif hasattr(store, "is_in_cooldown") and store.is_in_cooldown(note.note_id):
                score -= 50
    return score


def _split_frontmatter(text: str) -> tuple[str, str]:
    if not text.startswith("---"):
        return "", text
    end = text.find("---", 3)
    if end == -1:
        return "", text
    return text[: end + 3], text[end + 3 :].lstrip("\n")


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


def _set_tags_line(text: str, tags: list[str]) -> str:
    line = f"tags: {', '.join(tags)}\n"
    if mp.TAG_LINE_RE.search(text):
        return mp.TAG_LINE_RE.sub(f"tags: {', '.join(tags)}", text, count=1)
    return _update_frontmatter_field(text, "tags", ", ".join(tags))


def _scrub_broken_wikilinks(text: str, valid_stems: set[str], self_stem: str) -> tuple[str, int]:
    removed = 0

    def repl(m: re.Match[str]) -> str:
        nonlocal removed
        target = m.group(1).strip().replace(".md", "")
        if target == self_stem:
            removed += 1
            return m.group(2) or ""
        if target in valid_stems:
            return m.group(0)
        removed += 1
        return m.group(2) or ""

    return _LINK_INLINE.sub(repl, text), removed


def repair_note_hygiene(
    note: mp.ParsedNote,
    all_notes: list[mp.ParsedNote],
    *,
    valid_stems: set[str] | None = None,
    skip_auto_links: bool = False,
    allow_link_prune: bool = False,
) -> HygieneResult:
    """Синхронізувати title/H1/frontmatter, tags, created, ## Звʼязки."""
    result = HygieneResult()
    if note.path.stem == mp.INDEX_NOTE:
        return result

    stems = valid_stems or {n.path.stem for n in all_notes}
    self_stem = note.path.stem
    text = note.path.read_text(encoding="utf-8")
    prior = text

    canonical = mp.effective_note_title(note)

    if not note.created:
        text = _update_frontmatter_field(text, "created", mp.utc_now_iso())
        result.metadata_changed = True

    if canonical:
        fm_title = note.title.strip()
        if fm_title != canonical:
            text = _update_frontmatter_field(text, "title", canonical)
            result.title_synced = True
            result.metadata_changed = True

    norm_tags = normalize_tags(mp.parse_tags(text), note=note)
    if [t.lower() for t in note.tags] != norm_tags:
        text = _set_tags_line(text, norm_tags)
        result.tags_synced = True
        result.metadata_changed = True

    fm, body = _split_frontmatter(text)
    body = mp.strip_frontmatter(text)

    if canonical:
        new_body = mp.sync_h1_title(body, canonical, is_skill=note.is_skill)
        if new_body != body:
            body = new_body
            result.title_synced = True
            result.metadata_changed = True

    body, inline_removed = _scrub_broken_wikilinks(body, stems, self_stem)
    if inline_removed:
        result.links_removed += inline_removed

    old_section = mp.parse_links_section(body)
    new_targets: list[str] = []
    seen: set[str] = set()

    for target in sorted(old_section):
        if target == self_stem or target not in stems:
            result.links_removed += 1
            continue
        if target not in seen:
            seen.add(target)
            new_targets.append(target)

    if note.is_skill and mp.INDEX_NOTE in stems and mp.INDEX_NOTE not in seen:
        new_targets.insert(0, mp.INDEX_NOTE)
        seen.add(mp.INDEX_NOTE)
        result.links_added += 1

    if not skip_auto_links:
        cap = settings.memory_link_max_auto_links
        for rel in suggest_related(note, all_notes, linked=seen):
            stem = rel.replace(".md", "")
            if stem in seen or stem == self_stem:
                continue
            if len(new_targets) >= cap:
                break
            new_targets.append(stem)
            seen.add(stem)
            result.links_added += 1

    if set(new_targets) != old_section or mp.LINKS_HEADER not in body:
        body = mp.replace_links_section(body, new_targets)
        if old_section != set(new_targets):
            result.links_removed += max(0, len(old_section - set(new_targets)) - inline_removed)

    new_text = f"{fm}\n\n{body.rstrip()}\n" if fm else f"{body.rstrip()}\n"
    if new_text != prior:
        note.path.write_text(new_text, encoding="utf-8")
        result.changed = True

    result.slug_mismatch = note.path.stem != expected_stem(mp.parse_note(note.path))
    return result
