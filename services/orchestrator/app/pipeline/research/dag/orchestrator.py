"""DAG deep research orchestrator: ChiefEditor → Guide → Auditor → Writer loop."""
from __future__ import annotations

import asyncio
import json
from typing import Any, Awaitable, Callable, TYPE_CHECKING

from app.agents.router import AgentRole
from app.config import settings
from app.logging.structured import log_event
from app.pipeline.research.dag.entropy import build_dag_viz, evaluate_dag_entropy
from app.pipeline.research.dag import agents as dag_agents
from app.pipeline.research.dag.agents import extract_json
from app.pipeline.research.dag.graph import NodeStatus, ResearchDAG, ResearchFact, ResearchNode
from app.pipeline.research.dag.kanban_sync import ensure_node_task, update_node_task
from app.pipeline.research.dag.verification import enforce_auditor_verdict, pre_audit_gate
from app.sessions.store import PIPELINE_CLIENT_ID

if TYPE_CHECKING:
    from app.pipeline.research.state_machine import ResearchRun


def _is_llm_failure(reply: str) -> bool:
    return reply.startswith("[blocked:") or reply.startswith("LLM unavailable:")


def _user_stop_requested(pipeline_id: str) -> bool:
    from app.pipeline.research.state_machine import research_sm, research_store

    cached = research_sm.get(pipeline_id)
    if cached and (cached.cancel_requested or cached.state == "cancelling"):
        return True
    stored = research_store.load(pipeline_id)
    return bool(stored and (stored.cancel_requested or stored.state == "cancelling"))


def _sync_cancel_into_run(run: "ResearchRun") -> bool:
    """Синхронізувати локальний run із запитом на зупинку (кеш + БД)."""
    if not _user_stop_requested(run.pipeline_id):
        return False
    run.cancel_requested = True
    run.state = "cancelling"
    return True


async def _apply_user_stop(run: "ResearchRun", log_fn: Callable[[str], Awaitable[None]]) -> bool:
    """Позначити дострокову зупинку; True якщо користувач натиснув верхній «стоп»."""
    if not _sync_cancel_into_run(run):
        return False
    await log_fn("Зупинено користувачем — завершую цикл і формую звіт…")
    return True


def _markdown_from_reply(reply: str) -> str:
    """Витягнути Markdown звіт з відповіді Writer (plain або JSON)."""
    text = (reply or "").strip()
    if not text:
        return ""
    data = extract_json(text)
    if data:
        md = str(data.get("report_markdown", "")).strip()
        if md:
            return md
    if text.startswith("{") or text.startswith("```"):
        heading = text.find("\n# ")
        if heading == -1:
            heading = text.find("# ")
        if heading != -1:
            return text[heading:].lstrip()
    return text


def _reset_planning_session(run: "ResearchRun") -> None:
    """Скинути службову сесію ChiefEditor перед повтором planning (без накопичення tool-помилок)."""
    from app.sessions.store import session_store

    sid = run.internal_session_id
    if sid:
        session_store.delete_session(sid)
    run.internal_session_id = None


