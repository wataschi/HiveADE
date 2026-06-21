"""Entropy-based convergence for DAG deep research."""
from __future__ import annotations

import math
from typing import Any

from app.config import settings
from app.pipeline.research.context import VizData
from app.pipeline.research.dag.graph import ResearchDAG, ResearchFact

_MAX_VIZ_NODES = 30
_MERMAID_SAFE = str.maketrans({c: " " for c in '[]{}()"`|<>'})


def _safe_label(text: Any, limit: int = 40) -> str:
    return str(text).translate(_MERMAID_SAFE).strip()[:limit] or "node"


def _fact_weights(facts: list[ResearchFact]) -> list[float]:
    raw = [max(0.01, f.weight * (1.2 if f.unique else 0.8)) for f in facts]
    total = sum(raw)
    if total <= 0:
        return []
    return [w / total for w in raw]


def compute_entropy(facts: list[ResearchFact]) -> float:
    weights = _fact_weights(facts)
    if not weights:
        return 0.0
    return -sum(p * math.log2(p) for p in weights if p > 0)


def delta_information(history: list[dict[str, Any]], *, window: int | None = None) -> float:
    win = window if window is not None else settings.research_entropy_window
    if len(history) < 2:
        return 1.0
    recent = history[-win:] if len(history) >= win else history
    if len(recent) < 2:
        return abs(recent[-1].get("entropy", 0) - recent[0].get("entropy", 0))
    return abs(recent[-1].get("entropy", 0) - recent[0].get("entropy", 0))


def evaluate_dag_entropy(dag: ResearchDAG) -> dict[str, Any]:
    facts = dag.all_collected_facts()
    entropy = round(compute_entropy(facts), 4)
    entry = {
        "cycle": dag.cycle,
        "entropy": entropy,
        "facts": len(facts),
        "nodes": len(dag.nodes),
    }
    history = dag.entropy_history + [entry]
    delta_i = delta_information(history)
    epsilon = settings.research_entropy_epsilon
    saturated = delta_i < epsilon and len(history) >= settings.research_entropy_window
    safety = dag.cycle >= settings.research_safety_max_cycles
    converged = saturated or safety
    dag.entropy_history = history
    return {
        "entropy": entropy,
        "delta_I": round(delta_i, 4),
        "epsilon": epsilon,
        "converged": converged,
        "safety_stop": safety,
    }


def build_dag_viz(dag: ResearchDAG) -> VizData:
    lines = ["graph TD"]
    for nid, node in list(dag.nodes.items())[:_MAX_VIZ_NODES]:
        safe_id = nid.replace("-", "_").replace(" ", "_")
        label = _safe_label(f"{node.title} ({node.status.value})")
        lines.append(f'  {safe_id}["{label}"]')
    for src, dst in dag.edges:
        s = src.replace("-", "_").replace(" ", "_")
        d = dst.replace("-", "_").replace(" ", "_")
        lines.append(f"  {s} --> {d}")
    mermaid = "\n".join(lines) if len(lines) > 1 else ""
    trend = [
        {"cycle": h.get("cycle", i + 1), "entropy": h.get("entropy", 0), "facts": h.get("facts", 0)}
        for i, h in enumerate(dag.entropy_history)
    ]
    return VizData(knowledge_graph_mermaid=mermaid, convergence_trend=trend)
