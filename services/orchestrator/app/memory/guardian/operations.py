"""Guardian note operations: merge, repair, rename, vectors."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.config import settings
from app.logging.structured import log_event
from app.memory import parser as mp
from app.memory.guardian.policies import MergePolicy, NotePolicy
from app.memory.guardian.reporting import GuardianReport
from app.memory.guardian.store import _guardian_store
from app.memory.naming import normalize_skill_title
from app.memory.rename import expected_stem, rename_note_file
from app.skills import notes as skill_notes
from app.skills.signature import ErrorSignature, jaccard, tokens_from_text
from app.skills.store import skill_store


def memory_dir() -> Path:
    d = Path(settings.memory_dir)
    d.mkdir(parents=True, exist_ok=True)
    return d


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def parse_created(created: str) -> datetime | None:
    from app.memory.guardian.store import parse_created as _pc

    return _pc(created)


def is_recent(note: mp.ParsedNote, *, cutoff: datetime) -> bool:
    created_dt = parse_created(note.created)
    if created_dt and created_dt >= cutoff:
        return True
    mtime = datetime.fromtimestamp(note.path.stat().st_mtime, tz=timezone.utc)
    return mtime >= cutoff


def track_reindex(report: GuardianReport, *note_ids: str) -> None:
    for nid in note_ids:
        name = nid if nid.endswith(".md") else f"{nid}.md"
        if name and name != f"{mp.INDEX_NOTE}.md":
            report.reindex_pending.add(name)


def track_delete(report: GuardianReport, *note_ids: str) -> None:
    for nid in note_ids:
        name = nid if nid.endswith(".md") else f"{nid}.md"
        if name:
            report.delete_pending.add(name)
            report.reindex_pending.discard(name)


def backlink_stems(target_stem: str, all_notes: list[mp.ParsedNote]) -> set[str]:
    out: set[str] = set()
    for note in all_notes:
        if target_stem in note.links or target_stem in mp.parse_links_section(note.body):
            out.add(note.path.stem)
    return out


def cascade_reindex_after_rename(
    report: GuardianReport,
    old_id: str,
    new_id: str,
    all_notes: list[mp.ParsedNote],
) -> None:
    track_reindex(report, new_id)
    old_stem = Path(old_id).stem
    for stem in backlink_stems(old_stem, all_notes):
        track_reindex(report, f"{stem}.md")


def reindex_guardian_vectors(report: GuardianReport, *, full: bool, dry_run: bool = False) -> None:
    if dry_run or not settings.vector_memory_enabled:
        report.vectors_reindexed = len(report.reindex_pending)
        return
    from app.memory.guardian.pass_state import emit_pass_progress
    from app.memory.vector_store import vector_store

    def _emit(done: int, total: int, current: str) -> None:
        emit_pass_progress(
            report,
            phase="vectors",
            scanned=done,
            total=max(total, 1),
            current_note=current,
        )

    if full and settings.memory_guardian_full_reindex_all:
        try:
            result = vector_store.reindex_all(on_progress=lambda done, total, note: _emit(done, total, note))
            report.vectors_reindexed = int(result.get("indexed", 0))
        except Exception as exc:
            report.errors.append(f"vector reindex all: {exc}")
        return

    pending = [nid for nid in sorted(report.reindex_pending) if nid not in report.delete_pending]
    total = len(pending)
    _emit(0, total, f"vector reindex — {total} нотаток")

    count = 0
    for nid in report.delete_pending:
        try:
            vector_store.mark_deleted(nid)
        except Exception as exc:
            report.errors.append(f"vector delete {nid}: {exc}")
    for i, nid in enumerate(pending):
        _emit(i, total, nid)

        def _note_progress(msg: str, *, _i: int = i) -> None:
            _emit(_i, total, msg)

        try:
            if vector_store.reindex_note(nid, on_progress=_note_progress):
                count += 1
        except Exception as exc:
            report.errors.append(f"vector reindex {nid}: {exc}")
        _emit(i + 1, total, nid)
    report.vectors_reindexed = count


def skill_signature(note: mp.ParsedNote) -> ErrorSignature | None:
    if not note.error_core:
        return None
    tokens = tokens_from_text(f"{note.error_core} {note.instruction}")
    kind = ""
    for tag in note.tags:
        if tag.lower() not in ("skill", "index"):
            kind = tag
            break
    return ErrorSignature(
        is_error=True,
        kind=kind,
        core=note.error_core,
        tokens=tokens,
        raw=note.error_core,
    )


def skill_similarity(a: mp.ParsedNote, b: mp.ParsedNote) -> float:
    if a.error_core and b.error_core:
        if a.error_core == b.error_core:
            return 0.95
        err_score = jaccard(tokens_from_text(a.error_core), tokens_from_text(b.error_core))
        if err_score >= 0.75:
            return err_score
    sig_a = skill_signature(a)
    sig_b = skill_signature(b)
    if sig_a and sig_b and sig_a.kind and sig_b.kind and sig_a.kind == sig_b.kind:
        return jaccard(sig_a.tokens, sig_b.tokens)
    text_a = f"{a.title} {a.error_core} {a.instruction}"
    text_b = f"{b.title} {b.error_core} {b.instruction}"
    return jaccard(tokens_from_text(text_a), tokens_from_text(text_b))


def note_similarity(a: mp.ParsedNote, b: mp.ParsedNote) -> float:
    if a.is_skill or b.is_skill:
        return 0.0
    ta = tokens_from_text(f"{a.title}\n{a.body}")
    tb = tokens_from_text(f"{b.title}\n{b.body}")
    score = jaccard(ta, tb)
    if a.title.strip().lower() == b.title.strip().lower():
        score = max(score, 0.85)
    return score


def structure_score(note: mp.ParsedNote) -> int:
    if not note.is_skill:
        score = 0
        if note.title:
            score += 1
        if note.created:
            score += 1
        if note.tags:
            score += 1
        if note.has_links_section or note.links:
            score += 2
        return score
    score = 0
    if note.has_skill_heading:
        score += 1
    if note.has_error_field:
        score += 2
    if note.has_tool_field:
        score += 1
    if note.has_instruction_section:
        score += 2
    if note.instruction_has_when:
        score += 1
    if note.instruction_has_why:
        score += 1
    if note.instruction_has_do:
        score += 1
    if note.has_links_section:
        score += 1
    if mp.INDEX_NOTE in note.links:
        score += 2
    if "skill" in [t.lower() for t in note.tags]:
        score += 1
    return score


def pick_primary(a: mp.ParsedNote, b: mp.ParsedNote) -> tuple[mp.ParsedNote, mp.ParsedNote]:
    score_a = structure_score(a)
    score_b = structure_score(b)
    ca = parse_created(a.created)
    cb = parse_created(b.created)
    if score_a != score_b:
        return (a, b) if score_a >= score_b else (b, a)
    if ca and cb and ca != cb:
        return (a, b) if ca <= cb else (b, a)
    return (a, b) if a.path.stat().st_mtime <= b.path.stat().st_mtime else (b, a)


def merge_wikilinks(primary: mp.ParsedNote, secondary: mp.ParsedNote) -> list[str]:
    added: list[str] = []
    for target in secondary.links:
        if target == primary.path.stem or target in primary.links:
            continue
        added.append(target)
    return added


def append_links_to_note(path: Path, targets: list[str], *, dry_run: bool = False) -> int:
    if not targets or dry_run:
        return len(targets) if dry_run else 0
    text = path.read_text(encoding="utf-8")
    body = mp.strip_frontmatter(text)
    lines = [f"- [[{t}]]" for t in targets]
    if mp.LINKS_HEADER in body:
        with path.open("a", encoding="utf-8") as f:
            for line in lines:
                f.write(f"\n{line}")
        return len(targets)
    block = f"\n\n{mp.LINKS_HEADER}\n\n" + "\n".join(lines) + "\n"
    if text.startswith("---"):
        end = text.find("---", 3)
        if end != -1:
            path.write_text(text[: end + 3] + "\n" + body + block, encoding="utf-8")
            return len(targets)
    path.write_text(text + block, encoding="utf-8")
    return len(targets)


def remove_from_index(note_stem: str, *, dry_run: bool = False) -> None:
    if dry_run:
        return
    index_path = skill_notes.note_path(mp.INDEX_NOTE)
    if not index_path.exists():
        return
    text = index_path.read_text(encoding="utf-8")
    new_lines = [ln for ln in text.splitlines() if f"[[{note_stem}]]" not in ln]
    if new_lines != text.splitlines():
        index_path.write_text("\n".join(new_lines) + ("\n" if new_lines else ""), encoding="utf-8")


def append_to_index(note_stem: str, title: str, *, dry_run: bool = False) -> None:
    if dry_run:
        return
    skill_notes._ensure_index()
    index_path = skill_notes.note_path(mp.INDEX_NOTE)
    text = index_path.read_text(encoding="utf-8")
    if f"[[{note_stem}]]" in text:
        return
    skill_notes._append_line(mp.INDEX_NOTE, f"- [[{note_stem}]] — {title}\n")


def merge_skill_store(primary_id: str, secondary_id: str, *, dry_run: bool = False) -> None:
    if not dry_run:
        skill_store.merge_note_ids(primary_id, secondary_id)


def split_frontmatter(text: str) -> tuple[str, str]:
    if not text.startswith("---"):
        return "", text
    end = text.find("---", 3)
    if end == -1:
        return "", text
    return text[: end + 3], text[end + 3 :].lstrip("\n")


def update_frontmatter_field(text: str, key: str, value: str) -> str:
    pattern = re.compile(rf"^{re.escape(key)}:\s*.+$", re.MULTILINE)
    line = f"{key}: {value}"
    if pattern.search(text):
        return pattern.sub(line, text, count=1)
    if text.startswith("---"):
        end = text.find("---", 3)
        if end != -1:
            return text[:end] + line + "\n" + text[end:]
    return f"---\n{line}\n---\n\n{text}"


def ensure_tag(text: str, tag: str) -> str:
    tags = mp.parse_tags(text)
    if tag.lower() in [t.lower() for t in tags]:
        return text
    if mp.TAG_LINE_RE.search(text):
        return mp.TAG_LINE_RE.sub(
            lambda m: f"tags: {m.group(1).strip()}, {tag}",
            text,
            count=1,
        )
    return update_frontmatter_field(text, "tags", tag)


def write_note_body(path: Path, frontmatter: str, body: str, *, dry_run: bool = False) -> None:
    if dry_run:
        return
    if frontmatter:
        path.write_text(f"{frontmatter}\n\n{body.rstrip()}\n", encoding="utf-8")
    else:
        path.write_text(f"{body.rstrip()}\n", encoding="utf-8")


def write_note_body_safe(
    path: Path,
    frontmatter: str,
    body: str,
    *,
    prior_raw: str,
    dry_run: bool = False,
) -> bool:
    old_body = mp.strip_frontmatter(prior_raw).strip()
    new_body = body.strip()
    if old_body and len(new_body) < max(48, len(old_body) // 3):
        if mp.body_is_effectively_empty(new_body) or len(new_body) < len(old_body) // 3:
            log_event(
                "memory_guardian_skip_empty_write",
                note_id=path.name,
                old_len=len(old_body),
                new_len=len(new_body),
            )
            return False
    write_note_body(path, frontmatter, body, dry_run=dry_run)
    return True


def merge_notes(
    primary: mp.ParsedNote,
    secondary: mp.ParsedNote,
    report: GuardianReport,
    all_notes: list[mp.ParsedNote],
    *,
    dry_run: bool = False,
) -> None:
    profile = NotePolicy.resolve(primary)
    if profile.l3_merge == MergePolicy.FORBIDDEN:
        report.plan("skip_merge", primary.note_id, target_id=secondary.note_id, reason="policy forbidden")
        return

    new_links = merge_wikilinks(primary, secondary)
    if new_links:
        if dry_run:
            report.plan("link_add", primary.note_id, reason=f"merge links: {new_links[:3]}")
        else:
            report.links_added += append_links_to_note(primary.path, new_links)

    if not dry_run:
        if primary.is_skill and secondary.instruction:
            pri_inst = primary.instruction
            sec_inst = secondary.instruction
            pri_score = sum(1 for k in ("WHEN:", "WHY:", "DO:") if k in pri_inst.upper())
            sec_score = sum(1 for k in ("WHEN:", "WHY:", "DO:") if k in sec_inst.upper())
            if sec_score > pri_score or (sec_score == pri_score and len(sec_inst) > len(pri_inst)):
                skill_notes.update_instruction(primary.note_id, sec_inst)

        if not primary.is_skill and secondary.body.strip():
            pri_body = mp.strip_frontmatter(primary.path.read_text(encoding="utf-8"))
            sec_body = secondary.body.strip()
            if sec_body and sec_body not in pri_body:
                merged_body = (
                    pri_body.rstrip()
                    + f"\n\n<!-- merged from [[{secondary.path.stem}]] -->\n\n"
                    + sec_body
                )
                fm, _ = split_frontmatter(primary.path.read_text(encoding="utf-8"))
                write_note_body_safe(primary.path, fm, merged_body, prior_raw=primary.raw)

        if primary.is_skill:
            merge_skill_store(primary.note_id, secondary.note_id)
            remove_from_index(secondary.path.stem)
            secondary.path.unlink(missing_ok=True)
        else:
            secondary.path.unlink(missing_ok=True)

        _guardian_store.set_note_hash(secondary.note_id, "")
    else:
        report.plan(
            "merge",
            primary.note_id,
            target_id=secondary.note_id,
            reason="heuristic duplicate",
        )
        report.plan("delete", secondary.note_id, reason="merged into primary")

    track_reindex(report, primary.note_id)
    track_delete(report, secondary.note_id)
    report.merged += 1
    report.record_action("merge")
    log_event(
        "memory_guardian_merged",
        primary=primary.note_id,
        secondary=secondary.note_id,
        is_skill=primary.is_skill,
        dry_run=dry_run,
    )


def find_duplicates(candidate: mp.ParsedNote, pool: list[mp.ParsedNote]) -> mp.ParsedNote | None:
    from app.memory.guardian.store import parse_created

    thr = settings.memory_guardian_duplicate_threshold
    skip_hours = timedelta(hours=settings.memory_guardian_dedup_skip_hours)
    now = datetime.now(timezone.utc)
    best: tuple[float, mp.ParsedNote] | None = None
    for other in pool:
        if other.note_id == candidate.note_id:
            continue
        if _skip_heuristic_dedup(candidate, other, skip_hours=skip_hours, now=now, parse_created=parse_created):
            continue
        sim = skill_similarity(candidate, other) if candidate.is_skill else note_similarity(candidate, other)
        if sim >= thr and (best is None or sim > best[0]):
            best = (sim, other)
    return best[1] if best else None


def _skip_heuristic_dedup(
    a: mp.ParsedNote,
    b: mp.ParsedNote,
    *,
    skip_hours: timedelta,
    now: datetime,
    parse_created,
) -> bool:
    for note in (a, b):
        row = _guardian_store._row(note.note_id)
        if not row or not row["last_touched_at"]:
            continue
        if row["touch_source"] not in ("agent", "conflict"):
            continue
        touched = parse_created(row["last_touched_at"])
        if touched and now - touched < skip_hours:
            return True
    return False


def maybe_rename_note(
    note: mp.ParsedNote,
    report: GuardianReport,
    all_notes: list[mp.ParsedNote],
    *,
    dry_run: bool = False,
) -> mp.ParsedNote:
    if note.path.stem == mp.INDEX_NOTE:
        return note
    target = expected_stem(note)
    if note.path.stem == target:
        return note
    bl = len(backlink_stems(note.path.stem, all_notes))
    if not NotePolicy.allow_rename(note, backlink_count=bl):
        return note
    if dry_run:
        report.plan("rename", note.note_id, target_id=f"{target}.md", reason="slug mismatch")
        report.renamed += 1
        report.record_action("rename")
        return note
    new_id, err = rename_note_file(memory_dir(), note.note_id, target, allow_suffix=True)
    if err:
        report.errors.append(f"{note.note_id}: rename {target}: {err}")
        return note
    if note.is_skill:
        skill_store.rename_note_id(note.note_id, new_id)
    if note.note_id != new_id:
        track_delete(report, note.note_id)
        cascade_reindex_after_rename(report, note.note_id, new_id, all_notes)
    track_reindex(report, new_id)
    _guardian_store.set_note_hash(note.note_id, "")
    report.renamed += 1
    report.record_action("rename")
    log_event("memory_guardian_renamed", from_id=note.note_id, to_id=new_id)
    return mp.parse_note(memory_dir() / new_id)


def apply_hygiene(
    note: mp.ParsedNote,
    all_notes: list[mp.ParsedNote],
    report: GuardianReport,
    *,
    skip_auto_links: bool = False,
    allow_link_prune: bool = False,
    dry_run: bool = False,
) -> mp.ParsedNote:
    from app.memory.hygiene import repair_note_hygiene

    stems = {n.path.stem for n in all_notes}
    if dry_run:
        from app.memory.hygiene import note_needs_hygiene

        if note_needs_hygiene(note, stems, all_notes, skip_auto_links=skip_auto_links):
            report.plan("metadata", note.note_id, reason="hygiene needed")
            report.metadata_fixed += 1
        if note.path.stem != expected_stem(note):
            return maybe_rename_note(note, report, all_notes, dry_run=True)
        return note

    hy = repair_note_hygiene(
        note,
        all_notes,
        valid_stems=stems,
        skip_auto_links=skip_auto_links,
        allow_link_prune=allow_link_prune,
    )
    if hy.metadata_changed:
        report.metadata_fixed += 1
        report.record_action("metadata")
    if hy.links_added or hy.links_removed:
        report.links_fixed += 1
        report.links_added += hy.links_added
        report.links_removed += hy.links_removed
        report.record_action("links")
    if hy.changed or hy.slug_mismatch:
        note = mp.parse_note(note.path)
        track_reindex(report, note.note_id)
    if hy.slug_mismatch or note.path.stem != expected_stem(note):
        note = maybe_rename_note(note, report, all_notes)
    return note


def collect_link_targets(
    note: mp.ParsedNote,
    all_notes: list[mp.ParsedNote],
    *,
    skip: bool = False,
) -> list[str]:
    if skip:
        return []
    targets: list[str] = []
    if note.is_skill and mp.INDEX_NOTE not in note.links:
        targets.append(mp.INDEX_NOTE)
    for rel in mp.suggest_related(note, all_notes, limit=settings.memory_guardian_suggest_links_limit):
        stem = rel.replace(".md", "")
        if stem not in note.links and stem != note.path.stem:
            targets.append(stem)
    return targets


def needs_skill_repair(note: mp.ParsedNote) -> bool:
    canonical = mp.effective_skill_title(note)
    h1_ok = note.body.lstrip().startswith(f"# {canonical}") or note.body.lstrip().startswith(
        f"# SKILL: {canonical.removeprefix('SKILL:').strip()}"
    )
    slug_ok = note.path.stem == expected_stem(note) or note.path.stem == mp.INDEX_NOTE
    body_ok = not mp.body_is_effectively_empty(note.body)
    return not (
        body_ok
        and note.created
        and "skill" in [t.lower() for t in note.tags]
        and note.has_skill_heading
        and h1_ok
        and slug_ok
        and note.has_error_field
        and note.has_tool_field
        and note.has_instruction_section
        and note.instruction_has_when
        and note.instruction_has_do
        and note.has_links_section
        and mp.INDEX_NOTE in note.links
    )


def sync_skill_h1(body: str, title: str) -> str:
    canonical = normalize_skill_title(title)
    heading = f"# {canonical}\n"
    if body.lstrip().startswith("#"):
        first_end = body.find("\n")
        rest = body[first_end + 1 :] if first_end != -1 else ""
        return heading + rest.lstrip("\n")
    return heading + "\n" + body.lstrip()


def default_instruction(note: mp.ParsedNote) -> str:
    if note.instruction.strip():
        patched = note.instruction.strip()
        upper = patched.upper()
        if "WHEN:" not in upper:
            patched = "WHEN: [умова]\n" + patched
        if "WHY:" not in upper:
            patched += "\nWHY: [причина в sandbox]"
        if "DO:" not in upper:
            patched += "\nDO: [конкретна дія]"
        return patched
    return (
        "WHEN: [умова помилки]\n"
        "WHY: [чому в HiveSpan sandbox]\n"
        "DO: [конкретна альтернатива]\n"
        "NOT: [що не робити]"
    )


def recover_skill_body(note: mp.ParsedNote) -> str | None:
    row = skill_store.find_by_note(note.note_id)
    if not row:
        return None
    title = mp.effective_skill_title(note)
    instruction = (row.get("instruction") or "").strip()
    if not instruction:
        return None
    err = note.error_core or row["error_core"] or "уточни тригер помилки"
    tool = note.tool or row["tool"] or "run_script"
    return (
        f"# {title}\n\n"
        f"**Помилка:** `{err}`\n\n"
        f"**Інструмент:** `{tool}`\n\n"
        f"{mp.INSTRUCTION_HEADER}\n\n{instruction}\n\n"
        f"{mp.LINKS_HEADER}\n\n- [[{mp.INDEX_NOTE}]]\n"
    )


def repair_skill(
    note: mp.ParsedNote,
    all_notes: list[mp.ParsedNote],
    report: GuardianReport,
    *,
    skip_auto_links: bool = False,
    dry_run: bool = False,
) -> tuple[int, mp.ParsedNote]:
    slug_mismatch = note.path.stem != expected_stem(note) and note.path.stem != mp.INDEX_NOTE
    stems = {n.path.stem for n in all_notes}
    from app.memory.hygiene import note_needs_hygiene

    hygiene_needed = note_needs_hygiene(note, stems, all_notes, skip_auto_links=skip_auto_links)
    if not needs_skill_repair(note) and not hygiene_needed and not slug_mismatch:
        return 0, note

    if dry_run:
        report.plan("metadata", note.note_id, reason="skill repair")
        if slug_mismatch:
            note = maybe_rename_note(note, report, all_notes, dry_run=True)
        return 1, note

    text = note.path.read_text(encoding="utf-8")
    prior_raw = text
    fm, _ = split_frontmatter(text)
    if not note.created:
        text = update_frontmatter_field(text, "created", mp.utc_now_iso())
        fm, _ = split_frontmatter(text)
    if "skill" not in [t.lower() for t in mp.parse_tags(text)]:
        text = ensure_tag(text, "skill")
        fm, _ = split_frontmatter(text)
    canonical_title = mp.effective_skill_title(note)
    if note.title != canonical_title:
        text = update_frontmatter_field(text, "title", canonical_title)
        fm, _ = split_frontmatter(text)

    body = mp.strip_frontmatter(text)
    if mp.body_is_effectively_empty(body):
        recovered = recover_skill_body(note)
        if recovered:
            body = recovered
        note = mp.parse_note(note.path)

    body = sync_skill_h1(body, canonical_title)
    if not note.has_skill_heading and not body.lstrip().startswith("#"):
        body = f"# {canonical_title}\n\n{body.lstrip()}"

    if not note.has_error_field:
        err = note.error_core or "уточни тригер помилки"
        if "**Помилка:**" not in body:
            lines = body.split("\n", 1)
            body = lines[0] + f"\n\n**Помилка:** `{err}`\n\n" + (lines[1] if len(lines) > 1 else "")

    if not note.has_tool_field and "**Інструмент:**" not in body:
        tool = note.tool or "run_script"
        if "**Помилка:**" in body:
            idx = body.find("**Помилка:**")
            line_end = body.find("\n", idx)
            insert = line_end + 1 if line_end != -1 else len(body)
            body = body[:insert] + f"\n**Інструмент:** `{tool}`\n" + body[insert:]

    if not note.has_instruction_section:
        body = body.rstrip() + f"\n\n{mp.INSTRUCTION_HEADER}\n\n{default_instruction(note)}\n"
    elif not (note.instruction_has_when and note.instruction_has_do):
        skill_notes.update_instruction(note.note_id, default_instruction(note))
        body = mp.strip_frontmatter(note.path.read_text(encoding="utf-8"))
        body = sync_skill_h1(body, canonical_title)

    targets = collect_link_targets(note, all_notes, skip=skip_auto_links)
    links_added = 0
    if targets and mp.LINKS_HEADER not in body:
        body = body.rstrip() + f"\n\n{mp.LINKS_HEADER}\n\n" + "\n".join(f"- [[{t}]]" for t in targets) + "\n"
        links_added = len(targets)

    write_note_body_safe(note.path, fm, body, prior_raw=prior_raw)
    note = mp.parse_note(note.path)
    note = apply_hygiene(
        note,
        all_notes,
        report,
        skip_auto_links=skip_auto_links,
        allow_link_prune=False,
    )

    if note.is_skill and (mp.INDEX_NOTE in note.links or mp.INDEX_NOTE in targets):
        append_to_index(note.path.stem, canonical_title)
    changed = content_hash(note.path.read_text(encoding="utf-8")) != content_hash(prior_raw)
    return (links_added if links_added else (1 if changed else 0)), note


def repair_regular(
    note: mp.ParsedNote,
    all_notes: list[mp.ParsedNote],
    report: GuardianReport,
    *,
    skip_auto_links: bool = False,
    dry_run: bool = False,
) -> tuple[int, mp.ParsedNote]:
    slug_mismatch = note.path.stem != expected_stem(note) and note.path.stem != mp.INDEX_NOTE
    stems = {n.path.stem for n in all_notes}
    from app.memory.hygiene import note_needs_hygiene

    needs = note_needs_hygiene(note, stems, all_notes, skip_auto_links=skip_auto_links)
    if not needs and not slug_mismatch:
        return 0, note

    prior_raw = note.path.read_text(encoding="utf-8")
    la0, lr0, mf0 = report.links_added, report.links_removed, report.metadata_fixed
    note = apply_hygiene(
        note,
        all_notes,
        report,
        skip_auto_links=skip_auto_links,
        allow_link_prune=False,
        dry_run=dry_run,
    )
    if dry_run:
        return 1, note
    changed = content_hash(note.path.read_text(encoding="utf-8")) != content_hash(prior_raw)
    touched = (
        (report.links_added - la0)
        + (report.links_removed - lr0)
        + (report.metadata_fixed - mf0)
        + (1 if report.renamed else 0)
    )
    return (1 if changed or touched else 0), note


def repair_append_only(
    note: mp.ParsedNote,
    all_notes: list[mp.ParsedNote],
    report: GuardianReport,
    *,
    dry_run: bool = False,
) -> int:
    existing = mp.parse_links_section(note.body)
    if len(existing) >= settings.memory_link_max_auto_links:
        return 0
    targets = collect_link_targets(note, all_notes, skip=False)
    new_targets = [t for t in targets if t not in existing and t != note.path.stem]
    if not new_targets:
        return 0
    cap = settings.memory_link_max_auto_links - len(existing)
    to_add = new_targets[: max(0, cap)]
    if dry_run:
        report.plan("link_add", note.note_id, reason=f"append-only: {to_add[:3]}")
        report.append_only += 1
        report.links_added += len(to_add)
        track_reindex(report, note.note_id)
        return len(to_add)
    added = append_links_to_note(note.path, to_add)
    if added:
        report.append_only += 1
        report.links_added += added
        track_reindex(report, note.note_id)
    return added
