"""Virtual hierarchical paths and optional migration for Memory volume."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from app.config import settings
from app.memory import parser as mp
from app.memory.guardian.policies import NotePolicy, NoteType

_RESEARCH_NODE = re.compile(r"^research-([a-f0-9]{8,})-(.+)$", re.I)
_RESEARCH_DEEP = re.compile(r"^research-([a-f0-9]{8,})-t(\d+)-f", re.I)


@dataclass
class VirtualPath:
    relative: str
    category: str  # skills | research | archive | system | root


def memory_root() -> Path:
    d = Path(settings.memory_dir)
    d.mkdir(parents=True, exist_ok=True)
    return d


def virtual_path_for(note: mp.ParsedNote) -> VirtualPath:
    stem = note.path.stem
    ntype = NotePolicy.classify(note)

    if ntype == NoteType.SYSTEM:
        return VirtualPath(relative=f".system/{stem}.md", category="system")
    if ntype == NoteType.SKILL or ntype == NoteType.ERROR_LOG:
        return VirtualPath(relative=f"skills/{stem}.md", category="skills")

    deep = _RESEARCH_DEEP.match(stem)
    if deep:
        pid, tier = deep.group(1), deep.group(2)
        return VirtualPath(
            relative=f"research/{pid}/deep-dive/{stem}.md",
            category="research",
        )

    node = _RESEARCH_NODE.match(stem)
    if node or ntype == NoteType.RESEARCH:
        pid = node.group(1) if node else stem.split("-")[1] if stem.startswith("research-") else "misc"
        return VirtualPath(relative=f"research/{pid}/nodes/{stem}.md", category="research")

    if "archive" in {t.lower() for t in note.tags} or ntype == NoteType.RESEARCH_DEEP:
        return VirtualPath(relative=f"archive/{stem}.md", category="archive")

    return VirtualPath(relative=f"{stem}.md", category="root")


def iter_note_paths(*, flat_only: bool | None = None) -> list[Path]:
    """Усі markdown-файли Memory (flat або recursive)."""
    root = memory_root()
    hierarchical = settings.memory_guardian_hierarchical_paths if flat_only is None else not flat_only
    if hierarchical:
        return sorted(p for p in root.rglob("*.md") if p.is_file() and ".system" not in p.parts)
    return sorted(p for p in root.glob("*.md") if p.is_file())


def load_notes_from_disk() -> list[mp.ParsedNote]:
    return [mp.parse_note(p) for p in iter_note_paths()]


@dataclass
class MigrationPlan:
    moves: list[tuple[str, str]]
    link_rewrites: int = 0


def plan_hierarchy_migration(all_notes: list[mp.ParsedNote] | None = None) -> MigrationPlan:
    notes = all_notes or load_notes_from_disk()
    moves: list[tuple[str, str]] = []
    root = memory_root()
    for note in notes:
        if note.path.stem == mp.INDEX_NOTE:
            continue
        vp = virtual_path_for(note)
        target = root / vp.relative
        if note.path.resolve() == target.resolve():
            continue
        if target.is_file() and target != note.path:
            continue
        moves.append((note.note_id, vp.relative))
    return MigrationPlan(moves=moves)


def apply_hierarchy_migration(
    plan: MigrationPlan,
    *,
    dry_run: bool = True,
) -> dict[str, int]:
    root = memory_root()
    moved = 0
    for old_id, rel in plan.moves:
        src = root / Path(old_id).name if (root / Path(old_id).name).is_file() else None
        if src is None:
            for p in root.rglob(Path(old_id).name):
                src = p
                break
        if src is None or not src.is_file():
            continue
        dst = root / rel
        if dry_run:
            moved += 1
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        text = src.read_text(encoding="utf-8")
        if "path:" not in text[:400]:
            line = f"path: {rel.replace('.md', '')}\n"
            if text.startswith("---"):
                end = text.find("---", 3)
                if end != -1:
                    text = text[:end] + line + text[end:]
        dst.write_text(text, encoding="utf-8")
        if src != dst:
            src.unlink(missing_ok=True)
        moved += 1
    return {"moved": moved, "planned": len(plan.moves)}
