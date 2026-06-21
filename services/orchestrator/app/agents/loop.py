"""Reusable agent chat loop with MCP tools, HITL, and sessions."""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any, Callable, Awaitable, Coroutine

from app.agents import cancel as cancel_flags
from app.agents.context_compress import summary_block_for_session
from app.agents.intent import (
    ChatMode,
    allow_reasoning_for_mode,
    classify_intent,
    sampling_for_mode,
    split_thinking_content,
    system_suffix_for_mode,
)
from app.agents.language import final_language_directive, working_language_directive
from app.pipeline.research.middleware.context import pipeline_cancel_requested, research_context
from app.agents.reasoning_guard import REASONING_LOOP_NUDGE, detect_reasoning_loop
from app.agents.images import (
    ImageValidationError,
    StoredImage,
    image_part,
    load_image_data_url,
    validate_and_store,
)
from app.agents.orchestration import ORCHESTRATION_TOOLS, execute_orchestration_tool, merge_openai_tools
from app.agents.router import AgentRole, get_profile, role_name
from app.config import settings
from app.llm.client import (
    create_openai_client,
    empty_content_hint,
    extract_message,
    extract_text_content,
)
from app.logging.structured import log_event, sanitize_sandbox_output
from app.security.hitl import hitl_registry  # needs_hitl — закоментовано разом із HITL
from app.security.input_shield import wrap_user_data
from app.security.output_guard import validate_text_output
from app.security.pii_filter import filter_tool_args
from app.security.token_budget import token_budget
from app.sessions.store import session_store
from app.agents.memory_context import fetch_memory_context
from app.skills.learner import SkillTracker
from app.skills.signature import analyze_tool_result

_DIRECT_ANSWER_SUFFIX = (
    "\n\n[system: дай фінальну відповідь одразу у content, без довгого reasoning.]"
)
_ITERATION_LIMIT_SYNTHESIS = (
    "[system: досягнуто ліміт ітерацій агента. "
    "Дай фінальну відповідь користувачу БЕЗ tool calls:\n"
    "## Що зроблено\n## Результати / знахідки\n## Блокери або наступні кроки\n"
    "Будь конкретним — посилайся на результати інструментів вище.]"
)
CHIEF_EDITOR_ITERATION_LIMIT_SYNTHESIS = (
    "[system: досягнуто ліміт ітерацій планування DAG. "
    "НЕ збирай дані — поверни ОДИН JSON-об'єкт БЕЗ prose:\n"
    '{"nodes":[{"id":"T1","title":"...","parent_ids":[],"search_queries":["..."]}],'
    '"edges":[],"stop_criteria":["..."],"notes":"..."}\n'
    "Мінімум 3 вузли з унікальними id та непорожніми search_queries.]"
)
GUIDE_ITERATION_LIMIT_SYNTHESIS = (
    "[system: досягнуто ліміт ітерацій Guide. "
    "НЕ викликай tools — поверни ОДИН JSON-об'єкт БЕЗ prose:\n"
    '{"summary":"...","facts":[{"id":"f1","text":"...","source":"web","url":"https://..."}],'
    '"gaps":[]}\n'
    "Мінімум 1–3 факти з provenance (url або named source) — витягни з результатів інструментів вище.]"
)
GUIDE_TOOL_CAP_NUDGE = (
    "[system: достатньо tool calls для цього вузла. "
    "Зупини збір — поверни JSON з facts[] (≥3 факти з url/source) на основі результатів вище. "
    "Не повторюй однакові web_search.]"
)

_CANCEL_POLL_SECONDS = 0.3


class _CancelledByUser(Exception):
    """Користувач натиснув Стоп під час довгої операції (LLM/інструмент)."""


async def _synthesize_final_reply(
    sid: str,
    *,
    model: str,
    messages: list[dict[str, Any]],
    tools_used: list[str],
    lang_rule: str,
    max_tokens: int,
    disable_thinking: bool,
    on_retry: Callable[..., Awaitable[None]] | None = None,
    synthesis_prompt: str | None = None,
) -> str:
    """Один фінальний LLM-виклик без tools — підсумок після ліміту ітерацій."""
    if not messages:
        return ""
    prompt = synthesis_prompt or _ITERATION_LIMIT_SYNTHESIS
    tail = messages[-24:]
    synth_messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": f"{lang_rule.strip()}\n{prompt}",
        },
        *tail,
        {"role": "user", "content": prompt},
    ]
    try:
        completion = await _llm_completion_with_retry(
            sid,
            model=model,
            messages=synth_messages,
            tools=None,
            max_tokens=max_tokens,
            on_retry=on_retry,
            disable_thinking=disable_thinking,
        )
        msg, _ = extract_message(completion)
        if msg:
            from app.llm.thinking import strip_thinking_artifacts

            text = strip_thinking_artifacts(extract_text_content(msg))
            if text.strip():
                return text.strip()
    except Exception as exc:
        log_event("synthesis_failed", session_id=sid, error=str(exc), tools=len(tools_used))
    tool_list = ", ".join(tools_used[:12]) if tools_used else "немає"
    return (
        f"Досягнуто ліміт ітерацій агента. Виконано інструменти: {tool_list}.\n\n"
        "Задача не завершена повністю — продовжіть у режимі **Авто** або уточніть запит."
    )


