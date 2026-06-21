"""Типізований контракт даних research-pipeline.

Єдине джерело правди для обміну між стадіями: кожна стадія читає лише
дозволені ключі контексту і пише лише у свій namespace. Елементи списків —
прості dict-и (JSON від LLM), нормалізовані хелперами нижче.

Ключове правило (механічне, не LLM): claim без evidence_ids або з
посиланнями на невідомі факти → автоматично у claims_rejected.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any


# ── Хелпери нормалізації елементів ───────────────────────────────────


def _as_str_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(v) for v in value if v is not None]
    if value is None:
        return []
    return [str(value)]


def _as_dict_list(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [v for v in value if isinstance(v, dict)]


def normalize_item(item: dict[str, Any], prefix: str, index: int) -> dict[str, Any]:
    """Гарантувати наявність id у елемента (LLM інколи його пропускає)."""
    out = dict(item)
    if not out.get("id"):
        out["id"] = f"{prefix}-{index + 1}"
    out["id"] = str(out["id"])
    return out


def normalize_items(items: Any, prefix: str) -> list[dict[str, Any]]:
    return [normalize_item(it, prefix, i) for i, it in enumerate(_as_dict_list(items))]


# ── Дані стадій ──────────────────────────────────────────────────────


@dataclass
class ResearchMeta:
    goal: str = ""
    iteration: int = 1
    max_iterations: int = 3
    stop_criteria: list[str] = field(default_factory=list)


@dataclass
class ResearchPlan:
    """Planning: план підзапитів і критерії зупинки."""

    queries: list[str] = field(default_factory=list)
    subtopics: list[str] = field(default_factory=list)
    stop_criteria: list[str] = field(default_factory=list)


@dataclass
class RetrievalResult:
    """Information Retrieval: documents[{id, source, content, url}], gaps[]."""

    documents: list[dict[str, Any]] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)


@dataclass
class AnalysisResult:
    """Deep Analysis: findings[{id, text, evidence_ids}], patterns, anomalies, graph_seed."""

    findings: list[dict[str, Any]] = field(default_factory=list)
    patterns: list[dict[str, Any]] = field(default_factory=list)
    anomalies: list[str] = field(default_factory=list)
    graph_seed: dict[str, Any] = field(default_factory=dict)


@dataclass
class HypothesisResult:
    """Hypothesis Testing: hypotheses[{id, text}], verdicts[{id, verdict, confidence, evidence_ids}]."""

    hypotheses: list[dict[str, Any]] = field(default_factory=list)
    verdicts: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class VerificationResult:
    """Verification (двофазна): evidence-фаза після HT, claims-фаза після Synthesis."""

    evidence_verified: list[dict[str, Any]] = field(default_factory=list)
    evidence_unverified: list[dict[str, Any]] = field(default_factory=list)
    claims_verified: list[dict[str, Any]] = field(default_factory=list)
    claims_rejected: list[dict[str, Any]] = field(default_factory=list)
    # item_id -> "verified" | "unverified" | "rejected"
    status_map: dict[str, str] = field(default_factory=dict)


@dataclass
class SynthesisResult:
    """Synthesis: narrative + claims[{id, text, evidence_ids}] + open_questions[]."""

    narrative: str = ""
    claims: list[dict[str, Any]] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)


@dataclass
class KnowledgeResult:
    """Knowledge Organization: граф знань (merge між ітераціями)."""

    entities: list[dict[str, Any]] = field(default_factory=list)
    edges: list[dict[str, Any]] = field(default_factory=list)
    research_suggestions: list[str] = field(default_factory=list)


@dataclass
class ConvergenceState:
    """Evaluate Convergence: кодовий скоринг, history по ітераціях."""

    score: float = 0.0
    components: dict[str, float] = field(default_factory=dict)
    converged: bool = False
    history: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class DeepeningPlan:
    """Iterative Deepening: вхід для IR наступної ітерації."""

    prioritized_gaps: list[str] = field(default_factory=list)
    new_queries: list[str] = field(default_factory=list)


@dataclass
class VizData:
    """Data Visualization — cross-cutting сервіс (не stage)."""

    knowledge_graph_mermaid: str = ""
    convergence_trend: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ResearchPipelineContext:
    meta: ResearchMeta = field(default_factory=ResearchMeta)
    plan: ResearchPlan = field(default_factory=ResearchPlan)
    retrieval: RetrievalResult = field(default_factory=RetrievalResult)
    analysis: AnalysisResult = field(default_factory=AnalysisResult)
    hypotheses: HypothesisResult = field(default_factory=HypothesisResult)
    verification: VerificationResult = field(default_factory=VerificationResult)
    synthesis: SynthesisResult = field(default_factory=SynthesisResult)
    knowledge: KnowledgeResult = field(default_factory=KnowledgeResult)
    convergence: ConvergenceState = field(default_factory=ConvergenceState)
    deepening: DeepeningPlan = field(default_factory=DeepeningPlan)
    viz: VizData = field(default_factory=VizData)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ResearchPipelineContext":
        def load(klass, key):
            value = data.get(key) or {}
            known = {f.name for f in klass.__dataclass_fields__.values()}  # type: ignore[attr-defined]
            return klass(**{k: v for k, v in value.items() if k in known})

        return cls(
            meta=load(ResearchMeta, "meta"),
            plan=load(ResearchPlan, "plan"),
            retrieval=load(RetrievalResult, "retrieval"),
            analysis=load(AnalysisResult, "analysis"),
            hypotheses=load(HypothesisResult, "hypotheses"),
            verification=load(VerificationResult, "verification"),
            synthesis=load(SynthesisResult, "synthesis"),
            knowledge=load(KnowledgeResult, "knowledge"),
            convergence=load(ConvergenceState, "convergence"),
            deepening=load(DeepeningPlan, "deepening"),
            viz=load(VizData, "viz"),
        )

    # ── Зручні зрізи (контракти стадій) ──────────────────────────────

    def evidence_ids(self) -> set[str]:
        """Усі id фактів, на які можуть посилатися claims (findings + verdicts)."""
        ids = {str(f.get("id")) for f in self.analysis.findings if f.get("id")}
        ids |= {str(v.get("id")) for v in self.hypotheses.verdicts if v.get("id")}
        return ids

    def verified_evidence_ids(self) -> set[str]:
        return {str(i.get("id")) for i in self.verification.evidence_verified if i.get("id")}


# ── Механічна валідація claims → evidence_ids ────────────────────────


def enforce_claim_evidence(
    claims: list[dict[str, Any]],
    known_evidence_ids: set[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Розділити claims на (придатні до верифікації, відхилені механічно).

    Відхиляються claims без evidence_ids та claims, що посилаються лише на
    невідомі факти. Це код, не LLM — гарантія, що Synthesis не "домислює".
    """
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for raw in claims:
        claim = dict(raw)
        ids = [str(e) for e in _as_str_list(claim.get("evidence_ids"))]
        valid = [e for e in ids if e in known_evidence_ids]
        if not ids:
            claim["reject_reason"] = "no evidence_ids"
            rejected.append(claim)
        elif not valid:
            claim["reject_reason"] = f"unknown evidence_ids: {ids}"
            rejected.append(claim)
        else:
            claim["evidence_ids"] = valid
            accepted.append(claim)
    return accepted, rejected


def merge_knowledge(base: KnowledgeResult, update: KnowledgeResult) -> KnowledgeResult:
    """KO на iteration 2+: merge графа за id/парами, не rebuild."""
    entities = {str(e.get("id")): e for e in base.entities if e.get("id")}
    for e in update.entities:
        if e.get("id"):
            entities[str(e["id"])] = e
    edge_key = lambda e: (str(e.get("from", "")), str(e.get("to", "")), str(e.get("type", "")))
    edges = {edge_key(e): e for e in base.edges}
    for e in update.edges:
        edges[edge_key(e)] = e
    suggestions = list(dict.fromkeys(base.research_suggestions + update.research_suggestions))
    return KnowledgeResult(
        entities=list(entities.values()),
        edges=list(edges.values()),
        research_suggestions=suggestions,
    )
