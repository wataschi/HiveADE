"""Механічна верифікація фактів DAG-вузлів (fail-closed, код — не LLM).

Патерни: ReasonGraph (chunk_id існує до LLM), Deep-research-agent
(source_ids min_length=1), PIC (trusted evidence перед high-impact діями).
"""
from __future__ import annotations

from dataclasses import dataclass

from app.pipeline.research.dag.graph import ResearchFact, ResearchNode

MIN_AUDITOR_SCORE = 0.6
MIN_FACT_WEIGHT = 0.3
INJECTION_MARKER = "[SUSPECTED_INJECTION]"


@dataclass(frozen=True)
class FactIssue:
    fact_id: str
    reason: str


def _fact_text(fact: ResearchFact | dict[str, object]) -> str:
    if isinstance(fact, ResearchFact):
        return (fact.text or "").strip()
    return str(fact.get("text", "")).strip()


def _fact_url(fact: ResearchFact | dict[str, object]) -> str:
    if isinstance(fact, ResearchFact):
        return (fact.url or "").strip()
    return str(fact.get("url", "")).strip()


def _fact_source(fact: ResearchFact | dict[str, object]) -> str:
    if isinstance(fact, ResearchFact):
        return (fact.source or "").strip()
    return str(fact.get("source", "")).strip()


def _fact_id(fact: ResearchFact | dict[str, object], index: int) -> str:
    if isinstance(fact, ResearchFact):
        return fact.id or f"f-{index + 1}"
    raw = fact.get("id")
    return str(raw) if raw else f"f-{index + 1}"


def has_provenance(fact: ResearchFact | dict[str, object]) -> bool:
    """Факт має прив'язку до джерела (URL або named source)."""
    return bool(_fact_url(fact) or _fact_source(fact))


def validate_facts(facts: list[ResearchFact]) -> tuple[list[ResearchFact], list[FactIssue]]:
    """Розділити факти на придатні до аудиту та відхилені механічно."""
    valid: list[ResearchFact] = []
    issues: list[FactIssue] = []
    for index, fact in enumerate(facts):
        fid = _fact_id(fact, index)
        text = _fact_text(fact)
        if not text:
            issues.append(FactIssue(fid, "empty text"))
            continue
        if INJECTION_MARKER in text:
            issues.append(FactIssue(fid, "suspected injection"))
            continue
        if not has_provenance(fact):
            issues.append(FactIssue(fid, "no source"))
            continue
        valid.append(fact)
    return valid, issues


def pre_audit_gate(node: ResearchNode) -> tuple[bool, str]:
    """Перед викликом Auditor: чи є що перевіряти.

    Returns (proceed, reject_reason). proceed=False → reject без LLM.
    """
    raw = node.collected_facts or node.facts
    if not raw:
        return False, "no facts collected by Guide"
    valid, issues = validate_facts(raw)
    if not valid:
        reasons = ", ".join(sorted({i.reason for i in issues})) or "invalid facts"
        return False, reasons
    return True, ""


def enforce_auditor_verdict(
    node: ResearchNode,
    *,
    verdict: str,
    score: float,
    audited_facts: list[ResearchFact] | None,
) -> tuple[str, list[ResearchFact], str]:
    """Після відповіді Auditor: механічно підтвердити або відхилити.

    Returns (final_verdict, accepted_facts, mechanical_note).
    """
    facts = list(audited_facts or node.facts)
    valid, issues = validate_facts(facts)
    weighted = [f for f in valid if f.weight >= MIN_FACT_WEIGHT]

    notes: list[str] = []
    if issues:
        notes.append(
            "mechanical: dropped "
            + ", ".join(f"{i.fact_id} ({i.reason})" for i in issues[:5])
        )

    if verdict.lower() != "approved":
        return "rejected", weighted or valid, "; ".join(notes)

    if score < MIN_AUDITOR_SCORE:
        notes.append(f"mechanical: score {score:.2f} < {MIN_AUDITOR_SCORE}")
        return "rejected", weighted or valid, "; ".join(notes)

    if not weighted:
        notes.append("mechanical: no facts with sufficient weight and provenance")
        return "rejected", [], "; ".join(notes)

    return "approved", weighted, "; ".join(notes)


def count_verified_nodes(nodes: list[dict[str, object]]) -> int:
    """Підрахунок верифікованих вузлів для UI/API."""
    return sum(
        1 for n in nodes if str(n.get("status", "")) in ("approved", "written")
    )


def count_rejected_nodes(nodes: list[dict[str, object]]) -> int:
    return sum(1 for n in nodes if str(n.get("status", "")) == "rejected")