async def _await_cancellable(sid: str, coro: Coroutine[Any, Any, Any]) -> Any:
    """Виконати coroutine, паралельно стежачи за прапорцем скасування сесії.

    При скасуванні задача переривається (HTTP-з'єднання закривається, тож
    Ollama/vLLM припиняє генерацію) і кидається _CancelledByUser.
    """
    task = asyncio.ensure_future(coro)
    try:
        while True:
            done, _ = await asyncio.wait({task}, timeout=_CANCEL_POLL_SECONDS)
            if done:
                return task.result()
            if cancel_flags.is_cancelled(sid):
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
                raise _CancelledByUser()
    except asyncio.CancelledError:
        task.cancel()
        raise


@dataclass
class AgentRunResult:
    reply: str
    tools_used: list[str] = field(default_factory=list)
    pending_hitl: dict[str, Any] | None = None
    session_id: str | None = None
    iterations_used: int = 0
    exhausted_batch: bool = False
    loop_messages: list[dict[str, Any]] | None = None


def _history_content(h: dict[str, Any], *, embed_images: bool, session_id: str) -> Any:
    """Content історичного повідомлення: image parts для останніх N,
    текстовий placeholder для старіших (захист контекстного вікна)."""
    attachments = h.get("attachments") or []
    text = h["content"]
    if not attachments:
        return text
    if embed_images:
        parts: list[dict[str, Any]] = [{"type": "text", "text": text}] if text else []
        image_parts = [
            image_part(url)
            for name in attachments
            if (url := load_image_data_url(session_id, name))
        ]
        if image_parts:
            return parts + image_parts
    placeholder = " ".join(f"[зображення: {name}]" for name in attachments)
    return f"{text}\n{placeholder}".strip()


def _persist_tool_message(sid: str, tool: str, args: dict[str, Any], result: str) -> None:
    """Зберегти tool-виклик в історії сесії (UI показує його згорнутим блоком).

    Роль 'tool' не потрапляє в LLM-контекст (історія фільтрується до
    user/assistant) — це виключно для відновлення хронології в чаті.
    """
    session_store.append_message(
        sid,
        "tool",
        json.dumps(
            {"tool": tool, "args": args, "result": (result or "")[:6000]},
            ensure_ascii=False,
        ),
    )


def _usage_tokens(completion: Any, fallback: int) -> int:
    """Фактичні токени з completion.usage; fallback — якщо endpoint не повертає usage."""
    usage = getattr(completion, "usage", None)
    total = getattr(usage, "total_tokens", None) if usage else None
    return int(total) if total else fallback


_TOOL_CONTINUATION_USER = (
    "Continue based on the tool results above. Use tools if needed, "
    "otherwise reply to the user."
)


