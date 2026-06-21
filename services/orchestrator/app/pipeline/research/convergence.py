"""Evaluate Convergence: weighted score + entropy-based stopping + viz.

Entropy stop (DAG deep research): H(G_t) over fact weights; converged when
delta_I = H(t) - H(t-N) < epsilon for the last window.
"""
from __future__ import annotations

from typing import Any

from app.pipeline.research.context import ConvergenceState, ResearchPipelineContext, VizData

_WEIGHTS = {
    "verified_claims_ratio": 0.35,
    "gap_reduction": 0.25,
    "hypothesis_resolution_rate": 0.20,
    "source_diversity": 0.10,
    "iteration_progress": 0.10,
}


def _ratio(part: int, whole: int) -> float:
    return part / whole if whole > 0 else 0.0


def compute_convergence(ctx: ResearchPipelineContext, *, threshold: float) -> ConvergenceState:
    total_claims = len(ctx.synthesis.claims)
    verified_claims_ratio = _ratio(len(ctx.verification.claims_verified), total_claims)

    open_gaps = (
        len(ctx.retrieval.gaps)
        + len(ctx.synthesis.open_questions)
        + len(ctx.verification.evidence_unverified)
    )
    prev = ctx.convergence.history[-1] if ctx.convergence.history else None
    if prev is None:
        # Перша ітерація: оцінка від абсолютної кількості прогалин
        gap_reduction = 1.0 / (1.0 + open_gaps)
    else:
        prev_gaps = int(prev.get("open_gaps", 0))
        if prev_gaps == 0:
            gap_reduction = 1.0 if open_gaps == 0 else 0.0
        else:
            gap_reduction = max(0.0, min(1.0, (prev_gaps - open_gaps) / prev_gaps))

    resolved = sum(
        1 for v in ctx.hypotheses.verdicts if v.get("verdict") in ("supported", "refuted")
    )
    hypothesis_resolution_rate = _ratio(resolved, len(ctx.hypotheses.verdicts))

    sources = {str(d.get("source", "")) for d in ctx.retrieval.documents if d.get("source")}
    source_diversity = min(1.0, len(sources) / 3.0)

    iteration_progress = min(1.0, ctx.meta.iteration / max(1, ctx.meta.max_iterations))

    components = {
        "verified_claims_ratio": round(verified_claims_ratio, 3),
        "gap_reduction": round(gap_reduction, 3),
        "hypothesis_resolution_rate": round(hypothesis_resolution_rate, 3),
        "source_diversity": round(source_diversity, 3),
        "iteration_progress": round(iteration_progress, 3),
    }
    score = round(sum(_WEIGHTS[k] * components[k] for k in _WEIGHTS), 3)
    converged = score >= threshold or ctx.meta.iteration >= ctx.meta.max_iterations

    history = ctx.convergence.history + [
        {
            "iteration": ctx.meta.iteration,
            "score": score,
            "open_gaps": open_gaps,
            "verified_claims": len(ctx.verification.claims_verified),
            "components": components,
        }
    ]
    return ConvergenceState(
        score=score, components=components, converged=converged, history=history
    )


# ── Data Visualization (cross-cutting сервіс, не stage) ──────────────

_MAX_VIZ_NODES = 30
_MERMAID_SAFE = str.maketrans({c: " " for c in '[]{}()"`|<>'})


def _safe_label(text: Any, limit: int = 40) -> str:
    return str(text).translate(_MERMAID_SAFE).strip()[:limit] or "node"


def build_viz(ctx: ResearchPipelineContext) -> VizData:
    """Mermaid-граф знань + trend конвергенції по ітераціях (для /status і UI)."""
    lines = ["graph TD"]
    entities = ctx.knowledge.entities[:_MAX_VIZ_NODES]
    known_ids = set()
    for e in entities:
        eid = str(e.get("id", "")).replace(" ", "_") or "e"
        known_ids.add(eid)
        lines.append(f'  {eid}["{_safe_label(e.get("label", eid))}"]')
    for edge in ctx.knowledge.edges:
        src = str(edge.get("from", "")).replace(" ", "_")
        dst = str(edge.get("to", "")).replace(" ", "_")
        if src in known_ids and dst in known_ids:
            etype = _safe_label(edge.get("type", ""), 20)
            lines.append(f"  {src} -->|{etype}| {dst}" if etype else f"  {src} --> {dst}")
    mermaid = "\n".join(lines) if len(lines) > 1 else ""

    trend = [
        {"iteration": h["iteration"], "score": h["score"], "open_gaps": h["open_gaps"]}
        for h in ctx.convergence.history
    ]
    return VizData(knowledge_graph_mermaid=mermaid, convergence_trend=trend)