class DagOrchestrator:
    """Multi-agent DAG research loop."""

    async def run(
        self,
        host,
        run: "ResearchRun",
        *,
        on_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> "ResearchRun":
        from app.pipeline.research.state_machine import ResearchPhase, research_store

        async def _log(line: str) -> None:
            run.progress_log.append(line)
            research_store.save(run)

        dag: ResearchDAG = getattr(run, "dag", None) or ResearchDAG.from_dict(
            (run.to_dict().get("dag") if hasattr(run, "to_dict") else None)
        )
        if not hasattr(run, "dag"):
            run.dag = dag  # type: ignore[attr-defined]

        kwargs = dict(
            session_id=run.internal_session_id,
            client_id=PIPELINE_CLIENT_ID,
            pipeline_id=run.pipeline_id,
            terminal_id=run.terminal_id,
            compressed_context=run.progress_log[-6:],
            on_event=on_event,
        )

        cycles = 0
        empty_plan_attempts = 0
        partial_stop = False
        max_cycles = (
            settings.research_safety_max_cycles
            if settings.research_max_cycles <= 0
            else settings.research_max_cycles
        )

        while run.state == "running" and cycles < max_cycles:
            if _sync_cancel_into_run(run):
                partial_stop = True
                await _log("Зупинено користувачем — завершую цикл і формую звіт…")
                break

            cycles += 1
            dag.cycle = cycles

            # ── 1. Chief Editor: plan / replan ───────────────────────
            run.phase = ResearchPhase.PLANNING
            rejected = dag.reset_rejected()
            plan_msg = self._chief_editor_prompt(run, dag, rejected)
            if empty_plan_attempts > 0:
                plan_msg += (
                    f"\n\n[system: попередня спроба планування повернула 0 nodes "
                    f"({empty_plan_attempts}/{settings.research_empty_plan_max_retries}). "
                    "Поверни JSON з ≥3 вузлами; кожен вузол — search_queries для SearXNG. "
                    "Якщо memory-інструменти вже давали контекст — декомпозуй мету на його основі.]"
                )
            await _log(f"[{cycles}] ChiefEditor: планування DAG…")
            ce = await dag_agents.run_dag_agent(
                host, role=AgentRole.CHIEF_EDITOR, message=plan_msg, **kwargs
            )
            run.internal_session_id = ce.result.session_id or run.internal_session_id
            if ce.result.pending_hitl:
                return self._hitl(run, ce.result.pending_hitl, ResearchPhase.PLANNING)
            if _is_llm_failure(ce.result.reply or ""):
                return self._fail(run, "ChiefEditor", ce.result.reply)
            if await _apply_user_stop(run, _log):
                partial_stop = True
                break
            if str(ce.result.reply or "").startswith("[зупинено"):
                partial_stop = True
                await _log("Зупинено користувачем — завершую цикл і формую звіт…")
                break

            if ce.data:
                dag.merge_plan(ce.data.get("nodes") or [], ce.data.get("edges") or [])
                for node in dag.nodes.values():
                    ensure_node_task(run.pipeline_id, node)

            await _log(f"[{cycles}] ChiefEditor: {len(dag.nodes)} вузлів DAG")

            if not dag.nodes:
                empty_plan_attempts += 1
                max_empty = settings.research_empty_plan_max_retries
                await _log(
                    f"[{cycles}] ChiefEditor: порожній план — повтор "
                    f"({empty_plan_attempts}/{max_empty})"
                )
                if empty_plan_attempts >= max_empty:
                    return self._fail(
                        run,
                        "ChiefEditor",
                        f"Не вдалося сформувати DAG план після {empty_plan_attempts} спроб. "
                        "Модель не повернула валідні nodes[] — перевірте LLM або спрощуйте запит.",
                    )
                if empty_plan_attempts >= 2:
                    _reset_planning_session(run)
                    kwargs["session_id"] = None
                continue

            empty_plan_attempts = 0

            # ── 2. Guide + Auditor (parallel ready nodes) ────────────
            ready = dag.ready_nodes()
            if ready:
                sem = asyncio.Semaphore(settings.deep_research_parallel_nodes)
                await asyncio.gather(
                    *[self._process_node(host, run, dag, node, sem, kwargs, _log) for node in ready]
                )
                research_store.save(run)
                if await _apply_user_stop(run, _log):
                    partial_stop = True
                    break

            # ── 3. Writer: approved unwritten nodes ─────────────────
            for node in dag.approved_unwritten():
                run.phase = ResearchPhase.SYNTHESIS
                await _log(f"[{cycles}] Writer: {node.id} — запис у memory…")
                w = await dag_agents.run_dag_agent(
                    host,
                    role=AgentRole.WRITER,
                    message=self._writer_node_prompt(run, dag, node),
                    node_id=node.id,
                    **kwargs,
                )
                run.internal_session_id = w.result.session_id or run.internal_session_id
                if w.result.pending_hitl:
                    return self._hitl(run, w.result.pending_hitl, ResearchPhase.SYNTHESIS)
                if _is_llm_failure(w.result.reply or ""):
                    return self._fail(run, f"Writer:{node.id}", w.result.reply)
                if await _apply_user_stop(run, _log):
                    partial_stop = True
                    break
                if str(w.result.reply or "").startswith("[зупинено"):
                    partial_stop = True
                    await _log("Зупинено користувачем — завершую цикл і формую звіт…")
                    break
                if w.data:
                    note_id = w.data.get("master_note_id") or f"research-{run.pipeline_id[:8]}-{node.id}.md"
                    node.memory_note_id = str(note_id)
                node.status = NodeStatus.WRITTEN
                update_node_task(node)
                try:
                    from app.memory.guardian import clear_research_cooldown

                    clear_research_cooldown(run.pipeline_id)
                except Exception:
                    pass
                await _log(f"[{cycles}] Writer: {node.id} → memory")
                if await _apply_user_stop(run, _log):
                    partial_stop = True
                    break

            if partial_stop:
                break

            # ── 4. Entropy convergence ───────────────────────────────
            run.phase = ResearchPhase.CONVERGENCE
            ent = evaluate_dag_entropy(dag)
            run.ctx.convergence.score = ent["entropy"]
            run.ctx.convergence.components = {
                "entropy": ent["entropy"],
                "delta_I": ent["delta_I"],
                "epsilon": ent["epsilon"],
            }
            run.ctx.convergence.converged = ent["converged"]
            run.ctx.viz = build_dag_viz(dag)

            verdict = (
                "насичення — фінальний звіт"
                if ent["converged"]
                else "продовжую дослідження"
            )
            await _log(
                f"[{cycles}] Конвергенція: H={ent['entropy']:.3f} ΔI={ent['delta_I']:.4f} — {verdict}"
            )

            if ent["converged"] and dag.all_terminal():
                break
            if ent["converged"] and not dag.has_pending_work():
                break
            if not dag.has_pending_work() and not ready:
                break

        run = await self.finalize_report(
            host,
            run,
            partial=partial_stop or run.cancel_requested,
            on_event=on_event,
            log_fn=_log,
            kwargs=kwargs,
            dag=dag,
            cycles=cycles,
        )
        return run

    async def finalize_report(
        self,
        host,
        run: "ResearchRun",
        *,
        partial: bool = False,
        on_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        log_fn: Callable[[str], Awaitable[None]] | None = None,
        kwargs: dict[str, Any] | None = None,
        dag: ResearchDAG | None = None,
        cycles: int = 0,
    ) -> "ResearchRun":
        from app.pipeline.research.state_machine import ResearchPhase, research_store

        async def _log(line: str) -> None:
            if log_fn:
                await log_fn(line)
            else:
                run.progress_log.append(line)
                research_store.save(run)

        dag = dag or getattr(run, "dag", None) or ResearchDAG.from_dict(
            (run.to_dict().get("dag") if hasattr(run, "to_dict") else None)
        )
        if not hasattr(run, "dag"):
            run.dag = dag  # type: ignore[attr-defined]

        kw = kwargs or dict(
            session_id=run.internal_session_id,
            client_id=PIPELINE_CLIENT_ID,
            pipeline_id=run.pipeline_id,
            terminal_id=run.terminal_id,
            compressed_context=run.progress_log[-12:],
            on_event=on_event,
        )

        if partial and not run.final_report:
            await _log("Формую звіт за зібраним матеріалом (дострокова зупинка)…")

        try:
            report = await self._generate_final_report(host, run, dag, kw, partial=partial, log_fn=_log)
        except Exception as exc:
            await _log(f"Writer збій — fallback-звіт: {exc}")
            report = self.build_early_stop_report(run)

        run.final_report = report
        if partial or run.cancel_requested:
            run.state = "cancelled"
            run.phase = ResearchPhase.CANCELLED
            label = "за зупинкою" if partial else ""
            await _log(f"Звіт {label} готовий ({len(report)} символів)".strip())
        else:
            run.phase = ResearchPhase.DONE
            run.state = "done"
            await _log(f"[{cycles}] Фінальний звіт готовий ({len(report)} символів)")

        from app.sessions.store import session_store

        if run.session_id and report:
            prefix = "[Research Report — частковий]" if partial else "[Research Report]"
            session_store.append_message(run.session_id, "assistant", f"{prefix} {report}")

        if not partial:
            log_event("dag_research_done", pipeline_id=run.pipeline_id, cycles=cycles)
        else:
            log_event("dag_research_partial_done", pipeline_id=run.pipeline_id, cycles=cycles)
        research_store.save(run)
        return run

    async def _generate_final_report(
        self,
        host,
        run: "ResearchRun",
        dag: ResearchDAG,
        kwargs: dict[str, Any],
        *,
        partial: bool = False,
        log_fn: Callable[[str], Awaitable[None]] | None = None,
    ) -> str:
        from app.pipeline.research.state_machine import ResearchPhase

        if log_fn:
            await log_fn(f"{'Частковий' if partial else 'Фінальний'} звіт: синтез матеріалу…")
        run.phase = ResearchPhase.REPORT
        synthesis = await self._collect_synthesis_context(host, dag, run=run, partial=partial)
        if partial and not self._has_collectable_node_data(dag):
            if log_fn:
                await log_fn("Частковий звіт: рання зупинка — формую з progress log…")
            return self._fallback_partial_report(run, dag, synthesis)
        if partial:
            from app.agents import cancel as cancel_flags

            sid = kwargs.get("session_id") or run.internal_session_id
            if sid:
                cancel_flags.clear(sid)
        final = await dag_agents.run_dag_agent(
            host,
            role=AgentRole.WRITER,
            message=self._final_report_prompt(run, dag, synthesis, partial=partial),
            expect_json=False,
            use_tools=not partial,
            allow_during_cancel=partial,
            language_mode="final",
            language_source=run.goal,
            max_tokens_override=settings.research_final_report_max_tokens,
            **kwargs,
        )
        run.internal_session_id = final.result.session_id or run.internal_session_id
        if final.result.pending_hitl:
            self._hitl(run, final.result.pending_hitl, ResearchPhase.REPORT)
            return (final.result.reply or "").strip()
        reply = (final.result.reply or "").strip()
        if partial and self._is_stop_or_empty_report(reply):
            fallback = self._fallback_partial_report(run, dag, synthesis)
            if log_fn:
                await log_fn(f"Writer недоступний — частковий звіт з DAG ({len(fallback)} символів)")
            return fallback
        if _is_llm_failure(reply):
            if partial:
                fallback = self._fallback_partial_report(run, dag, synthesis)
                if log_fn:
                    await log_fn(f"LLM збій — частковий звіт з DAG ({len(fallback)} символів)")
                return fallback
            self._fail(run, "FinalReport", reply)
            return reply

        return await self._resolve_final_report(host, run, final, kwargs, partial=partial)

    async def _process_node(
        self,
        host,
        run: "ResearchRun",
        dag: ResearchDAG,
        node: ResearchNode,
        sem: asyncio.Semaphore,
        kwargs: dict[str, Any],
        log_fn: Callable[[str], Awaitable[None]],
    ) -> None:
        from app.pipeline.research.state_machine import ResearchPhase, research_store

        async with sem:
            if _user_stop_requested(run.pipeline_id):
                _sync_cancel_into_run(run)
                research_store.save(run)
                return
            node.status = NodeStatus.EXPLORING
            update_node_task(node)
            run.phase = ResearchPhase.RETRIEVAL
            await log_fn(f"[{dag.cycle}] Guide: {node.id} exploring…")

            g = await dag_agents.run_dag_agent(
                host,
                role=AgentRole.GUIDE,
                message=self._guide_prompt(run, node),
                node_id=node.id,
                **kwargs,
            )
            run.internal_session_id = g.result.session_id or run.internal_session_id
            if g.result.pending_hitl:
                run.pending_hitl = g.result.pending_hitl
                run.blocked_phase = ResearchPhase.RETRIEVAL.value
                run.phase = ResearchPhase.HITL
                run.state = "awaiting_hitl"
                research_store.save(run)
                return
            if _sync_cancel_into_run(run) or str(g.result.reply or "").startswith("[зупинено"):
                research_store.save(run)
                return
            if _is_llm_failure(g.result.reply or ""):
                node.status = NodeStatus.REJECTED
                update_node_task(node)
                await log_fn(f"[{dag.cycle}] Guide: {node.id} LLM збій — backtrack")
                research_store.save(run)
                return
            if g.data:
                node.guide_summary = str(g.data.get("summary", ""))
                raw_facts = g.data.get("facts") or []
                parsed = [
                    ResearchFact.from_dict(f) for f in raw_facts if isinstance(f, dict)
                ]
                node.collected_facts = parsed
                node.facts = list(parsed)
                research_store.save(run)
                await log_fn(f"[{dag.cycle}] Guide: {node.id} — {len(parsed)} facts зібрано")
            elif g.result.tools_used:
                await log_fn(
                    f"[{dag.cycle}] Guide: {node.id} — tools без JSON facts "
                    f"({', '.join(g.result.tools_used[:6])})"
                )

            proceed, reject_reason = pre_audit_gate(node)
            if not proceed:
                log_event(
                    "guide_pre_audit_reject",
                    pipeline_id=run.pipeline_id,
                    node_id=node.id,
                    cycle=dag.cycle,
                    reason=reject_reason,
                    guide_data=g.data,
                    guide_reply=(g.result.reply or "")[:4000],
                    tools_used=g.result.tools_used,
                )
                node.status = NodeStatus.REJECTED
                node.auditor_feedback = f"mechanical reject: {reject_reason}"
                node.auditor_score = 0.0
                update_node_task(node)
                await log_fn(
                    f"[{dag.cycle}] Guide: {node.id} rejected (pre-audit: {reject_reason})"
                )
                research_store.save(run)
                return

            node.status = NodeStatus.AUDITING
            update_node_task(node)
            run.phase = ResearchPhase.VERIFY_EVIDENCE
            await log_fn(f"[{dag.cycle}] Auditor: {node.id} auditing…")

            a = await dag_agents.run_dag_agent(
                host,
                role=AgentRole.AUDITOR,
                message=self._auditor_prompt(run, node),
                node_id=node.id,
                **kwargs,
            )
            run.internal_session_id = a.result.session_id or run.internal_session_id
            if a.result.pending_hitl:
                run.pending_hitl = a.result.pending_hitl
                run.blocked_phase = ResearchPhase.VERIFY_EVIDENCE.value
                run.phase = ResearchPhase.HITL
                run.state = "awaiting_hitl"
                research_store.save(run)
                return
            if _sync_cancel_into_run(run) or str(a.result.reply or "").startswith("[зупинено"):
                research_store.save(run)
                return
            if _is_llm_failure(a.result.reply or ""):
                node.status = NodeStatus.REJECTED
                update_node_task(node)
                await log_fn(f"[{dag.cycle}] Auditor: {node.id} LLM збій — backtrack")
                research_store.save(run)
                return
            if a.data:
                node.auditor_score = float(a.data.get("score", 0))
                llm_feedback = str(a.data.get("feedback", ""))
                verdict = str(a.data.get("verdict", "rejected")).lower()
                audited_raw = a.data.get("facts") or []
                audited_facts = [
                    ResearchFact.from_dict(f) for f in audited_raw if isinstance(f, dict)
                ]
                final_verdict, accepted_facts, mechanical_note = enforce_auditor_verdict(
                    node,
                    verdict=verdict,
                    score=node.auditor_score,
                    audited_facts=audited_facts or None,
                )
                node.facts = accepted_facts
                feedback_parts = [p for p in (llm_feedback, mechanical_note) if p]
                node.auditor_feedback = " | ".join(feedback_parts)
                if final_verdict == "approved":
                    node.status = NodeStatus.APPROVED
                    await log_fn(
                        f"[{dag.cycle}] Auditor: {node.id} approved "
                        f"(score={node.auditor_score:.2f}, facts={len(accepted_facts)})"
                    )
                else:
                    node.status = NodeStatus.REJECTED
                    await log_fn(
                        f"[{dag.cycle}] Auditor: {node.id} rejected — backtrack"
                        + (f" ({mechanical_note})" if mechanical_note else "")
                    )
            else:
                node.status = NodeStatus.REJECTED
                node.auditor_feedback = "mechanical reject: invalid auditor JSON"

            update_node_task(node)
            research_store.save(run)

    def _chief_editor_prompt(self, run: "ResearchRun", dag: ResearchDAG, rejected: list[str]) -> str:
        ctx = {
            "goal": run.goal,
            "cycle": dag.cycle,
            "existing_nodes": dag.summary_for_ui(),
            "rejected_nodes": rejected,
            "edges": dag.edges,
        }
        return (
            f"Research goal: {run.goal}\n\n"
            f"Current DAG state:\n{json.dumps(ctx, ensure_ascii=False, indent=2)}\n\n"
            "Produce or extend the research DAG. Add new nodes for rejected branches.\n"
            "Do NOT use web_search or fetch_url — Guide collects web data per node.\n"
            "You may use memory/workspace tools only for local context.\n"
            '{"nodes": [...], "edges": [[from, to]], "stop_criteria": [...], "notes": "..."}'
        )

    def _guide_prompt(self, run: "ResearchRun", node: ResearchNode) -> str:
        return (
            f"Research goal: {run.goal}\n"
            f"Node: {node.id} — {node.title}\n"
            f"Search queries: {json.dumps(node.search_queries, ensure_ascii=False)}\n\n"
            "Two-level collection: web_search → fetch_url_js for top hits. "
            "Also check memory/workspace if relevant.\n"
            '{"summary": "...", "facts": [{"id":"f1","text":"...","source":"web","url":"..."}], "gaps": []}'
        )

    def _auditor_prompt(self, run: "ResearchRun", node: ResearchNode) -> str:
        return (
            f"Research goal: {run.goal}\n"
            f"Node: {node.id} — {node.title}\n"
            f"Guide summary: {node.guide_summary}\n"
            f"Facts: {json.dumps([f.to_dict() for f in node.facts], ensure_ascii=False)}\n\n"
            "Rubric audit. Score each fact weight 0-1 and unique true/false.\n"
            '{"verdict": "approved|rejected", "score": 0.0, "feedback": "...", '
            '"facts": [...], "backtrack_reason": "..."}'
        )

    def _writer_node_prompt(self, run: "ResearchRun", dag: ResearchDAG, node: ResearchNode) -> str:
        return (
            f"Pipeline: {run.pipeline_id}\n"
            f"Node: {node.id} — {node.title}\n"
            f"Approved facts: {json.dumps([f.to_dict() for f in node.facts], ensure_ascii=False)}\n\n"
            f"Create memory note via create_note. Link with [[research-{run.pipeline_id[:8]}-{node.id}]].\n"
            '{"report_markdown": "# ...", "master_note_id": "research-..."}'
        )

    def _final_report_prompt(
        self,
        run: "ResearchRun",
        dag: ResearchDAG,
        synthesis: str,
        *,
        partial: bool = False,
    ) -> str:
        min_chars = (
            settings.research_partial_report_min_chars
            if partial
            else settings.research_final_report_min_chars
        )
        stage = (
            "PARTIAL FINAL REPORT — користувач зупинив дослідження достроково.\n"
            "Збери **максимально якісний** звіт з УСЬОГО наявного матеріалу: approved, written, "
            "rejected, in-progress вузли. Чітко познач незавершені вузли, прогалини та обмеження.\n"
            "Розділ «Стан дослідження на момент зупинки» — обовʼязковий (цикл, вузли, що лишились).\n"
        ) if partial else (
            "FINAL REPORT — головний deliverable для користувача.\n"
        )
        return (
            f"Research goal: {run.goal}\n"
            f"Pipeline: {run.pipeline_id}\n"
            f"DAG cycle: {dag.cycle}, nodes: {len(dag.nodes)}\n\n"
            f"Stage: {stage}\n"
            f"Зібраний матеріал (вузли, факти, memory notes, progress):\n{synthesis}\n\n"
            "Вимоги до звіту (Markdown, мова — **українська**):\n"
            f"- Мінімум {min_chars} символів у фінальному reply.\n"
            "- **≥4 Markdown-таблиці**: порівняння варіантів/джерел, матриця фактів, рекомендації "
            "(пріоритет|дія|обґрунтування), повний список джерел (#|назва|URL|тип|надійність).\n"
            "- Розділи:\n"
            "  1. # Звіт: {тема}\n"
            "  2. ## Короткий підсумок (TL;DR) — 5–10 пунктів\n"
            "  3. ## Методологія — вузли DAG, джерела, цикли, обмеження\n"
            + ("  4. ## Стан дослідження на момент зупинки\n" if partial else "")
            + "  ## Ключові висновки — кожен з посиланням на факт/URL\n"
            "  ## Детальні знахідки — підрозділ **на кожен вузол з даними** (таблиця фактів)\n"
            "  ## Порівняльний аналіз\n"
            "  ## Рекомендації (таблиця)\n"
            "  ## Обмеження та відкриті питання\n"
            "  ## Джерела (таблиця)\n"
            "- Не вигадуй факти поза переданими даними; rejected/incomplete — з caveat.\n"
            "- Кожен висновок привʼязуй до джерела.\n\n"
            "Формат: поверни **лише повний Markdown звіт** (без JSON-обгортки). "
            f"Також збережи текст через create_note id research-{run.pipeline_id[:8]}-report.md "
            "з тегами research, deep-research."
        )

    async def _collect_synthesis_context(
        self,
        host,
        dag: ResearchDAG,
        *,
        run: "ResearchRun | None" = None,
        partial: bool = False,
    ) -> str:
        status_counts: dict[str, int] = {}
        for node in dag.nodes.values():
            status_counts[node.status.value] = status_counts.get(node.status.value, 0) + 1

        preamble = [
            f"Pipeline goal: {run.goal if run else ''}",
            f"Cycle: {dag.cycle}, total nodes: {len(dag.nodes)}",
            "Node status counts: " + ", ".join(f"{k}={v}" for k, v in sorted(status_counts.items())),
        ]
        if run and run.progress_log:
            tail = run.progress_log[-20:]
            preamble.append("Recent progress log:\n" + "\n".join(f"- {line}" for line in tail))

        blocks: list[str] = []
        for node in dag.nodes.values():
            if not partial:
                if node.status not in (NodeStatus.APPROVED, NodeStatus.WRITTEN):
                    continue
            else:
                has_data = bool(
                    node.guide_summary
                    or node.facts
                    or node.collected_facts
                    or node.memory_note_id
                    or node.auditor_feedback
                    or node.status
                    not in (NodeStatus.PLANNED,)
                )
                if not has_data:
                    continue

            parts = [
                f"### {node.id}: {node.title}",
                f"Status: {node.status.value}",
            ]
            if node.auditor_score:
                parts.append(f"Auditor score: {node.auditor_score:.2f}")
            if node.auditor_feedback:
                parts.append(f"Auditor feedback: {node.auditor_feedback[:2000]}")
            if node.guide_summary:
                parts.append(f"Guide summary: {node.guide_summary[:6000]}")
            display_facts = node.facts or node.collected_facts
            if display_facts:
                label = "Verified facts" if node.facts else "Collected facts (unverified)"
                parts.append(
                    f"{label}:\n"
                    + json.dumps(
                        [f.to_dict() for f in display_facts], ensure_ascii=False, indent=2
                    )
                )
            if node.memory_note_id and host is not None:
                try:
                    note = await host.call_tool("get_note", {"note_id": node.memory_note_id})
                    if note and not note.startswith("ERROR"):
                        parts.append(f"Memory note ({node.memory_note_id}):\n{note[:16000]}")
                except Exception:
                    pass
            blocks.append("\n".join(parts))

        body = "\n\n".join(blocks) if blocks else "(немає вузлів із зібраними даними)"
        return "\n\n".join(preamble) + "\n\n---\n\n" + body

    @staticmethod
    def _has_collectable_node_data(dag: ResearchDAG) -> bool:
        for node in dag.nodes.values():
            if (
                node.guide_summary
                or node.facts
                or node.collected_facts
                or node.memory_note_id
                or node.auditor_feedback
                or node.status not in (NodeStatus.PLANNED,)
            ):
                return True
        return False

    def build_early_stop_report(self, run: "ResearchRun") -> str:
        """Синхронний fallback-звіт, якщо Writer/finalize не встигли."""
        dag: ResearchDAG = getattr(run, "dag", None) or ResearchDAG.from_dict(
            (run.to_dict().get("dag") if hasattr(run, "to_dict") else None)
        )
        synthesis = (
            f"Pipeline goal:\n{(run.goal or '').strip()}\n\n"
            f"Progress log:\n" + "\n".join(f"- {line}" for line in run.progress_log[-30:])
        )
        return self._fallback_partial_report(run, dag, synthesis)

    @staticmethod
    def _is_stop_or_empty_report(reply: str) -> bool:
        text = (reply or "").strip()
        if not text or len(text) < 80:
            return True
        return text.startswith("[зупинено") or text == "[зупинено користувачем]"

    def _fallback_partial_report(
        self,
        run: "ResearchRun",
        dag: ResearchDAG,
        synthesis: str,
    ) -> str:
        """Markdown-чернетка з DAG без LLM, якщо Writer не зміг синтезувати."""
        status_lines = []
        for node in dag.nodes.values():
            status_lines.append(f"- **{node.id}** ({node.title}): {node.status.value}")

        goal = (run.goal or "Дослідження").strip()
        title = goal.split("\n")[0][:120]
        phase = run.phase.value if hasattr(run, "phase") else "unknown"

        sections = [
            f"# Звіт (частковий): {title}",
            "",
            "## Стан дослідження на момент зупинки",
            f"- Pipeline: `{run.pipeline_id}`",
            f"- Фаза: **{phase}**",
            f"- Цикл DAG: {dag.cycle}",
            f"- Вузлів у плані: {len(dag.nodes)}",
            "",
        ]
        if len(dag.nodes) == 0:
            sections.extend([
                "- **Планування не завершено** — ChiefEditor не сформував вузли DAG до зупинки.",
                "- Нижче — мета дослідження та журнал прогресу (включно з результатами memory-інструментів).",
                "",
            ])
        sections.extend([
            "### Вузли",
            *(status_lines or ["- (план порожній — дослідження зупинено на етапі планування)"]),
            "",
            "## Мета дослідження",
            goal[:8000],
            "",
            "## Короткий підсумок (TL;DR)",
            "- Дослідження зупинено користувачем до завершення всіх вузлів.",
            "- Нижче — зібраний матеріал на момент зупинки (guide summaries, факти, progress log).",
            "",
            "## Зібраний матеріал",
            synthesis[:50000],
            "",
            "## Обмеження",
            "- Звіт згенеровано без повного LLM-синтезу (рання зупинка або Writer перервано).",
            "- Для повного звіту перезапустіть дослідження або уточніть запит у чаті.",
        ])
        return "\n".join(sections)

    async def _fetch_master_note(self, host, pipeline_id: str, note_id: str | None = None) -> str:
        if host is None:
            return ""
        candidates = [
            note_id or "",
            f"research-{pipeline_id[:8]}-report.md",
            f"research-{pipeline_id}-report.md",
        ]
        seen: set[str] = set()
        for cid in candidates:
            cid = (cid or "").strip()
            if not cid or cid in seen:
                continue
            seen.add(cid)
            try:
                text = await host.call_tool("get_note", {"note_id": cid})
            except Exception:
                continue
            if text and not text.startswith("ERROR"):
                return text.strip()
        return ""

    async def _resolve_final_report(
        self,
        host,
        run: "ResearchRun",
        final: dag_agents.DagAgentResult,
        kwargs: dict[str, Any],
        *,
        partial: bool = False,
    ) -> str:
        min_chars = (
            settings.research_partial_report_min_chars
            if partial
            else settings.research_final_report_min_chars
        )
        note_id = None
        if final.data:
            note_id = str(final.data.get("master_note_id") or "").strip() or None

        report = _markdown_from_reply(final.result.reply or "")
        if final.data:
            json_md = str(final.data.get("report_markdown", "")).strip()
            if len(json_md) > len(report):
                report = json_md

        if len(report) < min_chars:
            from_note = await self._fetch_master_note(host, run.pipeline_id, note_id)
            if len(from_note) > len(report):
                report = from_note

        if len(report) < min_chars and not partial:
            partial_note = " (частковий звіт за зупинкою)" if partial else ""
            expanded = await dag_agents.run_dag_agent(
                host,
                role=AgentRole.WRITER,
                message=(
                    f"Research goal: {run.goal}\n\n"
                    f"Поточний звіт{partial_note} занадто короткий ({len(report)} символів). "
                    f"Розшир до мінімум {min_chars} символів Markdown:\n"
                    "- додай ≥4 таблиці (факти, порівняння, рекомендації, джерела);\n"
                    "- розгорни підрозділ на кожен вузол з даними;\n"
                    "- ключові висновки, обмеження, відкриті питання.\n\n"
                    f"Чернетка:\n{report[:25000]}"
                ),
                expect_json=False,
                use_tools=False,
                language_mode="final",
                language_source=run.goal,
                max_tokens_override=settings.research_final_report_max_tokens,
                session_id=final.result.session_id,
                **{k: v for k, v in kwargs.items() if k != "session_id"},
            )
            expanded_md = _markdown_from_reply(expanded.result.reply or "")
            if len(expanded_md) > len(report):
                report = expanded_md

        return report.strip()

    def _hitl(self, run: "ResearchRun", pending: dict, phase) -> "ResearchRun":
        from app.pipeline.research.state_machine import ResearchPhase

        run.pending_hitl = pending
        run.blocked_phase = phase.value
        run.phase = ResearchPhase.HITL
        run.state = "awaiting_hitl"
        return run

    def _fail(self, run: "ResearchRun", stage: str, reply: str) -> "ResearchRun":
        from app.pipeline.research.state_machine import ResearchPhase

        run.progress_log.append(f"Збій {stage}: {(reply or '')[:200]}")
        run.phase = ResearchPhase.FAILED
        run.state = "failed"
        return run


dag_orchestrator = DagOrchestrator()
