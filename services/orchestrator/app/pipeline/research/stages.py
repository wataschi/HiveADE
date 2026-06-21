"""Стадії research-pipeline: кожна — виклик run_agent_loop із JSON-контрактом.

Мапінг стадій на builtin-ролі (окремих 8 агентів немає — overhead):
  RESEARCHER → planning, information_retrieval, iterative_deepening
  ANALYST    → deep_analysis, hypothesis_testing, verification(evidence)
  REVIEWER   → synthesis, verification(claims), knowledge_organization, final_report

Кожна стадія вимагає від LLM строгий JSON; парсинг у коді з 1 retry.
Стадія читає лише дозволені ключі ResearchPipelineContext і пише лише
у свій namespace (див. context.py та configs/research-skills/*.md).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from app.agents.loop import AgentRunResult, run_agent_loop
from app.agents.router import AgentRole
from app.config import settings
from app.logging.structured import log_event
from app.pipeline.research.context import (
    AnalysisResult,
    DeepeningPlan,
    HypothesisResult,
    KnowledgeResult,
    ResearchPipelineContext,
    ResearchPlan,
    RetrievalResult,
    SynthesisResult,
    enforce_claim_evidence,
    merge_knowledge,
    normalize_items,
)

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)

# Ліміти на розмір контексту, який подається стадії (локальні LLM)
_DOC_CONTENT_CHARS = 1200
_MAX_DOCS_IN_PROMPT = 12
_MAX_ITEMS_IN_PROMPT = 25

_JSON_ONLY_RULE = (
    "Respond with a SINGLE valid JSON object and nothing else. "
    "No prose before or after. Use double quotes for all keys/strings."
)


@dataclass
class StageRun:
    """Результат виконання стадії: розпарсені дані + сирий результат агента."""

    data: dict[str, Any] | None
    result: AgentRunResult


def _extract_json(text: str) -> dict[str, Any] | None:
    m = _JSON_FENCE_RE.search(text)
    candidates = [m.group(1)] if m else []
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])
    for cand in candidates:
        try:
            data = json.loads(cand)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            continue
    return None


def _j(obj: Any, limit: int = 6000) -> str:
    text = json.dumps(obj, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + "…(truncated)"


def _docs_for_prompt(documents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # Останні N документів: нові ітерації додають у кінець, і саме їхні
    # документи мають потрапити в промпт (старі вже відпрацьовані в findings)
    out = []
    for d in documents[-_MAX_DOCS_IN_PROMPT:]:
        out.append(
            {
                "id": d.get("id"),
                "source": d.get("source", ""),
                "url": d.get("url", ""),
                "date": d.get("date", ""),
                "content": str(d.get("content", ""))[:_DOC_CONTENT_CHARS],
            }
        )
    return out


async def _run_json_stage(
    host,
    *,
    role: AgentRole,
    stage: str,
    message: str,
    session_id: str | None,
    client_id: str,
    hitl_action_id: str | None = None,
    use_tools: bool = True,
    terminal_id: str | None = None,
) -> StageRun:
    """Виконати стадію; при невалідному JSON — 1 retry із вказівкою на помилку.

    use_tools=False — для «розумових» стадій (verification, synthesis, KO,
    planning, deepening): усі дані вже в промпті, тож стадія коштує рівно
    1 LLM-генерацію замість повного tool-циклу (до max_agent_iterations).
    """
    result = await run_agent_loop(
        host=host,
        role=role,
        message=message,
        session_id=session_id,
        client_id=client_id,
        hitl_action_id=hitl_action_id,
        use_tools=use_tools,
        terminal_id=terminal_id,
        language_mode="intermediate",
        persist_messages=False,
    )
    if result.pending_hitl:
        return StageRun(data=None, result=result)
    data = _extract_json(result.reply)
    if data is None:
        # Retry — ізольований виклик: попередня відповідь у промпті (без історії сесії)
        prev = (result.reply or "")[:8000]
        retry = await run_agent_loop(
            host=host,
            role=role,
            message=(
                f"Your previous answer was not valid JSON for stage '{stage}'. "
                f"{_JSON_ONLY_RULE}\n\n"
                f"Previous answer to convert:\n{prev}\n\n"
                "Repeat the answer as JSON only."
            ),
            session_id=session_id,
            client_id=client_id,
            use_tools=False,
            terminal_id=terminal_id,
            language_mode="intermediate",
            persist_messages=False,
        )
        if retry.pending_hitl:
            return StageRun(data=None, result=retry)
        data = _extract_json(retry.reply)
        result = retry
    if data is None:
        log_event("research_stage_json_fail", stage=stage)
    return StageRun(data=data, result=result)


# ── RESEARCHER: Planning ─────────────────────────────────────────────


async def stage_planning(
    host, ctx: ResearchPipelineContext, *, session_id, client_id, hitl_action_id=None, terminal_id=None
) -> StageRun:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    message = (
        f"Research goal: {ctx.meta.goal}\n"
        f"Today's date: {today}.\n\n"
        "Stage: PLANNING. Decompose the goal into concrete research sub-queries "
        "and define stop criteria (what must be answered for the research to be complete). "
        "Phrase queries as effective WEB SEARCH queries (the next stage will run them "
        "online to get up-to-date facts); include the current year where recency matters. "
        "Do NOT research yet — only plan.\n\n"
        '{"queries": ["search query", ...], "subtopics": ["..."], "stop_criteria": ["..."]}\n'
        + _JSON_ONLY_RULE
    )
    run = await _run_json_stage(
        host, role=AgentRole.RESEARCHER, stage="planning", message=message,
        session_id=session_id, client_id=client_id, hitl_action_id=hitl_action_id,
        terminal_id=terminal_id, use_tools=False,
    )
    if run.data is not None:
        ctx.plan = ResearchPlan(
            queries=[str(q) for q in run.data.get("queries", [])][:10],
            subtopics=[str(s) for s in run.data.get("subtopics", [])],
            stop_criteria=[str(s) for s in run.data.get("stop_criteria", [])],
        )
        ctx.meta.stop_criteria = ctx.plan.stop_criteria
    return run


# ── RESEARCHER: Information Retrieval ────────────────────────────────


async def stage_information_retrieval(
    host, ctx: ResearchPipelineContext, *, session_id, client_id, hitl_action_id=None, terminal_id=None
) -> StageRun:
    if ctx.meta.iteration > 1 and (ctx.deepening.new_queries or ctx.deepening.prioritized_gaps):
        focus = (
            f"Iteration {ctx.meta.iteration}: focus ONLY on these prioritized gaps "
            f"and new queries from Iterative Deepening:\n"
            f"gaps: {_j(ctx.deepening.prioritized_gaps)}\n"
            f"queries: {_j(ctx.deepening.new_queries)}\n"
        )
    else:
        focus = f"Planned queries: {_j(ctx.plan.queries)}\nSubtopics: {_j(ctx.plan.subtopics)}\n"
    next_doc = len(ctx.retrieval.documents) + 1
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    message = (
        f"Research goal: {ctx.meta.goal}\n"
        f"Today's date: {today}.\n\n"
        f"Stage: INFORMATION RETRIEVAL.\n{focus}\n"
        "MANDATORY: use web_search (and fetch_url for the best hits) for every factual "
        "sub-question — your training data may be outdated, and the report must reflect "
        "the CURRENT state of things. Skip web search only for queries strictly about "
        "the local workspace/memory. Prefer primary and recent sources; record the "
        "source URL and publication/update date when available. Also check internal "
        "sources (memory notes, workspace files, terminal) when relevant. "
        "Budget: at most 8 tool calls — prioritize the most informative sources. "
        "Then output the collected documents.\n\n"
        '{"documents": [{"id": "doc-' + str(next_doc) + '", "source": "web|memory|workspace|terminal", '
        '"url": "", "date": "YYYY-MM-DD or empty", "content": "key extracted content"}], '
        '"gaps": ["what could not be found"]}\n'
        + _JSON_ONLY_RULE
    )
    run = await _run_json_stage(
        host, role=AgentRole.RESEARCHER, stage="information_retrieval", message=message,
        session_id=session_id, client_id=client_id, hitl_action_id=hitl_action_id,
        terminal_id=terminal_id,
    )
    if run.data is not None:
        new_docs = normalize_items(run.data.get("documents"), "doc")
        existing = {d["id"] for d in ctx.retrieval.documents}
        for i, d in enumerate(new_docs):
            if d["id"] in existing:
                d["id"] = f"doc-{len(existing) + i + 1}"
            d["iteration"] = ctx.meta.iteration
        ctx.retrieval = RetrievalResult(
            documents=ctx.retrieval.documents + new_docs,
            gaps=[str(g) for g in run.data.get("gaps", [])],
        )
    return run


# ── ANALYST: Deep Analysis ───────────────────────────────────────────


async def stage_deep_analysis(
    host, ctx: ResearchPipelineContext, *, session_id, client_id, hitl_action_id=None, terminal_id=None
) -> StageRun:
    next_f = len(ctx.analysis.findings) + 1
    message = (
        f"Research goal: {ctx.meta.goal}\n\n"
        "Stage: DEEP ANALYSIS. Analyze the documents below. Extract findings "
        "(each MUST reference document ids in evidence_ids), recurring patterns and anomalies. "
        "Use run_script ONLY if actual computation is needed (at most 3 tool calls); "
        "otherwise answer directly.\n\n"
        f"Documents:\n{_j(_docs_for_prompt(ctx.retrieval.documents), 12000)}\n\n"
        + (
            f"Findings from previous iterations (do not repeat, extend):\n"
            f"{_j(ctx.analysis.findings[:_MAX_ITEMS_IN_PROMPT])}\n\n"
            if ctx.meta.iteration > 1 and ctx.analysis.findings
            else ""
        )
        + '{"findings": [{"id": "f-' + str(next_f) + '", "text": "...", "evidence_ids": ["doc-1"]}], '
        '"patterns": [{"id": "p-1", "text": "...", "finding_ids": ["f-1"]}], '
        '"anomalies": ["..."], '
        '"graph_seed": {"entities": [{"id": "e-1", "label": "...", "type": "..."}], '
        '"edges": [{"from": "e-1", "to": "e-2", "type": "RELATES_TO"}]}}\n'
        + _JSON_ONLY_RULE
    )
    run = await _run_json_stage(
        host, role=AgentRole.ANALYST, stage="deep_analysis", message=message,
        session_id=session_id, client_id=client_id, hitl_action_id=hitl_action_id,
        terminal_id=terminal_id,
    )
    if run.data is not None:
        new_findings = normalize_items(run.data.get("findings"), "f")
        known = {f["id"] for f in ctx.analysis.findings}
        merged = ctx.analysis.findings + [f for f in new_findings if f["id"] not in known]
        ctx.analysis = AnalysisResult(
            findings=merged,
            patterns=normalize_items(run.data.get("patterns"), "p"),
            anomalies=[str(a) for a in run.data.get("anomalies", [])],
            graph_seed=run.data.get("graph_seed") or {},
        )
    return run


# ── ANALYST: Hypothesis Testing ──────────────────────────────────────


async def stage_hypothesis_testing(
    host, ctx: ResearchPipelineContext, *, session_id, client_id, hitl_action_id=None, terminal_id=None
) -> StageRun:
    message = (
        f"Research goal: {ctx.meta.goal}\n\n"
        "Stage: HYPOTHESIS TESTING. From the patterns and findings below, formulate "
        "testable hypotheses and test each against the evidence. Use run_script ONLY "
        "if actual computation is needed (at most 3 tool calls); otherwise reason "
        "directly. Every verdict MUST cite finding ids in evidence_ids.\n\n"
        f"Patterns:\n{_j(ctx.analysis.patterns[:_MAX_ITEMS_IN_PROMPT])}\n"
        f"Findings:\n{_j(ctx.analysis.findings[:_MAX_ITEMS_IN_PROMPT], 9000)}\n\n"
        '{"hypotheses": [{"id": "h-1", "text": "..."}], '
        '"verdicts": [{"id": "h-1", "verdict": "supported|refuted|inconclusive", '
        '"confidence": 0.0, "evidence_ids": ["f-1"]}]}\n'
        + _JSON_ONLY_RULE
    )
    run = await _run_json_stage(
        host, role=AgentRole.ANALYST, stage="hypothesis_testing", message=message,
        session_id=session_id, client_id=client_id, hitl_action_id=hitl_action_id,
        terminal_id=terminal_id,
    )
    if run.data is not None:
        ctx.hypotheses = HypothesisResult(
            hypotheses=normalize_items(run.data.get("hypotheses"), "h"),
            verdicts=normalize_items(run.data.get("verdicts"), "h"),
        )
    return run


# ── Verification: двофазна (evidence після HT, claims після Synthesis) ──


async def stage_verification(
    host,
    ctx: ResearchPipelineContext,
    *,
    mode: str,
    session_id,
    client_id,
    hitl_action_id=None,
    terminal_id=None,
) -> StageRun:
    if mode == "evidence":
        return await _verify_evidence(
            host,
            ctx,
            session_id=session_id,
            client_id=client_id,
            hitl_action_id=hitl_action_id,
            terminal_id=terminal_id,
        )
    return await _verify_claims(
        host,
        ctx,
        session_id=session_id,
        client_id=client_id,
        hitl_action_id=hitl_action_id,
        terminal_id=terminal_id,
    )


async def _verify_evidence(
    host, ctx: ResearchPipelineContext, *, session_id, client_id, hitl_action_id=None, terminal_id=None
) -> StageRun:
    """Фаза 1: перевірка сирих findings + hypothesis verdicts ПЕРЕД Synthesis."""
    # Оптимізація iteration 2+: перевіряємо лише ще не верифіковані items
    pending_findings = [
        f for f in ctx.analysis.findings if f["id"] not in ctx.verification.status_map
    ]
    pending_verdicts = [
        v for v in ctx.hypotheses.verdicts if v["id"] not in ctx.verification.status_map
    ]
    if not pending_findings and not pending_verdicts:
        return StageRun(data={}, result=AgentRunResult(reply="", session_id=session_id))

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    message = (
        f"Research goal: {ctx.meta.goal}\n"
        f"Today's date: {today}.\n\n"
        "Stage: VERIFICATION (mode=evidence). Cross-check each finding and hypothesis "
        "verdict against the source documents: flag contradictions, weak sources, "
        "outdated data (compare document dates with today's date — stale facts about "
        "fast-moving topics are 'unverified'). Do NOT verify synthesized claims here — "
        "only raw evidence.\n\n"
        f"Findings to verify:\n{_j(pending_findings[:_MAX_ITEMS_IN_PROMPT], 9000)}\n"
        f"Hypothesis verdicts to verify:\n{_j(pending_verdicts[:_MAX_ITEMS_IN_PROMPT])}\n"
        f"Source documents:\n{_j(_docs_for_prompt(ctx.retrieval.documents), 9000)}\n\n"
        '{"verified": [{"id": "f-1", "note": "why trustworthy"}], '
        '"unverified": [{"id": "f-2", "reason": "contradiction|weak source|no source"}]}\n'
        + _JSON_ONLY_RULE
    )
    run = await _run_json_stage(
        host, role=AgentRole.ANALYST, stage="verification_evidence", message=message,
        session_id=session_id, client_id=client_id, hitl_action_id=hitl_action_id,
        terminal_id=terminal_id, use_tools=False,
    )
    if run.data is not None:
        by_id = {f["id"]: f for f in ctx.analysis.findings}
        by_id.update({v["id"]: v for v in ctx.hypotheses.verdicts})
        for item in normalize_items(run.data.get("verified"), "v"):
            iid = item["id"]
            if iid in by_id and ctx.verification.status_map.get(iid) != "verified":
                ctx.verification.evidence_verified.append({**by_id[iid], **item})
                ctx.verification.status_map[iid] = "verified"
        for item in normalize_items(run.data.get("unverified"), "u"):
            iid = item["id"]
            if iid in by_id and iid not in ctx.verification.status_map:
                ctx.verification.evidence_unverified.append({**by_id[iid], **item})
                ctx.verification.status_map[iid] = "unverified"
        # Items, які LLM не згадала, лишаються unverified (консервативно)
        for iid, src in by_id.items():
            if iid not in ctx.verification.status_map:
                ctx.verification.evidence_unverified.append(
                    {**src, "reason": "not assessed by verifier"}
                )
                ctx.verification.status_map[iid] = "unverified"
    return run


async def _verify_claims(
    host, ctx: ResearchPipelineContext, *, session_id, client_id, hitl_action_id=None, terminal_id=None
) -> StageRun:
    """Фаза 2: перевірка синтезованих claims ПІСЛЯ Synthesis.

    Спершу механічний фільтр (код): claim без evidence_ids → rejected.
    Потім LLM перевіряє, чи claim справді випливає з зазначених фактів.
    """
    verified_ids = ctx.verified_evidence_ids()
    accepted, rejected = enforce_claim_evidence(ctx.synthesis.claims, verified_ids)
    ctx.verification.claims_rejected = rejected
    for c in rejected:
        ctx.verification.status_map[c["id"]] = "rejected"
    if not accepted:
        ctx.verification.claims_verified = []
        return StageRun(data={}, result=AgentRunResult(reply="", session_id=session_id))

    message = (
        f"Research goal: {ctx.meta.goal}\n\n"
        "Stage: VERIFICATION (mode=claims). For each synthesized claim below, check "
        "whether it actually FOLLOWS from its cited verified evidence. Reject claims "
        "that overreach beyond the evidence.\n\n"
        f"Claims:\n{_j(accepted[:_MAX_ITEMS_IN_PROMPT], 9000)}\n"
        f"Verified evidence:\n{_j(ctx.verification.evidence_verified[:_MAX_ITEMS_IN_PROMPT], 9000)}\n\n"
        '{"verified": [{"id": "c-1"}], "rejected": [{"id": "c-2", "reason": "overreach"}]}\n'
        + _JSON_ONLY_RULE
    )
    run = await _run_json_stage(
        host, role=AgentRole.REVIEWER, stage="verification_claims", message=message,
        session_id=session_id, client_id=client_id, hitl_action_id=hitl_action_id,
        terminal_id=terminal_id, use_tools=False,
    )
    if run.data is not None:
        by_id = {c["id"]: c for c in accepted}
        verified, llm_rejected = [], []
        rejected_ids = {
            str(item.get("id")): item for item in normalize_items(run.data.get("rejected"), "r")
        }
        for cid, claim in by_id.items():
            if cid in rejected_ids:
                llm_rejected.append({**claim, "reject_reason": rejected_ids[cid].get("reason", "")})
                ctx.verification.status_map[cid] = "rejected"
            else:
                verified.append(claim)
                ctx.verification.status_map[cid] = "verified"
        ctx.verification.claims_verified = verified
        ctx.verification.claims_rejected = ctx.verification.claims_rejected + llm_rejected
    else:
        # Парсинг не вдався — консервативно: механічно прийняті лишаються verified
        ctx.verification.claims_verified = accepted
        for c in accepted:
            ctx.verification.status_map[c["id"]] = "verified"
    return run


# ── REVIEWER: Synthesis ──────────────────────────────────────────────


async def stage_synthesis(
    host, ctx: ResearchPipelineContext, *, session_id, client_id, hitl_action_id=None, terminal_id=None
) -> StageRun:
    """Вхід — ЛИШЕ verified evidence + hypothesis results. Сирі findings не подаються."""
    message = (
        f"Research goal: {ctx.meta.goal}\n\n"
        "Stage: SYNTHESIS. Build a coherent narrative from the VERIFIED evidence below. "
        "Every claim MUST cite evidence ids in evidence_ids (claims without them are "
        "auto-rejected by the pipeline). List open questions that remain unanswered.\n\n"
        f"Verified evidence:\n{_j(ctx.verification.evidence_verified[:_MAX_ITEMS_IN_PROMPT], 10000)}\n"
        f"Hypothesis results:\n{_j(ctx.hypotheses.verdicts[:_MAX_ITEMS_IN_PROMPT])}\n"
        f"Unverified (mention as caveats only, do not build claims on them):\n"
        f"{_j(ctx.verification.evidence_unverified[:10])}\n\n"
        '{"narrative": "...", '
        '"claims": [{"id": "c-1", "text": "...", "evidence_ids": ["f-1", "h-1"]}], '
        '"open_questions": ["..."]}\n'
        + _JSON_ONLY_RULE
    )
    run = await _run_json_stage(
        host, role=AgentRole.REVIEWER, stage="synthesis", message=message,
        session_id=session_id, client_id=client_id, hitl_action_id=hitl_action_id,
        terminal_id=terminal_id, use_tools=False,
    )
    if run.data is not None:
        ctx.synthesis = SynthesisResult(
            narrative=str(run.data.get("narrative", "")),
            claims=normalize_items(run.data.get("claims"), "c"),
            open_questions=[str(q) for q in run.data.get("open_questions", [])],
        )
    return run


# ── REVIEWER: Knowledge Organization ─────────────────────────────────


async def stage_knowledge_organization(
    host, ctx: ResearchPipelineContext, *, session_id, client_id, hitl_action_id=None, terminal_id=None
) -> StageRun:
    """KO отримує повний bundle: findings, verdicts, обидві verification-фази, graph_seed."""
    bundle = {
        "findings": ctx.analysis.findings[:_MAX_ITEMS_IN_PROMPT],
        "patterns": ctx.analysis.patterns[:_MAX_ITEMS_IN_PROMPT],
        "hypothesis_verdicts": ctx.hypotheses.verdicts[:_MAX_ITEMS_IN_PROMPT],
        "claims_verified": ctx.verification.claims_verified[:_MAX_ITEMS_IN_PROMPT],
        "claims_rejected": [
            {"id": c.get("id"), "reject_reason": c.get("reject_reason", "")}
            for c in ctx.verification.claims_rejected[:10]
        ],
        "verification_status": ctx.verification.status_map,
        "graph_seed": ctx.analysis.graph_seed,
    }
    message = (
        f"Research goal: {ctx.meta.goal}\n\n"
        "Stage: KNOWLEDGE ORGANIZATION. Build/extend the knowledge graph from the bundle "
        "below. Add SUPPORTED_BY / REFUTED_BY edges from hypothesis verdicts. "
        "Suggest follow-up research directions based on graph connections.\n\n"
        f"Bundle:\n{_j(bundle, 14000)}\n\n"
        '{"entities": [{"id": "e-1", "label": "...", "type": "concept|fact|claim|hypothesis"}], '
        '"edges": [{"from": "e-1", "to": "e-2", "type": "RELATES_TO|SUPPORTED_BY|REFUTED_BY"}], '
        '"research_suggestions": ["..."]}\n'
        + _JSON_ONLY_RULE
    )
    run = await _run_json_stage(
        host, role=AgentRole.REVIEWER, stage="knowledge_organization", message=message,
        session_id=session_id, client_id=client_id, hitl_action_id=hitl_action_id,
        terminal_id=terminal_id, use_tools=False,
    )
    if run.data is not None:
        update = KnowledgeResult(
            entities=normalize_items(run.data.get("entities"), "e"),
            edges=[e for e in run.data.get("edges", []) if isinstance(e, dict)],
            research_suggestions=[str(s) for s in run.data.get("research_suggestions", [])],
        )
        # iteration 2+: merge, не rebuild
        ctx.knowledge = merge_knowledge(ctx.knowledge, update)
    return run


# ── RESEARCHER: Iterative Deepening ──────────────────────────────────


async def stage_iterative_deepening(
    host, ctx: ResearchPipelineContext, *, session_id, client_id, hitl_action_id=None, terminal_id=None
) -> StageRun:
    unverified = [
        {"id": i.get("id"), "reason": i.get("reason", "")}
        for i in ctx.verification.evidence_unverified[:10]
    ]
    message = (
        f"Research goal: {ctx.meta.goal}\n"
        f"Iteration {ctx.meta.iteration} of {ctx.meta.max_iterations} completed; "
        f"convergence score {ctx.convergence.score:.2f} — more research is needed.\n\n"
        "Stage: ITERATIVE DEEPENING. Prioritize what to research next from the inputs "
        "below, and produce concrete new queries for Information Retrieval — phrase them "
        "as effective web search queries (include the current year where recency matters).\n\n"
        f"Open questions (Synthesis):\n{_j(ctx.synthesis.open_questions)}\n"
        f"Unverified evidence:\n{_j(unverified)}\n"
        f"Retrieval gaps:\n{_j(ctx.retrieval.gaps)}\n"
        f"Knowledge graph suggestions:\n{_j(ctx.knowledge.research_suggestions)}\n\n"
        '{"prioritized_gaps": ["most important first"], "new_queries": ["search query"]}\n'
        + _JSON_ONLY_RULE
    )
    run = await _run_json_stage(
        host, role=AgentRole.RESEARCHER, stage="iterative_deepening", message=message,
        session_id=session_id, client_id=client_id, hitl_action_id=hitl_action_id,
        terminal_id=terminal_id, use_tools=False,
    )
    if run.data is not None:
        ctx.deepening = DeepeningPlan(
            prioritized_gaps=[str(g) for g in run.data.get("prioritized_gaps", [])][:10],
            new_queries=[str(q) for q in run.data.get("new_queries", [])][:10],
        )
    return run


# ── REVIEWER: Final Report (вільний текст, мова запиту) ──────────────


async def stage_final_report(
    host, ctx: ResearchPipelineContext, *, session_id, client_id, hitl_action_id=None, terminal_id=None
) -> AgentRunResult:
    rejected_note = (
        f"\nClaims rejected by verification (do NOT present as facts):\n"
        f"{_j([{'text': c.get('text'), 'reason': c.get('reject_reason')} for c in ctx.verification.claims_rejected[:10]])}\n"
        if ctx.verification.claims_rejected
        else ""
    )
    message = (
        f"Запит: {ctx.meta.goal}\n\n"
        "Stage: FINAL REPORT. Сформуй фінальну відповідь користувачу на основі "
        "верифікованих результатів дослідження нижче. Структура: TL;DR → основні "
        "висновки (кожен з посиланням на докази) → деталі → джерела → обмеження і "
        "відкриті питання. Якщо у запиті задано формат — дотримуйся його точно.\n\n"
        f"Narrative:\n{ctx.synthesis.narrative[:4000]}\n\n"
        f"Verified claims:\n{_j(ctx.verification.claims_verified, 9000)}\n"
        f"Verified evidence:\n{_j(ctx.verification.evidence_verified[:_MAX_ITEMS_IN_PROMPT], 9000)}\n"
        f"Open questions:\n{_j(ctx.synthesis.open_questions)}\n"
        f"{rejected_note}\n"
        f"Convergence: score={ctx.convergence.score:.2f} after {ctx.meta.iteration} iteration(s).\n"
        + (
            "УВАГА: поріг конвергенції НЕ досягнуто (дослідження зупинено лімітом "
            "ітерацій) — у розділі «Обмеження» явно вкажи, що повнота відповіді "
            "обмежена, і перелічи відкриті питання.\n"
            if ctx.convergence.score < settings.research_convergence_threshold
            else ""
        )
        + "Якщо є kanban-задача — update_task_status → done."
    )
    return await run_agent_loop(
        host=host,
        role=AgentRole.REVIEWER,
        message=message,
        session_id=session_id,
        client_id=client_id,
        hitl_action_id=hitl_action_id,
        terminal_id=terminal_id,
        language_mode="final",
        language_source=ctx.meta.goal,
        persist_messages=False,
    )
