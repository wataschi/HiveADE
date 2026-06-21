"""Note-type policies: cooldown, merge, rename rules for Guardian."""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

from app.config import settings
from app.memory import parser as mp

_RESEARCH_DEEP = re.compile(r"^research-[a-f0-9]{8,}-t\d+-f", re.I)
_RESEARCH = re.compile(r"^research-", re.I)
_ERROR_LOG = re.compile(r"^skill-error-", re.I)
_SKILL = re.compile(r"^skill-", re.I)


class NoteType(str, Enum):
    SKILL = "skill"
    RESEARCH = "research"
    RESEARCH_DEEP = "research-deep"
    ERROR_LOG = "error-log"
    SYSTEM = "system"
    NOTE = "note"


class MergePolicy(str, Enum):
    AGGRESSIVE = "aggressive"
    CONSERVATIVE = "conservative"
    FORBIDDEN = "forbidden"


class RenamePolicy(str, Enum):
    AGGRESSIVE = "aggressive"
    CONSERVATIVE = "conservative"
    MINIMAL = "minimal"
    NONE = "none"


@dataclass(frozen=True)
class PolicyProfile:
    note_type: NoteType
    cooldown_hours: int
    l3_merge: MergePolicy
    rename: RenamePolicy
    allow_l3_merge: bool = True
    allow_delete: bool = True


class NotePolicy:
    """Єдиний policy engine для dedup, cooldown, merge."""

    @staticmethod
    def classify(note: mp.ParsedNote) -> NoteType:
        stem = note.path.stem.lower()
        tags = {t.lower() for t in note.tags}

        if stem == mp.INDEX_NOTE or "index" in tags and stem.endswith("skills-index"):
            return NoteType.SYSTEM
        if _RESEARCH_DEEP.match(stem):
            return NoteType.RESEARCH_DEEP
        if _ERROR_LOG.match(stem):
            return NoteType.ERROR_LOG
        if note.is_skill or "skill" in tags or _SKILL.match(stem):
            return NoteType.SKILL
        if "research" in tags or _RESEARCH.match(stem):
            return NoteType.RESEARCH
        return NoteType.NOTE

    @staticmethod
    def resolve(note: mp.ParsedNote) -> PolicyProfile:
        ntype = NotePolicy.classify(note)
        if ntype == NoteType.SYSTEM:
            return PolicyProfile(
                note_type=ntype,
                cooldown_hours=0,
                l3_merge=MergePolicy.FORBIDDEN,
                rename=RenamePolicy.NONE,
                allow_l3_merge=False,
                allow_delete=False,
            )
        if ntype == NoteType.RESEARCH_DEEP:
            return PolicyProfile(
                note_type=ntype,
                cooldown_hours=settings.memory_guardian_cooldown_research_hours,
                l3_merge=MergePolicy.FORBIDDEN,
                rename=RenamePolicy.MINIMAL,
                allow_l3_merge=False,
            )
        if ntype == NoteType.ERROR_LOG:
            return PolicyProfile(
                note_type=ntype,
                cooldown_hours=settings.memory_guardian_cooldown_error_log_hours,
                l3_merge=MergePolicy.AGGRESSIVE,
                rename=RenamePolicy.AGGRESSIVE,
            )
        if ntype == NoteType.RESEARCH:
            return PolicyProfile(
                note_type=ntype,
                cooldown_hours=settings.memory_guardian_cooldown_research_hours,
                l3_merge=MergePolicy.CONSERVATIVE,
                rename=RenamePolicy.CONSERVATIVE,
            )
        if ntype == NoteType.SKILL:
            return PolicyProfile(
                note_type=ntype,
                cooldown_hours=settings.memory_guardian_cooldown_skill_hours,
                l3_merge=MergePolicy.AGGRESSIVE,
                rename=RenamePolicy.AGGRESSIVE,
            )
        return PolicyProfile(
            note_type=ntype,
            cooldown_hours=settings.memory_guardian_cooldown_hours,
            l3_merge=MergePolicy.CONSERVATIVE,
            rename=RenamePolicy.CONSERVATIVE,
        )

    @staticmethod
    def cooldown_hours_for(note: mp.ParsedNote) -> int:
        return NotePolicy.resolve(note).cooldown_hours

    @staticmethod
    def should_hitl_merge(note: mp.ParsedNote, cluster_size: int) -> bool:
        profile = NotePolicy.resolve(note)
        if profile.l3_merge == MergePolicy.FORBIDDEN:
            return True
        if cluster_size >= settings.memory_guardian_hitl_merge_min_cluster_size:
            return True
        if (
            profile.note_type == NoteType.RESEARCH
            and settings.memory_guardian_hitl_research_merge
        ):
            return True
        return False

    @staticmethod
    def allow_rename(note: mp.ParsedNote, *, backlink_count: int = 0) -> bool:
        profile = NotePolicy.resolve(note)
        if profile.rename == RenamePolicy.NONE:
            return False
        if profile.rename == RenamePolicy.MINIMAL:
            return backlink_count <= 2
        if profile.rename == RenamePolicy.CONSERVATIVE and backlink_count > 5:
            return False
        return True
