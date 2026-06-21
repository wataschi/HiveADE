"""DAG agent runners with full tool access and research middleware."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from app.agents.loop import (
    CHIEF_EDITOR_ITERATION_LIMIT_SYNTHESIS,
    GUIDE_ITERATION_LIMIT_SYNTHESIS,
    AgentRunResult,
    run_agent_loop,
)
from app.agents.router import CHIEF_EDITOR_PLANNING_TOOLS, DEEP_RESEARCH_TOOLS, AgentRole
from app.config import settings
from app.pipeline.research.middleware.context import ResearchMiddlewareContext, pipeline_cancel_requested, set_research_context
from app.pipeline.research.middleware.context_compress import compress_step_summaries
from app.pipeline.research.middleware.loop_detect import LOOP_META_PROMPT, should_inject_loop_prompt
from app.pipeline.research.dag.tool_digest import (
    format_tool_evidence_digest,
    guide_payload_from_tools,
)

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)
_JSON_ONLY = "Respond with a SINGLE valid JSON object only. No prose outside JSON."


@dataclass
class DagAgentResult:
    data: dict[str, Any] | None
    result: AgentRunResult


def extract_json(text: str) -> dict[str, Any] | None:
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


def _max_tool_rounds_for_role(role: AgentRole | str) -> int:
    from app.agents.router import role_name

    if role_name(role) == "chief_editor":
        return settings.deep_research_planning_max_tool_rounds
    if role_name(role) == "guide":
        cap = settings.deep_research_guide_max_tool_rounds
        if cap > 0:
            return min(settings.deep_research_max_tool_rounds, cap)
    return settings.deep_research_max_tool_rounds


def guide_json_needs_facts_retry(data: dict[str, Any] | None) -> bool:
    """Guide повернув JSON, але без фактів для pre_audit_gate."""
    if not data:
        return False
    raw = data.get("facts")
    if not raw:
        return True
    if not isinstance(raw, list):
        return True
    for item in raw:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text", "")).strip()
        if text:
            return False
    return True


def chief_editor_json_needs_nodes_retry(data: dict[str, Any] | None) -> bool:
    """ChiefEditor повернув JSON без валідних id у nodes[]."""
    if not data:
        return True
    raw = data.get("nodes")
    if not isinstance(raw, list) or not raw:
        return True
    for item in raw:
        if isinstance(item, dict) and str(item.get("id", "")).strip():
            return False
    return True


def _tools_for_dag_role(role: AgentRole, allowed_tools_override: frozenset[str] | None) -> frozenset[str]:
    if allowed_tools_override is not None:
        return allowed_tools_override
    if role == AgentRole.CHIEF_EDITOR:
        return CHIEF_EDITOR_PLANNING_TOOLS
    return DEEP_RESEARCH_TOOLS


_GUIDE_FACTS_RETRY = (
    "Your JSON was valid but facts[] is empty or has no extractable fact text. "
    "You already ran research tools in this session — do NOT call tools again. "
    "Extract 1–3 facts WITH provenance (url or named source) from your prior tool results.\n"
    '{"summary": "...", "facts": [{"id":"f1","text":"...","source":"web","url":"https://..."}], "gaps": []}'
)

_CHIEF_EDITOR_NODES_RETRY = (
    "Your JSON was missing or had empty nodes[] (no valid id fields). "
    "Do NOT call tools — output the research DAG plan now.\n"
    "Use tool results already in this conversation (memory/search_notes/read_file) "
    "to decompose the goal into concrete research branches.\n"
    "Each node needs unique id, title, parent_ids, and non-empty search_queries for SearXNG.\n"
    '{"nodes":[{"id":"T1","title":"...","parent_ids":[],"search_queries":["..."]}],'
    '"edges":[],"stop_criteria":["..."],"notes":"..."}'
)


async def _synthesize_chief_editor_plan(
    host,
    *,
    role: AgentRole,
    original_message: str,
    loop_result: AgentRunResult,
    client_id: str,
    terminal_id: str | None,
    language_mode: str,
    language_source: str | None,
    max_tokens_override: int | None,
    on_event: Callable[[dict[str, Any]], Awaitable[None]] | None,
) -> tuple[dict[str, Any] | None, AgentRunResult]:
    """JSON-only plan synthesis with full tool-loop context (fixes empty nodes after search_notes)."""
    from app.agents.language import working_language_directive, final_language_directive
    from app.agents.loop import _synthesize_final_reply
    from app.agents.router import get_profile
    from app.llm.thinking import should_disable_thinking

    profile = get_profile(role)
    sid = loop_result.session_id or ""
    model = profile.resolve_model(settings)
    max_tokens = max_tokens_override or settings.max_tokens_per_turn
    lang_primary = language_source or original_message
    lang_rule = (
        working_language_directive()
        if language_mode == "intermediate"
        else final_language_directive(lang_primary)
    )
    disable_thinking = should_disable_thinking(tools=None, research_mode=True, interactive=False)
    messages = loop_result.loop_messages or []
    if not messages:
        return None, loop_result

    synthesis_prompt = (
        f"{CHIEF_EDITOR_ITERATION_LIMIT_SYNTHESIS}\n\n{_CHIEF_EDITOR_NODES_RETRY}\n\n"
        f"Original planning task:\n{original_message[:6000]}"
    )

    async def emit_llm_retry(**data: Any) -> None:
        if on_event:
            await on_event({"type": "status", "state": "llm_retry", **data})

    reply = await _synthesize_final_reply(
        sid,
        model=model,
        messages=messages,
        tools_used=loop_result.tools_used,
        lang_rule=lang_rule,
        max_tokens=max_tokens,
        disable_thinking=disable_thinking,
        on_retry=emit_llm_retry,
        synthesis_prompt=synthesis_prompt,
    )
    data = extract_json(reply) if reply else None
    return data, AgentRunResult(
        reply=reply or loop_result.reply,
        tools_used=loop_result.tools_used,
        session_id=loop_result.session_id,
        iterations_used=loop_result.iterations_used,
        exhausted_batch=loop_result.exhausted_batch,
        loop_messages=loop_result.loop_messages,
    )


async def _synthesize_guide_facts(
    host,
    *,
    role: AgentRole,
    original_message: str,
    loop_result: AgentRunResult,
    client_id: str,
    terminal_id: str | None,
    language_mode: str,
    language_source: str | None,
    max_tokens_override: int | None,
    on_event: Callable[[dict[str, Any]], Awaitable[None]] | None,
) -> tuple[dict[str, Any] | None, AgentRunResult]:
    """JSON facts synthesis with full Guide tool-loop context (fixes empty facts[] after web_search)."""
    from app.agents.language import working_language_directive, final_language_directive
    from app.agents.loop import _synthesize_final_reply
    from app.agents.router import get_profile
    from app.llm.thinking import should_disable_thinking

    profile = get_profile(role)
    sid = loop_result.session_id or ""
    model = profile.resolve_model(settings)
    max_tokens = max_tokens_override or settings.max_tokens_per_turn
    lang_primary = language_source or original_message
    lang_rule = (
        working_language_directive()
        if language_mode == "intermediate"
        else final_language_directive(lang_primary)
    )
    disable_thinking = should_disable_thinking(tools=None, research_mode=True, interactive=False)
    messages = loop_result.loop_messages or []
    if not messages:
        return None, loop_result

    digest = format_tool_evidence_digest(messages)
    synthesis_prompt = (
        f"{GUIDE_ITERATION_LIMIT_SYNTHESIS}\n\n{_GUIDE_FACTS_RETRY}\n\n"
        f"Original node task:\n{original_message[:4000]}\n\n"
        f"Collected tool evidence (all successful calls):\n{digest}"
    )

    async def emit_llm_retry(**data: Any) -> None:
        if on_event:
            await on_event({"type": "status", "state": "llm_retry", **data})

    reply = await _synthesize_final_reply(
        sid,
        model=model,
        messages=[
            messages[0],
            {
                "role": "user",
                "content": synthesis_prompt,
            },
        ],
        tools_used=loop_result.tools_used,
        lang_rule=lang_rule,
        max_tokens=max_tokens,
        disable_thinking=disable_thinking,
        on_retry=emit_llm_retry,
        synthesis_prompt=synthesis_prompt,
    )
    data = extract_json(reply) if reply else None
    return data, AgentRunResult(
        reply=reply or loop_result.reply,
        tools_used=loop_result.tools_used,
        session_id=loop_result.session_id,
        iterations_used=loop_result.iterations_used,
        exhausted_batch=loop_result.exhausted_batch,
        loop_messages=loop_result.loop_messages,
    )


async def run_dag_agent(
    host,
    *,
    role: AgentRole,
    message: str,
    session_id: str | None,
    client_id: str,
    pipeline_id: str,
    node_id: str = "",
    terminal_id: str | None = None,
    expect_json: bool = True,
    compressed_context: list[str] | None = None,
    language_mode: str = "intermediate",
    language_source: str | None = None,
    max_tokens_override: int | None = None,
    max_iterations_override: int | None = None,
    use_tools: bool = True,
    allow_during_cancel: bool = False,
    allowed_tools_override: frozenset[str] | None = None,
    on_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
) -> DagAgentResult:
    if pipeline_cancel_requested(pipeline_id) and not allow_during_cancel:
        return DagAgentResult(
            data=None,
            result=AgentRunResult(reply="[зупинено користувачем]", session_id=session_id),
        )
    mw_ctx = ResearchMiddlewareContext(
        pipeline_id=pipeline_id,
        node_id=node_id,
        allow_during_cancel=allow_during_cancel,
    )
    ctx_token = set_research_context(mw_ctx)
    tool_rounds = max_iterations_override if max_iterations_override is not None else _max_tool_rounds_for_role(role)
    role_tools = _tools_for_dag_role(role, allowed_tools_override)
    synthesis_prompt = None
    if role == AgentRole.CHIEF_EDITOR:
        synthesis_prompt = CHIEF_EDITOR_ITERATION_LIMIT_SYNTHESIS
    elif role == AgentRole.GUIDE:
        synthesis_prompt = GUIDE_ITERATION_LIMIT_SYNTHESIS
    try:
        full_message = message
        if compressed_context:
            block = compress_step_summaries(compressed_context)
            if block:
                full_message = f"Prior research steps:\n{block}\n\n{message}"

        result = await run_agent_loop(
            host=host,
            role=role,
            message=full_message,
            session_id=session_id,
            client_id=client_id,
            use_tools=use_tools,
            allowed_tools_override=role_tools,
            allow_reasoning=True,
            persist_messages=False,
            terminal_id=terminal_id,
            language_mode=language_mode,
            language_source=language_source,
            max_iterations_override=tool_rounds,
            max_tokens_override=max_tokens_override,
            research_mode=True,
            on_event=on_event,
            synthesis_prompt_override=synthesis_prompt,
        )

        if result.reply and should_inject_loop_prompt(result.reply, mw_ctx.assistant_replies):
            retry_msg = f"{LOOP_META_PROMPT}\n\n{message}\n\n{_JSON_ONLY}"
            result = await run_agent_loop(
                host=host,
                role=role,
                message=retry_msg,
                session_id=result.session_id,
                client_id=client_id,
                use_tools=use_tools,
                allowed_tools_override=role_tools,
                allow_reasoning=True,
                persist_messages=False,
                terminal_id=terminal_id,
                language_mode=language_mode,
                language_source=language_source,
                max_iterations_override=tool_rounds,
                max_tokens_override=max_tokens_override,
                research_mode=True,
                on_event=on_event,
                synthesis_prompt_override=synthesis_prompt,
            )

        mw_ctx.assistant_replies.append(result.reply or "")

        data = None
        if expect_json:
            if result.reply:
                data = extract_json(result.reply)

            if (
                role == AgentRole.CHIEF_EDITOR
                and result.tools_used
                and result.loop_messages
                and (data is None or chief_editor_json_needs_nodes_retry(data))
            ):
                retried_data, result = await _synthesize_chief_editor_plan(
                    host,
                    role=role,
                    original_message=message,
                    loop_result=result,
                    client_id=client_id,
                    terminal_id=terminal_id,
                    language_mode=language_mode,
                    language_source=language_source,
                    max_tokens_override=max_tokens_override,
                    on_event=on_event,
                )
                if retried_data is not None:
                    data = retried_data
            elif (
                role == AgentRole.GUIDE
                and result.tools_used
                and result.loop_messages
                and (data is None or guide_json_needs_facts_retry(data))
            ):
                retried_data, result = await _synthesize_guide_facts(
                    host,
                    role=role,
                    original_message=message,
                    loop_result=result,
                    client_id=client_id,
                    terminal_id=terminal_id,
                    language_mode=language_mode,
                    language_source=language_source,
                    max_tokens_override=max_tokens_override,
                    on_event=on_event,
                )
                if retried_data is not None:
                    data = retried_data
            elif data is None and result.reply:
                retry = await run_agent_loop(
                    host=host,
                    role=role,
                    message=(
                        f"Your answer was not valid JSON. {_JSON_ONLY}\n\n"
                        f"Convert to JSON:\n{(result.reply or '')[:6000]}"
                    ),
                    session_id=result.session_id,
                    client_id=client_id,
                    use_tools=False,
                    allowed_tools_override=role_tools,
                    allow_reasoning=True,
                    persist_messages=False,
                    terminal_id=terminal_id,
                    language_mode=language_mode,
                    language_source=language_source,
                    max_iterations_override=1,
                    max_tokens_override=max_tokens_override,
                    research_mode=True,
                    on_event=on_event,
                    synthesis_prompt_override=synthesis_prompt,
                )
                data = extract_json(retry.reply)
                result = retry

            if role == AgentRole.CHIEF_EDITOR and chief_editor_json_needs_nodes_retry(data) and not result.tools_used:
                prior = json.dumps(data, ensure_ascii=False)[:2000] if data else "(none)"
                nodes_retry = await run_agent_loop(
                    host=host,
                    role=role,
                    message=(
                        f"{_CHIEF_EDITOR_NODES_RETRY}\n\n{_JSON_ONLY}\n\n"
                        f"Prior JSON attempt:\n{prior}\n\nOriginal task:\n{message}"
                    ),
                    session_id=result.session_id,
                    client_id=client_id,
                    use_tools=False,
                    allowed_tools_override=role_tools,
                    allow_reasoning=True,
                    persist_messages=False,
                    terminal_id=terminal_id,
                    language_mode=language_mode,
                    language_source=language_source,
                    max_iterations_override=1,
                    max_tokens_override=max_tokens_override,
                    research_mode=True,
                    on_event=on_event,
                    synthesis_prompt_override=synthesis_prompt,
                )
                retried = extract_json(nodes_retry.reply)
                if retried is not None:
                    data = retried
                result = nodes_retry

            if (
                role == AgentRole.GUIDE
                and (data is None or guide_json_needs_facts_retry(data))
                and not result.tools_used
            ):
                prior = json.dumps(data, ensure_ascii=False)[:2000] if data else "(none)"
                facts_retry = await run_agent_loop(
                    host=host,
                    role=role,
                    message=(
                        f"{_GUIDE_FACTS_RETRY}\n\n{_JSON_ONLY}\n\n"
                        f"Prior JSON attempt:\n{prior}\n\nOriginal task:\n{message}"
                    ),
                    session_id=result.session_id,
                    client_id=client_id,
                    use_tools=False,
                    allowed_tools_override=role_tools,
                    allow_reasoning=True,
                    persist_messages=False,
                    terminal_id=terminal_id,
                    language_mode=language_mode,
                    language_source=language_source,
                    max_iterations_override=1,
                    max_tokens_override=max_tokens_override,
                    research_mode=True,
                    on_event=on_event,
                    synthesis_prompt_override=synthesis_prompt,
                )
                retried = extract_json(facts_retry.reply)
                if retried is not None:
                    data = retried
                result = facts_retry

            if (
                role == AgentRole.GUIDE
                and (data is None or guide_json_needs_facts_retry(data))
                and result.loop_messages
            ):
                mech = guide_payload_from_tools(result.loop_messages)
                if mech is not None:
                    data = mech

        return DagAgentResult(data=data, result=result)
    finally:
        from app.pipeline.research.middleware.context import _research_ctx

        _research_ctx.reset(ctx_token)