def _user_text_from_content(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
        return "".join(parts).strip()
    return ""


def _has_plain_user_message(messages: list[dict[str, Any]]) -> bool:
    for msg in reversed(messages):
        if msg.get("role") != "user":
            continue
        return bool(_user_text_from_content(msg.get("content")))
    return False


def _append_continuation_user(
    messages: list[dict[str, Any]],
    text: str = _TOOL_CONTINUATION_USER,
) -> list[dict[str, Any]]:
    return [*messages, {"role": "user", "content": wrap_user_data(text)}]


def _prepare_messages_for_llm(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Qwen 3.x / LM Studio: Jinja-шаблон падає без «plain» user після tool-циклу."""
    if not messages:
        return messages
    if messages[-1].get("role") == "tool":
        return _append_continuation_user(messages)
    if not _has_plain_user_message(messages):
        return _append_continuation_user(messages, "Please continue.")
    return messages


def _anchored_session_history(session_id: str, limit: int) -> list[dict[str, Any]]:
    """Історія сесії з якорем першого user, якщо вікно обрізало початок діалогу."""
    history = session_store.get_messages(session_id, limit=limit)
    if not history:
        return []
    first_user = session_store.get_first_user_message(session_id)
    if first_user is None:
        return history
    if any(
        h.get("role") == "user" and h.get("content") == first_user.get("content")
        for h in history
    ):
        return history
    if len(history) >= limit:
        return [first_user, *history[:-1]]
    return [first_user, *history]


def _is_no_user_query_template_error(exc: BaseException) -> bool:
    return "no user query found in messages" in str(exc).lower()


async def _complete(
    client,
    *,
    model: str,
    messages: list[dict],
    tools: list | None,
    max_tokens: int,
    sampling: dict[str, float] | None = None,
    disable_thinking: bool = False,
):
    sampling_extra: dict[str, Any] | None = None
    if sampling:
        sampling_extra = {
            k: v
            for k, v in sampling.items()
            if k not in ("temperature", "top_p", "presence_penalty") and v is not None
        }
        if not sampling_extra:
            sampling_extra = None

    from app.llm.thinking import (
        merge_thinking_extra_body,
        messages_for_thinking_control,
    )

    tool_round = tools is not None
    prepared_messages = _prepare_messages_for_llm(messages)
    prepared_messages = messages_for_thinking_control(
        prepared_messages,
        disable_thinking=disable_thinking,
        tool_round=tool_round,
    )

    kwargs: dict[str, Any] = {
        "model": model,
        "messages": prepared_messages,
        "max_tokens": max_tokens,
    }
    if tools:
        kwargs["tools"] = tools
        kwargs["tool_choice"] = "auto"
    if sampling:
        kwargs["temperature"] = sampling.get("temperature")
        kwargs["top_p"] = sampling.get("top_p")
        kwargs["presence_penalty"] = sampling.get("presence_penalty")
    extra_body = merge_thinking_extra_body(
        sampling_extra,
        disable_thinking=disable_thinking,
        tool_round=tool_round,
    )
    if extra_body:
        kwargs["extra_body"] = extra_body
    try:
        return await client.chat.completions.create(**kwargs)
    except Exception as exc:
        if not _is_no_user_query_template_error(exc):
            raise
        retry_messages = _append_continuation_user(kwargs["messages"])
        if retry_messages == kwargs["messages"]:
            raise
        kwargs["messages"] = retry_messages
        return await client.chat.completions.create(**kwargs)


_TRANSIENT_ERROR_MARKERS = (
    "connection error",
    "connection refused",
    "connection reset",
    "connection aborted",
    "timed out",
    "timeout",
    "temporarily unavailable",
    "502",
    "503",
    "504",
)


def _is_transient_llm_error(exc: BaseException) -> bool:
    """Чи варто повторити запит (мережа/таймаут), а не падати одразу."""
    try:
        import httpx
    except ImportError:
        httpx = None  # type: ignore[assignment]

    if httpx is not None and isinstance(
        exc,
        (
            httpx.ConnectError,
            httpx.TimeoutException,
            httpx.RemoteProtocolError,
            httpx.ReadError,
            httpx.WriteError,
            httpx.PoolTimeout,
            httpx.NetworkError,
        ),
    ):
        return True

    type_name = type(exc).__name__
    if type_name in {"APIConnectionError", "APITimeoutError", "InternalServerError"}:
        return True

    msg = str(exc).lower()
    return any(marker in msg for marker in _TRANSIENT_ERROR_MARKERS)


def _format_llm_error(exc: Exception) -> str:
    detail = str(exc).strip() or type(exc).__name__
    if _is_transient_llm_error(exc):
        return (
            f"LLM тимчасово недоступна після {settings.llm_retry_max_attempts} спроб: {detail}. "
            "Перевірте, що LM Studio/Ollama запущено і мережа (Tailscale) стабільна."
        )
    return f"LLM unavailable: {detail}. Перевірте LLM_BASE_URL та LLM_MODEL у .env."


async def _close_openai_client(client: Any) -> None:
    close = getattr(client, "close", None)
    if close is None:
        return
    try:
        result = close()
        if asyncio.iscoroutine(result):
            await result
    except Exception:
        pass


async def _sleep_cancellable(sid: str, seconds: float) -> None:
    elapsed = 0.0
    while elapsed < seconds:
        if cancel_flags.is_cancelled(sid):
            raise _CancelledByUser()
        step = min(_CANCEL_POLL_SECONDS, seconds - elapsed)
        await asyncio.sleep(step)
        elapsed += step


async def _llm_completion_with_retry(
    sid: str,
    *,
    model: str,
    messages: list[dict],
    tools: list | None,
    max_tokens: int,
    sampling: dict[str, float] | None = None,
    on_retry: Callable[..., Awaitable[None]] | None = None,
    disable_thinking: bool = False,
) -> Any:
    """Виклик LLM із повторними спробами при тимчасових мережевих збоях."""
    attempts = max(1, settings.llm_retry_max_attempts)
    delay = max(0.0, settings.llm_retry_base_delay_seconds)
    max_delay = max(delay, settings.llm_retry_max_delay_seconds)
    last_exc: Exception | None = None

    for attempt in range(1, attempts + 1):
        if cancel_flags.is_cancelled(sid):
            raise _CancelledByUser()

        client = create_openai_client()
        try:
            return await _await_cancellable(
                sid,
                _complete(
                    client,
                    model=model,
                    messages=messages,
                    tools=tools,
                    max_tokens=max_tokens,
                    sampling=sampling,
                    disable_thinking=disable_thinking,
                ),
            )
        except _CancelledByUser:
            raise
        except Exception as exc:
            last_exc = exc
            if not _is_transient_llm_error(exc) or attempt >= attempts:
                raise
            log_event(
                "llm_retry",
                session_id=sid,
                attempt=attempt,
                max_attempts=attempts,
                error=str(exc),
                delay_seconds=delay,
            )
            if on_retry is not None:
                await on_retry(
                    attempt=attempt,
                    max_attempts=attempts,
                    error=str(exc),
                    delay_seconds=delay,
                )
            if delay > 0:
                await _sleep_cancellable(sid, delay)
            delay = min(delay * 2, max_delay) if delay > 0 else delay
        finally:
            await _close_openai_client(client)

    if last_exc is not None:
        raise last_exc
    raise RuntimeError("LLM retry loop finished without result")


def _tests_command(suite: str, cwd: str) -> str:
    import os

    if suite == "pytest" or (suite == "auto" and os.path.exists(os.path.join(cwd, "pytest.ini"))):
        return "pytest -q"
    if suite == "npm" or (suite == "auto" and os.path.exists(os.path.join(cwd, "package.json"))):
        return "npm test"
    return "pytest -q"


async def _execute_tool_inner(
    host,
    tool_name: str,
    args: dict[str, Any],
    *,
    worktree_cwd: str | None = None,
    client_id: str = "default",
    terminal_id: str | None = None,
    session_id: str | None = None,
) -> str:
    from pathlib import Path

    from app.sandbox.processes import SERVER_TOOLS, execute_server_tool
    from app.sandbox.runner import run_command, run_script, run_tests
    from app.terminal.agent_exec import echo_to_terminal, run_in_terminal
    from app.workspace.files import execute_workspace_tool

    if tool_name in ORCHESTRATION_TOOLS:
        return await execute_orchestration_tool(
            host,
            tool_name,
            args,
            client_id=client_id,
            terminal_id=terminal_id,
            session_id=session_id,
        )

    workspace_tools = {
        "list_files",
        "read_file",
        "read_file_range",
        "patch_file",
        "write_file",
        "delete_file",
        "search_code",
        "get_diff",
    }
    if tool_name in workspace_tools:
        root = Path(worktree_cwd or settings.hiveade_workspace)
        filtered_args = filter_tool_args(tool_name, args)
        return execute_workspace_tool(root, tool_name, filtered_args)

    # Фонові dev-сервери: запуск/зупинка/логи довгоживучих процесів,
    # порти яких опубліковано назовні (docker-compose 7500-7509).
    if tool_name in SERVER_TOOLS:
        result_text = await asyncio.to_thread(execute_server_tool, tool_name, args)
        return sanitize_sandbox_output(result_text)

    # Скрипт виконується у фоновому sandbox (не в PTY): код довільної довжини,
    # а результат повертається в чат як JSON {exit_code, stdout, stderr}.
    # Команда та вивід дублюються у видимий термінал (echo_to_terminal).
    if tool_name == "run_script":
        cwd = worktree_cwd or settings.hiveade_workspace
        language = args.get("language", "python")
        code = args.get("code", "")
        result = run_script(
            language,
            code,
            cwd,
            timeout=min(int(args.get("timeout", 60)), 120),
        )
        await echo_to_terminal(
            terminal_id, f"run_script ({language})", result, label="script", body=code
        )
        return sanitize_sandbox_output(result.to_text())

    exec_tools = {"run_command", "run_tests", "git_push", "git_merge"}
    if tool_name in exec_tools:
        cwd = worktree_cwd or settings.hiveade_workspace
        if tool_name == "run_command":
            cmd = args.get("cmd", "")
            timeout = min(int(args.get("timeout", 60)), 120)
        elif tool_name == "run_tests":
            cmd = _tests_command(args.get("suite", "auto"), cwd)
            timeout = 120
        elif tool_name == "git_push":
            cmd = "git push"
            timeout = 60
        else:  # git_merge
            cmd = f"git merge {args.get('branch', 'main')}"
            timeout = 60

        # Команда йде у видимий PTY-термінал вкладки; якщо терміналу немає —
        # фоновий sandbox runner (поточна поведінка).
        if worktree_cwd is None:
            term_result = await run_in_terminal(cmd, terminal_id, timeout=timeout)
            if term_result is not None:
                return sanitize_sandbox_output(term_result.to_text())

        if tool_name == "run_tests":
            result = run_tests(args.get("suite", "auto"), cwd)
        else:
            result = run_command(cmd, cwd, timeout=timeout)
        # Sandbox-виконання (worktree або відсутній PTY у momentі run_in_terminal)
        # дублюється в термінал як інформаційний вивід.
        label = "worktree" if worktree_cwd else "sandbox"
        await echo_to_terminal(terminal_id, cmd, result, label=label)
        return sanitize_sandbox_output(result.to_text())

    from app.qa.browser_tools import (
        BROWSER_TOOLS,
        async_run_in_browser_thread,
        execute_browser_tool_in_context,
    )
    from app.qa.explore_context import get_exploration_id

    if tool_name in BROWSER_TOOLS:
        return await async_run_in_browser_thread(
            execute_browser_tool_in_context,
            get_exploration_id(),
            tool_name,
            args,
        )

    filtered_args = filter_tool_args(tool_name, args)
    result = await host.call_tool(tool_name, filtered_args)
    if tool_name == "rename_note" and result.startswith("renamed "):
        import re

        from app.skills.store import skill_store

        m = re.match(r"renamed\s+(\S+)\s+->\s+(\S+)", result)
        if m:
            old_id = m.group(1)
            new_id = m.group(2)
            if not old_id.endswith(".md"):
                old_id = f"{old_id}.md"
            if not new_id.endswith(".md"):
                new_id = f"{new_id}.md"
            skill_store.rename_note_id(old_id, new_id)
    return result


async def _execute_tool(
    host,
    tool_name: str,
    args: dict[str, Any],
    *,
    worktree_cwd: str | None = None,
    client_id: str = "default",
    terminal_id: str | None = None,
    session_id: str | None = None,
    research_mode: bool = False,
    interactive_mode: bool = False,
) -> str:
    if research_mode:
        from app.pipeline.research.middleware.executor import execute_research_tool

        return await execute_research_tool(
            _execute_tool_inner,
            tool_name,
            args,
            host=host,
            worktree_cwd=worktree_cwd,
            client_id=client_id,
            terminal_id=terminal_id,
            session_id=session_id,
        )
    if interactive_mode:
        from app.agents.interactive_middleware import execute_interactive_tool

        return await execute_interactive_tool(
            _execute_tool_inner,
            tool_name,
            args,
            host=host,
            worktree_cwd=worktree_cwd,
            client_id=client_id,
            terminal_id=terminal_id,
            session_id=session_id,
        )
    return await _execute_tool_inner(
        host,
        tool_name,
        args,
        worktree_cwd=worktree_cwd,
        client_id=client_id,
        terminal_id=terminal_id,
        session_id=session_id,
    )


async def run_agent_loop(
    *,
    host,
    role: AgentRole | str,
    message: str,
    session_id: str | None = None,
    client_id: str = "default",
    hitl_action_id: str | None = None,
    use_tools: bool = True,
    resume_state: dict[str, Any] | None = None,
    worktree_cwd: str | None = None,
    terminal_id: str | None = None,
    images: list[str] | None = None,
    on_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    language_mode: str = "final",
    language_source: str | None = None,
    persist_messages: bool = True,
    allowed_tools_override: frozenset[str] | None = None,
    allow_reasoning: bool = False,
    max_iterations_override: int | None = None,
    max_tokens_override: int | None = None,
    research_mode: bool = False,
    interactive_mode: bool | None = None,
    synthesis_prompt_override: str | None = None,
) -> AgentRunResult:
    """language_mode: "final" — відповідь іде користувачу (завжди українською);
    "intermediate" — проміжна фаза пайплайна, матеріал формується англійською."""
    profile = get_profile(role)
    rname = role_name(role)
    sid = session_store.ensure_session(session_id, client_id, rname)
    model = profile.resolve_model(settings)

    if interactive_mode is None:
        interactive_mode = persist_messages and not research_mode

    chat_mode = ChatMode.FAST
    if interactive_mode and not resume_state:
        chat_mode = classify_intent(message)
        if not allow_reasoning:
            allow_reasoning = allow_reasoning_for_mode(chat_mode)
    llm_sampling = sampling_for_mode(chat_mode) if interactive_mode else None
    max_tokens = max_tokens_override or settings.max_tokens_per_turn

    ok_budget, budget_reason = token_budget.allow(sid, max_tokens)
    if not ok_budget:
        return AgentRunResult(reply=f"[blocked: {budget_reason}]", session_id=sid)

    stored_images: list[StoredImage] = []
    if images and not resume_state:
        try:
            stored_images = validate_and_store(images, sid)
        except ImageValidationError as exc:
            return AgentRunResult(reply=f"[blocked: {exc}]", session_id=sid)

    user_text = wrap_user_data(message)
    # Input shield — лише для тексту; зображення валідуються окремо (магічні байти).
    user_content: Any = user_text
    if stored_images:
        user_content = [{"type": "text", "text": user_text}] + [
            image_part(s.data_url) for s in stored_images
        ]

    if not resume_state and persist_messages:
        session_store.append_message(
            sid, "user", message, attachments=[s.filename for s in stored_images]
        )

    allowed = allowed_tools_override or profile.allowed_tools

    def _can_use_tool(name: str) -> bool:
        return name in allowed

    openai_tools = (
        merge_openai_tools(host.openai_tools(set(allowed - ORCHESTRATION_TOOLS)), allowed)
        if use_tools
        else []
    )
    if max_iterations_override is not None:
        max_iterations = max_iterations_override
    elif research_mode:
        if role_name(role) == "chief_editor":
            max_iterations = settings.deep_research_planning_max_tool_rounds
        else:
            max_iterations = settings.deep_research_max_tool_rounds
    else:
        max_iterations = settings.max_agent_iterations

    lang_primary = language_source or message
    lang_fallback: str | None = None
    if not language_source and persist_messages:
        first_user = session_store.get_first_user_message(sid)
        if first_user:
            lang_fallback = str(first_user.get("content") or "")

    lang_rule = (
        working_language_directive()
        if language_mode == "intermediate"
        else final_language_directive(lang_primary, fallback=lang_fallback)
    )
    mode_suffix = system_suffix_for_mode(chat_mode, message) if interactive_mode else ""
    if resume_state and resume_state.get("messages"):
        messages: list[dict[str, Any]] = resume_state["messages"]
        tools_used: list[str] = list(resume_state.get("tools_used", []))
        pending_tool = resume_state.get("pending_tool")
    elif persist_messages:
        history = _anchored_session_history(sid, settings.agent_history_messages)
        past = [
            h for h in (history[:-1] if history else []) if h["role"] in ("user", "assistant")
        ]
        # Бюджет image parts в історії: поточне повідомлення вже використовує слот.
        image_budget = max(
            0, settings.image_history_messages - (1 if stored_images else 0)
        )
        with_images = [i for i, h in enumerate(past) if h.get("attachments")]
        embed_indices = set(with_images[-image_budget:]) if image_budget else set()
        summary_block = summary_block_for_session(sid, settings.agent_history_messages) if interactive_mode else ""
        system_bits = [profile.system_prompt, lang_rule]
        if summary_block:
            system_bits.append(summary_block)
        if mode_suffix:
            system_bits.append(mode_suffix)
        messages = [
            {
                "role": "system",
                "content": "\n\n".join(system_bits),
            }
        ]
        for i, h in enumerate(past):
            messages.append(
                {
                    "role": h["role"],
                    "content": _history_content(
                        h, embed_images=i in embed_indices, session_id=sid
                    ),
                }
            )
        messages.append({"role": "user", "content": user_content})
        tools_used = []
        pending_tool = None
    else:
        # Ізольований виклик (research pipeline): лише system + поточний prompt
        messages = [
            {
                "role": "system",
                "content": "\n\n".join(
                    bit for bit in [profile.system_prompt, lang_rule, mode_suffix] if bit
                ),
            },
            {"role": "user", "content": user_content},
        ]
        tools_used = []
        pending_tool = None

    if hitl_action_id and pending_tool is None:
        hitl_item = hitl_registry.get(hitl_action_id)
        if hitl_item and hitl_item.resume:
            resume = hitl_item.resume
            messages = resume.get("messages", messages)
            tools_used = list(resume.get("tools_used", []))
            pending_tool = resume.get("pending_tool")

    reply = ""
    skill_tracker = SkillTracker(session_id=sid, role=rname)
    if messages:
        extra_blocks: list[str] = []
        if settings.skills_enabled:
            skills_block = skill_tracker.proactive_context_for_user(message)
            if skills_block:
                extra_blocks.append(skills_block)
        if (
            not resume_state
            and profile.can_use_tool("search_notes")
            and settings.memory_context_notes > 0
        ):
            memory_block = await fetch_memory_context(
                host,
                message,
                exclude_skills=True,
                session_id=sid,
            )
            if memory_block:
                extra_blocks.append(memory_block)
        if extra_blocks:
            messages[0] = {
                **messages[0],
                "content": f"{messages[0].get('content', '')}\n\n" + "\n\n".join(extra_blocks),
            }
    tools_enabled = bool(openai_tools)
    disable_thinking = False
    if interactive_mode or research_mode:
        from app.llm.thinking import should_disable_thinking

        disable_thinking = should_disable_thinking(
            tools=openai_tools if tools_enabled else None,
            research_mode=research_mode,
            interactive=interactive_mode,
        )
    last_completion = None
    fallback_attempted = False
    cancelled = False

    async def emit(event_type: str, **data: Any) -> None:
        if on_event:
            await on_event({"type": event_type, **data})

    async def emit_llm_retry(**data: Any) -> None:
        await emit("status", state="llm_retry", **data)

    async def emit_agent_status(iteration: int, *, state: str = "thinking") -> None:
        payload: dict[str, Any] = {
            "state": state,
            "iteration": iteration,
            "max_steps": max_iterations,
            "chat_mode": "research" if research_mode else chat_mode.value,
        }
        if research_mode:
            from app.pipeline.research.middleware.context import research_context
            from app.pipeline.research.state_machine import research_sm

            mw = research_context()
            if mw:
                run = research_sm.get(mw.pipeline_id)
                if run:
                    payload["pipeline_phase"] = run.phase.value
            payload["research_role"] = rname
        await emit("status", **payload)

    async def apply_skills(tool_name: str, args: dict[str, Any], tool_result: str) -> str:
        """Самонавчання: хінт зі схожого скіла в tool-result; якщо одна й та
        сама помилка повторюється N разів — авто веб-пошук рішення."""
        outcome = skill_tracker.observe(tool_name, args, tool_result)
        if outcome.hint:
            tool_result = f"{tool_result}\n\n{outcome.hint}"
        if outcome.web_query and profile.can_use_tool("web_search"):
            try:
                results = await host.call_tool(
                    "web_search", {"query": outcome.web_query, "category": "it"}
                )
                tools_used.append("web_search")
                log_event("auto_web_search", session_id=sid, query=outcome.web_query)
                await emit(
                    "tool_done",
                    tool="web_search",
                    args={"query": outcome.web_query, "auto": True},
                    result=results[:6000],
                )
                tool_result = (
                    f"{tool_result}\n\n[auto-web-search] Ця помилка повторюється вже "
                    f"{settings.skills_web_search_after}+ разів без виправлення. "
                    f"Результати пошуку рішення в інтернеті "
                    f"(query: {outcome.web_query}):\n{results[:3000]}\n"
                    "Використай ці результати (за потреби — fetch_url для деталей), "
                    "щоб виправити помилку іншим способом."
                )
            except Exception as exc:
                log_event("auto_web_search_failed", session_id=sid, error=str(exc))
        if tool_name == "start_server" and analyze_tool_result(tool_name, tool_result).is_error:
            tool_result = (
                f"{tool_result}\n\n[system: start_server НЕ вдався — заборонено писати "
                "«готовий/запущений» або давати localhost URL без успішного JSON з полем "
                "url. Спробуй list_servers, get_server_logs, перевір cwd і порт, потім "
                "повтори start_server.]"
            )
        return tool_result

    if pending_tool and hitl_action_id and hitl_registry.is_allowed(hitl_action_id):
        tc = pending_tool
        tool_name = tc["name"]
        args = tc.get("args", {})
        tool_call_id = tc["id"]
        if _can_use_tool(tool_name):
            preflight = skill_tracker.preflight_before_exec(tool_name, args, message)
            if preflight:
                tool_result = preflight
            else:
                tool_result = await _execute_tool(
                        host,
                        tool_name,
                        args,
                        worktree_cwd=worktree_cwd,
                        client_id=client_id,
                        terminal_id=terminal_id,
                        session_id=sid if persist_messages else None,
                        research_mode=research_mode,
                        interactive_mode=interactive_mode,
                    )
            tool_result = await apply_skills(tool_name, args, tool_result)
            tools_used.append(tool_name)
            if tool_name == "run_project_checks":
                await emit("test_result", tool=tool_name, result=tool_result[:6000])
            await emit("tool_done", tool=tool_name, args=args, result=tool_result[:6000])
            if persist_messages:
                _persist_tool_message(sid, tool_name, args, tool_result)
        else:
            tool_result = f"Tool '{tool_name}' not allowed for role {profile.role}"
        messages.append(
            {
                "role": "tool",
                "tool_call_id": tool_call_id,
                "content": tool_result,
            }
        )
        pending_tool = None
        log_event("hitl_resumed", session_id=sid, tool=tool_name)

    iterations_used = 0
    exhausted_batch = False
    for iteration in range(max_iterations):
        iterations_used = iteration + 1
        bypass_cancel = bool(research_context() and research_context().allow_during_cancel)
        if not bypass_cancel and (cancel_flags.is_cancelled(sid) or pipeline_cancel_requested()):
            if pipeline_cancel_requested() and not cancel_flags.is_cancelled(sid):
                cancel_flags.request_cancel(sid)
            cancelled = True
            break
        await emit_agent_status(iteration + 1)
        try:
            turn_max_tokens = (
                min(max_tokens, settings.max_tokens_tool_turn) if tools_enabled else max_tokens
            )
            completion = await _llm_completion_with_retry(
                sid,
                model=model,
                messages=messages,
                tools=openai_tools if tools_enabled else None,
                max_tokens=turn_max_tokens,
                sampling=llm_sampling,
                on_retry=emit_llm_retry,
                disable_thinking=disable_thinking,
            )
            token_budget.record_usage(sid, _usage_tokens(completion, turn_max_tokens))
            token_budget.record_success(sid)
        except _CancelledByUser:
            cancelled = True
            break
        except Exception as exc:
            token_budget.record_failure(sid)
            reply = _format_llm_error(exc)
            log_event("llm_error", session_id=sid, error=str(exc))
            break

        last_completion = completion
        message_obj, parse_error = extract_message(completion)
        if message_obj is None:
            if tools_enabled:
                tools_enabled = False
                continue
            reply = parse_error or "LLM returned an invalid response."
            break

        tool_calls = message_obj.tool_calls or []
        from app.llm.thinking import strip_thinking_artifacts

        text = strip_thinking_artifacts(extract_text_content(message_obj))
        if text and interactive_mode:
            thinking, visible = split_thinking_content(text)
            if thinking:
                await emit("thinking", content=thinking)
            if visible and not tool_calls:
                text = visible
            plan_source = visible if visible else text
            if plan_source:
                from app.chat.plan_parser import parse_task_plan

                plan_data = parse_task_plan(plan_source)
                if plan_data.get("items"):
                    await emit("plan_update", plan=plan_data)

        if text and not tool_calls and detect_reasoning_loop(text):
            log_event("reasoning_loop_detected", session_id=sid, chars=len(text))
            messages.append({"role": "assistant", "content": message_obj.content})
            messages.append({"role": "user", "content": REASONING_LOOP_NUDGE})
            continue

        if not tool_calls:
            if text:
                reply = text
                await emit("token", content=text)
                break
            if tools_enabled:
                tools_enabled = False
                continue
            if not fallback_attempted and not allow_reasoning:
                fallback_attempted = True
                fallback_user: Any = user_text + _DIRECT_ANSWER_SUFFIX
                if stored_images:
                    fallback_user = [
                        {"type": "text", "text": user_text + _DIRECT_ANSWER_SUFFIX}
                    ] + [image_part(s.data_url) for s in stored_images]
                fallback_messages = [
                    {
                        "role": "system",
                        "content": (
                            f"{profile.system_prompt}\n"
                            + (
                                working_language_directive()
                                if language_mode == "intermediate"
                                else final_language_directive(lang_primary, fallback=lang_fallback)
                            )
                            + " Відповідай коротко, без internal reasoning."
                        ),
                    },
                    {"role": "user", "content": fallback_user},
                ]
                try:
                    fb = await _llm_completion_with_retry(
                        sid,
                        model=model,
                        messages=fallback_messages,
                        tools=None,
                        max_tokens=max_tokens,
                        on_retry=emit_llm_retry,
                        disable_thinking=disable_thinking,
                    )
                    token_budget.record_usage(sid, _usage_tokens(fb, max_tokens))
                    last_completion = fb
                    fb_msg, _ = extract_message(fb)
                    if fb_msg:
                        fb_text = strip_thinking_artifacts(extract_text_content(fb_msg))
                        if fb_text:
                            reply = fb_text
                            break
                except _CancelledByUser:
                    cancelled = True
                    break
                except Exception:
                    pass
            reply = empty_content_hint(completion) if last_completion else (
                parse_error or "LLM returned empty content."
            )
            break

        messages.append(
            {
                "role": "assistant",
                "content": message_obj.content,
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    }
                    for tc in tool_calls
                ],
            }
        )

        async def _run_tool_call(tc: Any) -> tuple[Any, str, dict[str, Any], str] | None:
            if cancel_flags.is_cancelled(sid):
                return None
            tool_name = tc.function.name
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            await emit("tool_start", tool=tool_name, args=args)

            if not _can_use_tool(tool_name):
                tool_result = f"Tool '{tool_name}' not allowed for role {profile.role}"
                await emit("tool_done", tool=tool_name, args=args, result=tool_result)
            else:
                preflight = skill_tracker.preflight_before_exec(tool_name, args, message)
                if preflight:
                    tool_result = preflight
                else:
                    try:
                        tool_result = await _await_cancellable(
                            sid,
                            _execute_tool(
                                host,
                                tool_name,
                                args,
                                worktree_cwd=worktree_cwd,
                                client_id=client_id,
                                terminal_id=terminal_id,
                                session_id=sid if persist_messages else None,
                                research_mode=research_mode,
                                interactive_mode=interactive_mode,
                            ),
                        )
                    except _CancelledByUser:
                        raise
                    except Exception as exc:
                        log_event(
                            "tool_error",
                            session_id=sid,
                            tool=tool_name,
                            error=str(exc),
                        )
                        tool_result = f"ERROR: {tool_name} failed: {exc}"
                tool_result = await apply_skills(tool_name, args, tool_result)
                tools_used.append(tool_name)
                await emit("tool_done", tool=tool_name, args=args, result=tool_result[:6000])
                if persist_messages:
                    _persist_tool_message(sid, tool_name, args, tool_result)
            return tc, tool_name, args, tool_result

        try:
            if interactive_mode and len(tool_calls) > 1:
                gathered = await asyncio.gather(
                    *[_run_tool_call(tc) for tc in tool_calls],
                    return_exceptions=True,
                )
                for item in gathered:
                    if isinstance(item, _CancelledByUser):
                        cancelled = True
                        break
                    if isinstance(item, Exception):
                        log_event("tool_parallel_error", session_id=sid, error=str(item))
                        continue
                    if item is None:
                        cancelled = True
                        break
                    tc, _tool_name, _args, tool_result = item
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "tool": _tool_name,
                            "name": _tool_name,
                            "content": tool_result,
                        }
                    )
            else:
                for tc in tool_calls:
                    item = await _run_tool_call(tc)
                    if item is None:
                        cancelled = True
                        break
                    tc, _tool_name, _args, tool_result = item
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "tool": _tool_name,
                            "name": _tool_name,
                            "content": tool_result,
                        }
                    )
        except _CancelledByUser:
            cancelled = True
        if cancelled:
            break
        if (
            research_mode
            and rname == "guide"
            and tools_enabled
            and settings.deep_research_guide_max_tool_rounds > 0
            and len(tools_used) >= settings.deep_research_guide_max_tool_rounds
        ):
            tools_enabled = False
            openai_tools = []
            messages.append({"role": "user", "content": GUIDE_TOOL_CAP_NUDGE})
    else:
        exhausted_batch = True
        if not reply and tools_used:
            await emit("status", state="summarizing", iteration=max_iterations)
            reply = await _synthesize_final_reply(
                sid,
                model=model,
                messages=messages,
                tools_used=tools_used,
                lang_rule=lang_rule,
                max_tokens=max_tokens,
                disable_thinking=disable_thinking,
                on_retry=emit_llm_retry,
                synthesis_prompt=synthesis_prompt_override,
            )
            if reply:
                await emit("token", content=reply)
        reply = reply or "Max agent iterations reached."

    if cancelled:
        if not pipeline_cancel_requested() and not (
            research_context() and research_context().allow_during_cancel
        ):
            cancel_flags.clear(sid)
        reply = "[зупинено користувачем]"
        log_event("agent_cancelled", session_id=sid, role=rname)
        return AgentRunResult(
            reply=reply,
            tools_used=tools_used,
            session_id=sid,
            iterations_used=iterations_used,
            exhausted_batch=exhausted_batch,
        )

    if not reply and last_completion:
        reply = empty_content_hint(last_completion)

    ok, reason = validate_text_output(reply)
    if not ok:
        reply = f"[output blocked: {reason}]"

    if reply and persist_messages:
        session_store.append_message(sid, "assistant", reply)

    # Генерація скілів із пар error→fix (чекаємо завершення перед відповіддю)
    await skill_tracker.finalize_async(on_event=emit if on_event else None)

    log_event(
        "agent_complete",
        session_id=sid,
        role=rname,
        tools_used=tools_used,
    )

    if not cancelled and not pipeline_cancel_requested():
        cancel_flags.clear(sid)

    return AgentRunResult(
        reply=reply,
        tools_used=tools_used,
        session_id=sid,
        iterations_used=iterations_used,
        exhausted_batch=exhausted_batch,
        loop_messages=list(messages),
    )
