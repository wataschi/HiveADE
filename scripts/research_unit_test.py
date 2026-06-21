"""Офлайн unit-тести research-pipeline (без LLM і сервера).

Запуск у контейнері:
    docker compose exec orchestrator python /app/scripts/research_unit_test.py

Перевіряє: серіалізацію ResearchPipelineContext, механічне відсікання
claims без evidence, merge графа знань, формулу скорингу конвергенції,
viz-генерацію та витяг JSON із відповіді LLM.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

# Тимчасові шляхи до імпорту app-модулів (singleton-сховища)
_tmp = Path(tempfile.mkdtemp(prefix="hiveade-research-test-"))
os.environ.setdefault("HIVEADE_DB", str(_tmp / "test.db"))
os.environ.setdefault("MEMORY_DIR", str(_tmp / "memory"))
os.environ.setdefault("KANBAN_DB", str(_tmp / "kanban.db"))

sys.path.insert(0, "/app")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "orchestrator"))

from app.pipeline.research.context import (  # noqa: E402
    AnalysisResult,
    HypothesisResult,
    KnowledgeResult,
    ResearchMeta,
    ResearchPipelineContext,
    RetrievalResult,
    SynthesisResult,
    enforce_claim_evidence,
    merge_knowledge,
    normalize_items,
)
from app.pipeline.research.convergence import build_viz, compute_convergence  # noqa: E402
from app.pipeline.research.dag.entropy import (  # noqa: E402
    build_dag_viz,
    compute_entropy,
    delta_information,
    evaluate_dag_entropy,
)
from app.pipeline.research.dag.agents import extract_json, guide_json_needs_facts_retry  # noqa: E402
from app.pipeline.research.dag.graph import NodeStatus, ResearchDAG, ResearchFact, ResearchNode
from app.pipeline.research.dag.verification import (  # noqa: E402
    enforce_auditor_verdict,
    pre_audit_gate,
    validate_facts,
)
from app.pipeline.research.middleware.tool_dedup import is_duplicate, tool_call_hash

PASSED = 0
FAILED = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"  OK  {name}")
    else:
        FAILED += 1
        print(f"FAIL  {name} {detail}")


def make_ctx() -> ResearchPipelineContext:
    ctx = ResearchPipelineContext(meta=ResearchMeta(goal="test goal", iteration=1, max_iterations=3))
    ctx.retrieval = RetrievalResult(
        documents=[
            {"id": "doc-1", "source": "web", "url": "https://x", "content": "A"},
            {"id": "doc-2", "source": "memory", "url": "", "content": "B"},
            {"id": "doc-3", "source": "workspace", "url": "", "content": "C"},
        ],
        gaps=["gap-1"],
    )
    ctx.analysis = AnalysisResult(
        findings=[
            {"id": "f-1", "text": "fact 1", "evidence_ids": ["doc-1"]},
            {"id": "f-2", "text": "fact 2", "evidence_ids": ["doc-2"]},
        ],
        patterns=[{"id": "p-1", "text": "pattern", "finding_ids": ["f-1"]}],
    )
    ctx.hypotheses = HypothesisResult(
        hypotheses=[{"id": "h-1", "text": "hypo"}],
        verdicts=[{"id": "h-1", "verdict": "supported", "confidence": 0.9, "evidence_ids": ["f-1"]}],
    )
    return ctx


def main() -> int:
    print(f"HiveSpan research-pipeline unit test @ {_tmp}")

    # 1. Серіалізація context: roundtrip без втрат
    ctx = make_ctx()
    ctx.synthesis = SynthesisResult(narrative="n", claims=[{"id": "c-1", "text": "t", "evidence_ids": ["f-1"]}])
    restored = ResearchPipelineContext.from_dict(ctx.to_dict())
    check("context: roundtrip meta", restored.meta.goal == "test goal")
    check("context: roundtrip documents", len(restored.retrieval.documents) == 3)
    check("context: roundtrip claims", restored.synthesis.claims[0]["id"] == "c-1")
    check(
        "context: from_dict ignores unknown keys",
        ResearchPipelineContext.from_dict({"meta": {"goal": "g", "bogus": 1}}).meta.goal == "g",
    )
    check("context: evidence_ids union", restored.evidence_ids() == {"f-1", "f-2", "h-1"})

    # 2. Механічне відсікання claims без evidence
    claims = [
        {"id": "c-1", "text": "ok", "evidence_ids": ["f-1"]},
        {"id": "c-2", "text": "no evidence", "evidence_ids": []},
        {"id": "c-3", "text": "unknown ref", "evidence_ids": ["f-999"]},
        {"id": "c-4", "text": "mixed", "evidence_ids": ["f-1", "f-999"]},
    ]
    accepted, rejected = enforce_claim_evidence(claims, {"f-1", "f-2", "h-1"})
    check("claims: valid accepted", [c["id"] for c in accepted] == ["c-1", "c-4"])
    check("claims: empty evidence rejected", any(c["id"] == "c-2" for c in rejected))
    check("claims: unknown-only rejected", any(c["id"] == "c-3" for c in rejected))
    check("claims: reject_reason set", all(c.get("reject_reason") for c in rejected))
    mixed = next(c for c in accepted if c["id"] == "c-4")
    check("claims: unknown ids filtered from mixed", mixed["evidence_ids"] == ["f-1"])

    # 3. normalize_items: id гарантується
    items = normalize_items([{"text": "no id"}, {"id": "x-1", "text": "has id"}], "f")
    check("normalize: missing id generated", items[0]["id"] == "f-1")
    check("normalize: existing id kept", items[1]["id"] == "x-1")

    # 4. merge_knowledge: merge, не rebuild
    base = KnowledgeResult(
        entities=[{"id": "e-1", "label": "old"}],
        edges=[{"from": "e-1", "to": "e-2", "type": "RELATES_TO"}],
        research_suggestions=["s1"],
    )
    update = KnowledgeResult(
        entities=[{"id": "e-1", "label": "new"}, {"id": "e-3", "label": "added"}],
        edges=[{"from": "e-1", "to": "e-2", "type": "RELATES_TO"}, {"from": "e-1", "to": "e-3", "type": "SUPPORTED_BY"}],
        research_suggestions=["s1", "s2"],
    )
    merged = merge_knowledge(base, update)
    check("merge: entity updated by id", any(e["label"] == "new" for e in merged.entities))
    check("merge: entity count", len(merged.entities) == 2)
    check("merge: edges deduped", len(merged.edges) == 2)
    check("merge: suggestions deduped", merged.research_suggestions == ["s1", "s2"])

    # 5. Скоринг конвергенції
    ctx2 = make_ctx()
    ctx2.synthesis = SynthesisResult(
        claims=[{"id": "c-1", "evidence_ids": ["f-1"]}, {"id": "c-2", "evidence_ids": ["f-2"]}],
        open_questions=[],
    )
    ctx2.verification.claims_verified = [{"id": "c-1"}, {"id": "c-2"}]
    ctx2.retrieval.gaps = []
    state = compute_convergence(ctx2, threshold=0.75)
    comp = state.components
    check("convergence: verified_claims_ratio=1", comp["verified_claims_ratio"] == 1.0)
    check("convergence: hypothesis resolution=1", comp["hypothesis_resolution_rate"] == 1.0)
    check("convergence: source diversity=1 (3 sources)", comp["source_diversity"] == 1.0)
    check("convergence: gap_reduction=1 (no gaps, iter 1)", comp["gap_reduction"] == 1.0)
    expected = round(0.35 * 1 + 0.25 * 1 + 0.20 * 1 + 0.10 * 1 + 0.10 * (1 / 3), 3)
    check("convergence: weighted score formula", state.score == expected, f"score={state.score}")
    check("convergence: converged above threshold", state.converged)
    check("convergence: history appended", len(state.history) == 1)

    # Низький score → не зійшлось; max_iterations форсує зупинку
    ctx3 = make_ctx()
    ctx3.synthesis = SynthesisResult(claims=[{"id": "c-1"}], open_questions=["q1", "q2"])
    ctx3.verification.claims_verified = []
    low = compute_convergence(ctx3, threshold=0.75)
    check("convergence: low score not converged", not low.converged, f"score={low.score}")
    ctx3.meta.iteration = ctx3.meta.max_iterations
    forced = compute_convergence(ctx3, threshold=0.75)
    check("convergence: max_iterations forces stop", forced.converged)

    # gap_reduction відносно попередньої ітерації
    ctx4 = make_ctx()
    ctx4.convergence.history = [{"iteration": 1, "score": 0.3, "open_gaps": 10}]
    ctx4.retrieval.gaps = ["g1"]
    ctx4.synthesis = SynthesisResult(claims=[], open_questions=["q1"])
    ctx4.meta.iteration = 2
    s4 = compute_convergence(ctx4, threshold=0.75)
    check(
        "convergence: gap_reduction vs prev iteration",
        s4.components["gap_reduction"] == 0.8,
        f"got {s4.components['gap_reduction']}",
    )

    # 6. Viz: mermaid-граф + trend
    ctx5 = make_ctx()
    ctx5.knowledge = KnowledgeResult(
        entities=[{"id": "e-1", "label": "Alpha [x]"}, {"id": "e-2", "label": "Beta"}],
        edges=[{"from": "e-1", "to": "e-2", "type": "SUPPORTED_BY"}, {"from": "e-1", "to": "missing", "type": "X"}],
    )
    ctx5.convergence.history = [{"iteration": 1, "score": 0.5, "open_gaps": 4}]
    viz = build_viz(ctx5)
    check("viz: mermaid header", viz.knowledge_graph_mermaid.startswith("graph TD"))
    check("viz: edge rendered", "e-1 -->|SUPPORTED_BY| e-2" in viz.knowledge_graph_mermaid)
    check("viz: dangling edge skipped", "missing" not in viz.knowledge_graph_mermaid)
    check("viz: unsafe chars stripped", "[x]" not in viz.knowledge_graph_mermaid.split("\n")[1])
    check("viz: trend built", viz.convergence_trend == [{"iteration": 1, "score": 0.5, "open_gaps": 4}])

    # 7. DAG graph
    dag = ResearchDAG()
    dag.merge_plan(
        [{"id": "T1", "title": "Topic", "parent_ids": [], "search_queries": ["q1"]}],
        [],
    )
    dag.merge_plan([{"id": "T2", "title": "Sub", "parent_ids": ["T1"]}], [["T1", "T2"]])
    check("dag: nodes merged", len(dag.nodes) == 2)
    check("dag: ready only T1", [n.id for n in dag.ready_nodes()] == ["T1"])
    dag.nodes["T1"].status = NodeStatus.WRITTEN
    check("dag: T2 ready after T1 written", [n.id for n in dag.ready_nodes()] == ["T2"])
    dag.reset_rejected()
    dag.nodes["T2"].status = NodeStatus.REJECTED
    reset = dag.reset_rejected()
    check("dag: backtrack reset", reset == ["T2"] and dag.nodes["T2"].status == NodeStatus.PLANNED)
    restored = ResearchDAG.from_dict(dag.to_dict())
    check("dag: roundtrip", len(restored.nodes) == 2)

    # 7b. Механічна верифікація DAG-вузлів (fail-closed)
    empty_node = ResearchNode(id="E1", title="empty")
    proceed, reason = pre_audit_gate(empty_node)
    check("verify: empty node blocked", not proceed and "no facts" in reason)
    no_src = ResearchNode(
        id="E2",
        title="no source",
        facts=[ResearchFact(id="f1", text="orphan fact", source="", url="")],
    )
    proceed2, reason2 = pre_audit_gate(no_src)
    check("verify: no provenance blocked", not proceed2 and "no source" in reason2)
    good = ResearchNode(
        id="G1",
        title="ok",
        facts=[ResearchFact(id="f1", text="fact", source="web", url="https://x", weight=0.8)],
    )
    proceed3, _ = pre_audit_gate(good)
    check("verify: valid facts proceed", proceed3)
    verdict, facts, note = enforce_auditor_verdict(
        good,
        verdict="approved",
        score=0.9,
        audited_facts=good.facts,
    )
    check("verify: approved with valid facts", verdict == "approved" and len(facts) == 1)
    low_score = enforce_auditor_verdict(good, verdict="approved", score=0.4, audited_facts=good.facts)
    check("verify: low score rejected", low_score[0] == "rejected")
    injection = ResearchNode(
        id="I1",
        title="inj",
        facts=[ResearchFact(id="f1", text="[SUSPECTED_INJECTION] bad", source="web", url="https://x")],
    )
    valid_inj, issues_inj = validate_facts(injection.facts)
    check("verify: injection flagged", not valid_inj and issues_inj[0].reason == "suspected injection")

    # 8. Entropy convergence
    facts = [
        ResearchFact(id="f1", text="a", weight=0.6, unique=True),
        ResearchFact(id="f2", text="b", weight=0.4, unique=True),
    ]
    h = compute_entropy(facts)
    check("entropy: positive", h > 0)
    dag2 = ResearchDAG()
    dag2.nodes["T1"] = ResearchNode(id="T1", title="t", facts=facts, status=NodeStatus.APPROVED)
    ent1 = evaluate_dag_entropy(dag2)
    ent2 = evaluate_dag_entropy(dag2)
    check("entropy: history grows", len(dag2.entropy_history) == 2)
    check("entropy: delta_I computed", "delta_I" in ent2)
    hist = [{"entropy": 1.0}, {"entropy": 0.99}, {"entropy": 0.985}]
    check("entropy: delta small", delta_information(hist, window=2) < 0.02)

    # 9. Tool dedup hash
    h1 = tool_call_hash("web_search", {"query": "a"})
    h2 = tool_call_hash("web_search", {"query": "a"})
    h3 = tool_call_hash("web_search", {"query": "b"})
    check("dedup: same hash", h1 == h2)
    check("dedup: different args", h1 != h3)
    seen: set[str] = set()
    check("dedup: first call ok", not is_duplicate(seen, "web_search", {"q": 1})[0])
    check("dedup: second blocked", is_duplicate(seen, "web_search", {"q": 1})[0])

    # 10. Витяг JSON із відповіді LLM
    check("json: fenced block", extract_json('text ```json\n{"a": 1}\n``` more') == {"a": 1})
    check("json: bare object", extract_json('Sure! {"a": {"b": 2}} done') == {"a": {"b": 2}})
    check("json: invalid returns None", extract_json("no json here") is None)
    check("json: array not accepted", extract_json("[1, 2]") is None)

    check("guide retry: None", not guide_json_needs_facts_retry(None))
    check("guide retry: empty facts", guide_json_needs_facts_retry({"summary": "x", "facts": []}))
    check("guide retry: missing facts", guide_json_needs_facts_retry({"summary": "x"}))
    check(
        "guide retry: has text",
        not guide_json_needs_facts_retry(
            {"facts": [{"id": "f1", "text": "fact", "source": "web", "url": "https://x"}]}
        ),
    )

    from app.pipeline.research.dag.tool_digest import guide_payload_from_tools

    sample_search = (
        "1. Syvi Project\n   URL: https://www.syvi.com.ua/\n   Ukrainian knitwear brand.\n"
        "2. Competitor X\n   URL: https://example.com/\n   Home wear gifts."
    )
    messages = [
        {"role": "system", "content": "guide"},
        {"role": "user", "content": "collect"},
        {"role": "tool", "tool": "web_search", "content": sample_search},
        {"role": "tool", "tool": "web_search", "content": "ERROR: duplicate tool call blocked"},
    ]
    mech = guide_payload_from_tools(messages)
    check("tool digest: builds payload", mech is not None)
    check("tool digest: has facts", len(mech.get("facts") or []) >= 2)
    check("tool digest: has url", any(f.get("url") for f in mech["facts"]))

    from app.pipeline.research.dag.agents import chief_editor_json_needs_nodes_retry
    from app.agents.router import CHIEF_EDITOR_PLANNING_TOOLS

    check("chief editor retry: None", chief_editor_json_needs_nodes_retry(None))
    check("chief editor retry: empty nodes", chief_editor_json_needs_nodes_retry({"nodes": []}))
    check("chief editor retry: missing id", chief_editor_json_needs_nodes_retry({"nodes": [{"title": "x"}]}))
    check(
        "chief editor retry: has id",
        not chief_editor_json_needs_nodes_retry(
            {"nodes": [{"id": "T1", "title": "t", "search_queries": ["q"]}]}
        ),
    )
    check("planning tools: no web_search", "web_search" not in CHIEF_EDITOR_PLANNING_TOOLS)
    check("planning tools: no fetch_url", "fetch_url" not in CHIEF_EDITOR_PLANNING_TOOLS)
    check("planning tools: has read_file", "read_file" in CHIEF_EDITOR_PLANNING_TOOLS)

    viz_dag = build_dag_viz(dag)
    check("dag viz: mermaid", viz_dag.knowledge_graph_mermaid.startswith("graph TD"))

    # 11. Архів не показує проміжні стадії research-pipeline
    test_llm_message_preparation()
    test_llm_transient_error_detection()
    test_archive_hides_research_stages()

    # 12. Повний офлайн-прогін DAG state machine з мокнутим LLM
    import asyncio

    asyncio.run(run_state_machine_offline())

    print(f"\n{PASSED} passed, {FAILED} failed")
    return 1 if FAILED else 0


# ── Офлайн-симуляція DAG pipeline (мокнутий run_dag_agent) ───────────


async def run_state_machine_offline() -> None:
    from app.agents.loop import AgentRunResult
    from app.agents.router import AgentRole
    from app.config import settings
    from app.pipeline.research.dag import agents as agents_mod
    from app.pipeline.research.dag.agents import DagAgentResult
    from app.pipeline.research.state_machine import ResearchPhase, research_sm

    calls: list[str] = []

    async def fake_run_dag_agent(host, *, role, message, **kwargs):
        calls.append(role.value if hasattr(role, "value") else str(role))
        sid = kwargs.get("session_id") or "sess-test"
        if role == AgentRole.CHIEF_EDITOR:
            data = {
                "nodes": [{"id": "T1", "title": "Topic", "parent_ids": [], "search_queries": ["q1"]}],
                "edges": [],
            }
            return DagAgentResult(data=data, result=AgentRunResult(reply=json.dumps(data), session_id=sid))
        if role == AgentRole.GUIDE:
            data = {
                "summary": "found",
                "facts": [{"id": "f1", "text": "fact", "source": "web", "url": "https://x"}],
                "gaps": [],
            }
            return DagAgentResult(data=data, result=AgentRunResult(reply=json.dumps(data), session_id=sid))
        if role == AgentRole.AUDITOR:
            data = {
                "verdict": "approved",
                "score": 0.9,
                "feedback": "ok",
                "facts": [{"id": "f1", "text": "fact", "source": "web", "url": "https://x", "weight": 0.9, "unique": True}],
            }
            return DagAgentResult(data=data, result=AgentRunResult(reply=json.dumps(data), session_id=sid))
        if role == AgentRole.WRITER:
            if "FINAL REPORT" in message:
                body = "# Final report\n\n" + ("Detailed finding paragraph.\n" * 400)
                return DagAgentResult(data=None, result=AgentRunResult(reply=body, session_id=sid))
            data = {"report_markdown": "# Node\n", "master_note_id": "research-T1.md"}
            return DagAgentResult(data=data, result=AgentRunResult(reply=json.dumps(data), session_id=sid))
        return DagAgentResult(data=None, result=AgentRunResult(reply="{}", session_id=sid))

    original = agents_mod.run_dag_agent
    agents_mod.run_dag_agent = fake_run_dag_agent  # type: ignore[assignment]
    try:
        settings.research_safety_max_cycles = 5
        settings.research_entropy_epsilon = 0.001
        settings.research_entropy_window = 2
        settings.research_final_report_min_chars = 100
        run = research_sm.create(task_id=None, goal="offline dag goal")
        expected_internal = run.internal_session_id
        run = await research_sm.advance(None, run)
        check("sm: done state", run.state == "done", f"state={run.state} phase={run.phase}")
        check("sm: dag nodes created", "T1" in run.dag.nodes, str(run.dag.nodes.keys()))
        check("sm: node written", run.dag.nodes["T1"].status == NodeStatus.WRITTEN)
        check("sm: final report set", "Final report" in run.final_report)
        check("sm: chief_editor called", AgentRole.CHIEF_EDITOR.value in calls)
        check("sm: guide called", AgentRole.GUIDE.value in calls)
        check("sm: persisted and reloadable", research_sm.get(run.pipeline_id) is not None)
        status = run.status_dict()
        check("sm: status_dict mode", status["mode"] == "research")
        check("sm: dag_nodes in status", isinstance(status.get("dag_nodes"), list))
        check("sm: nodes_verified in status", status.get("nodes_verified", 0) >= 1)
        check("sm: entropy in status", "entropy" in status)
        check(
            "sm: progress_log has convergence",
            any("Конвергенція" in line for line in run.progress_log),
        )
        check(
            "sm: internal session cleaned up after completion",
            run.internal_session_id is None,
        )
    finally:
        agents_mod.run_dag_agent = original  # type: ignore[assignment]


def test_llm_message_preparation() -> None:
    from app.agents.loop import (
        _anchored_session_history,
        _has_plain_user_message,
        _prepare_messages_for_llm,
    )
    from app.sessions.store import session_store

    tool_chain = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "task"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "1"}]},
        {"role": "tool", "tool_call_id": "1", "content": "ok"},
    ]
    prepared = _prepare_messages_for_llm(tool_chain)
    check(
        "llm prep: user nudge after tool",
        prepared[-1]["role"] == "user" and _has_plain_user_message(prepared),
    )

    sid = session_store.create_session(client_id="default", role="operator")
    session_store.append_message(sid, "user", "anchor task")
    for i in range(45):
        session_store.append_message(sid, "tool", f'{{"tool":"t{i}"}}')
    session_store.append_message(sid, "assistant", "Max agent iterations reached.")
    session_store.append_message(sid, "user", "Продовжуй")
    anchored = _anchored_session_history(sid, limit=40)
    check(
        "llm prep: anchor first user in truncated history",
        anchored[0]["role"] == "user" and anchored[0]["content"] == "anchor task",
    )
    session_store.delete_session(sid)


def test_llm_transient_error_detection() -> None:
    import httpx

    from app.agents.loop import _format_llm_error, _is_transient_llm_error

    class FakeAPIConnectionError(Exception):
        pass

    check("llm retry: httpx ConnectError transient", _is_transient_llm_error(httpx.ConnectError("refused")))
    check(
        "llm retry: message Connection error transient",
        _is_transient_llm_error(Exception("Connection error.")),
    )
    check(
        "llm retry: auth error not transient",
        not _is_transient_llm_error(Exception("401 Unauthorized")),
    )
    msg = _format_llm_error(Exception("Connection error."))
    check("llm retry: transient message mentions retries", "після" in msg and "спроб" in msg)
    msg2 = _format_llm_error(Exception("401 Unauthorized"))
    check("llm retry: config hint for non-transient", "LLM_BASE_URL" in msg2)


def test_archive_hides_research_stages() -> None:
    from app.sessions.store import session_store

    junk = session_store.create_session(client_id="default", role="researcher")
    session_store.append_message(junk, "user", "Research goal: test cybersecurity audit")
    session_store.append_message(junk, "assistant", '{"queries": []}')
    user = session_store.create_session(client_id="default", role="operator")
    session_store.append_message(user, "user", "Привіт, як справи?")
    before = session_store.purge_research_internal_sessions()
    check("archive: purge removes research stage sessions", before >= 1)
    listed = session_store.list_sessions()
    ids = {s["session_id"] for s in listed}
    check("archive: junk session hidden", junk not in ids, str(ids))
    check("archive: user session kept", user in ids, str(ids))
    session_store.delete_session(user)


if __name__ == "__main__":
    raise SystemExit(main())
