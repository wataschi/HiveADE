"""Memory Guardian — modular pipeline (L0–L3)."""
from app.memory.guardian.consolidator import run_topic_consolidation
from app.memory.guardian.dedup_gate import DedupDecision, DedupGate
from app.memory.guardian.paths import (
    apply_hierarchy_migration,
    load_notes_from_disk,
    plan_hierarchy_migration,
    virtual_path_for,
)
from app.memory.guardian.pipeline import (
    load_all_notes,
    run_guardian_full_pass,
    run_guardian_pass,
    run_l1_cooldown_pass,
)
from app.memory.guardian.policies import NotePolicy, NoteType, PolicyProfile
from app.memory.guardian.reporting import GuardianReport, guardian_report_dict, last_run_summary
from app.memory.guardian.runtime import (
    clear_research_cooldown,
    guardian_runtime_status,
    is_guardian_background_running,
    request_guardian_pass_cancel,
    start_memory_guardian,
    stop_memory_guardian,
    stop_memory_guardian_background,
    touch_note_from_agent,
)
from app.memory.guardian.store import GuardianStore, _guardian_store
from app.memory.guardian.worker import schedule_pass, worker_status

_load_all_notes = load_all_notes

__all__ = [
    "DedupDecision",
    "DedupGate",
    "GuardianReport",
    "GuardianStore",
    "NotePolicy",
    "NoteType",
    "PolicyProfile",
    "_guardian_store",
    "_load_all_notes",
    "apply_hierarchy_migration",
    "clear_research_cooldown",
    "guardian_report_dict",
    "guardian_runtime_status",
    "is_guardian_background_running",
    "last_run_summary",
    "load_all_notes",
    "load_notes_from_disk",
    "plan_hierarchy_migration",
    "request_guardian_pass_cancel",
    "run_guardian_full_pass",
    "run_guardian_pass",
    "run_l1_cooldown_pass",
    "run_topic_consolidation",
    "schedule_pass",
    "start_memory_guardian",
    "stop_memory_guardian",
    "stop_memory_guardian_background",
    "touch_note_from_agent",
    "virtual_path_for",
    "worker_status",
]
