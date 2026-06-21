"""Quality and confidence metrics for chat pipeline responses."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class QualityReport:
    confidence: float = 0.0
    confidence_label: str = "medium"
    sources_count: int = 0
    notes_updated: list[str] = field(default_factory=list)
    notes_created: list[str] = field(default_factory=list)
    iterations: int = 1
    claims_verified: int = 0
    claims_rejected: int = 0
    entropy: float | None = None
    source_urls: list[str] = field(default_factory=list)
    source_note_ids: list[str] = field(default_factory=list)
    task_mode: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def markdown_summary(self) -> str:
        pct = int(round(self.confidence * 100))
        parts = [f"**Впевненість:** {pct}% ({self.confidence_label})"]
        if self.sources_count:
            parts.append(f"**Джерел:** {self.sources_count}")
        if self.iterations > 1:
            parts.append(f"**Ітерацій:** {self.iterations}")
        if self.claims_verified or self.claims_rejected:
            parts.append(
                f"**Перевірено тверджень:** {self.claims_verified} ✓ / {self.claims_rejected} ✗"
            )
        if self.notes_created:
            parts.append(f"**Створено нотаток:** {', '.join(self.notes_created[:5])}")
        if self.notes_updated:
            parts.append(f"**Оновлено нотаток:** {', '.join(self.notes_updated[:5])}")
        if self.entropy is not None:
            parts.append(f"**Entropy:** {self.entropy:.3f}")
        return " · ".join(parts)


def confidence_label(score: float) -> str:
    if score >= 0.75:
        return "high"
    if score >= 0.45:
        return "medium"
    return "low"


def research_quality_from_status(status: dict[str, Any]) -> dict[str, Any]:
    """Прогрес research-pipeline для UI (не «впевненість LLM»).

    H (entropy) — ентропія Шеннона розподілу фактів у бітах; може бути >1.
    Не використовуйте `1 - H` як відсоток впевненості.
    """
    nodes = status.get("dag_nodes") or []
    total_nodes = len(nodes)
    verified = int(status.get("nodes_verified", status.get("claims_verified", 0)))
    rejected = int(status.get("nodes_rejected", status.get("claims_rejected", 0)))
    if total_nodes and verified == 0 and not status.get("nodes_verified"):
        verified = sum(
            1 for n in nodes if str(n.get("status", "")) in ("approved", "written")
        )
        rejected = sum(1 for n in nodes if str(n.get("status", "")) == "rejected")
    facts_collected = int(status.get("facts_collected", status.get("documents", 0)) or 0)
    facts_verified = int(status.get("facts_verified", status.get("findings", 0)) or 0)
    if not facts_collected:
        facts_collected = int(status.get("documents", 0) or status.get("findings", 0))
    entropy = float(status.get("entropy", 0.0))
    components = status.get("convergence_components") or {}
    delta_i = float(status.get("delta_I", components.get("delta_I", 0.0)))

    progress = (verified / total_nodes) if total_nodes > 0 else 0.0
    confidence = max(0.0, min(1.0, progress))
    agent_max_steps = int(status.get("agent_max_steps", 0) or 0)

    return {
        "confidence": confidence,
        "confidence_label": confidence_label(confidence),
        "iterations": int(status.get("iteration", 0)),
        "claims_verified": verified,
        "claims_rejected": rejected,
        "sources_count": facts_collected,
        "facts_collected": facts_collected,
        "facts_verified": facts_verified,
        "entropy": entropy,
        "delta_I": delta_i,
        "nodes_total": total_nodes,
        "nodes_verified": verified,
        "nodes_rejected": rejected,
        "agent_max_steps": agent_max_steps,
        "pipeline_phase": status.get("phase", ""),
        "task_mode": "research",
    }
