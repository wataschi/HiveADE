"""AI-driven site exploration via agent loop + browser tools."""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from app.agents.loop import run_agent_loop
from app.config import settings
from app.qa import store
from app.qa.browser_tools import (
    BROWSER_TOOLS,
    ExplorationSessionManager,
    async_run_in_browser_thread,
    exploration_has_flow_actions,
)
from app.qa.events import qa_events
from app.qa.explore_context import reset_exploration_id, set_exploration_id

log = logging.getLogger("hiveade.qa.browser_agent")

QA_EXPLORER_TOOLS = BROWSER_TOOLS


def _build_explore_message(exp: dict[str, Any]) -> str:
    payload = {
        "exploration_id": exp["id"],
        "base_url": exp["base_url"],
        "intent": exp.get("intent") or "smoke test",
        "environment": exp.get("environment"),
        "workflow": [
            "1. browser_navigate на base_url",
            "2. browser_page_info + browser_accessibility_tree для орієнтації",
            "3. Пройди intent: navigate / click / fill / assert_visible",
            "4. Після кожної нової сторінки — browser_discover_elements",
            "5. Login wall → browser_needs_credentials (не проси пароль у тексті)",
            "6. Bot protection (Cloudflare, «Just a moment») — НЕ завершуй explore; повідом про блокування",
            "7. Заверши browser_finish_exploration з summary українською",
        ],
    }
    return json.dumps(payload, ensure_ascii=False)


async def run_ai_exploration(exploration_id: str, host: Any) -> dict[str, Any]:
    """LLM-driven explore: tool loop until finish or needs_credentials."""
    exp = store.get_exploration(exploration_id)
    if not exp:
        raise ValueError("exploration not found")
    proj = store.get_project(exp["project_id"])
    if not proj:
        raise ValueError("project not found")

    viewport = (proj.get("config") or {}).get("viewport") or {"width": 1280, "height": 720}
    if exp["state"] != "exploring":
        store.update_exploration(exploration_id, state="exploring")
    qa_events.publish_sync(
        {
            "type": "exploration_started",
            "exploration_id": exploration_id,
            "project_id": exp["project_id"],
            "summary": exp.get("intent") or "старт",
        }
    )

    ctx_token = set_exploration_id(exploration_id)
    sess = ExplorationSessionManager.get(exploration_id)
    if not sess or not sess.browser:
        store.append_exploration_log(
            exploration_id,
            {"action": "status", "detail": "Запуск Chromium…"},
        )
        qa_events.publish_sync(
            {
                "type": "exploration_action",
                "exploration_id": exploration_id,
                "project_id": exp["project_id"],
                "action": "status",
                "detail": {"action": "status", "detail": "Запуск Chromium…"},
                "summary": "Запуск Chromium…",
            }
        )
        try:
            sess = await async_run_in_browser_thread(
                ExplorationSessionManager.open,
                exploration_id,
                exp["base_url"],
                viewport,
            )
        except Exception as exc:
            log.exception("browser launch failed: %s", exc)
            store.update_exploration(
                exploration_id,
                state="failed",
                error_message=f"Не вдалося запустити браузер: {exc}",
            )
            qa_events.publish_sync(
                {
                    "type": "exploration_failed",
                    "exploration_id": exploration_id,
                    "project_id": exp["project_id"],
                    "error": str(exc),
                    "summary": str(exc),
                }
            )
            reset_exploration_id(ctx_token)
            raise
        store.append_exploration_log(
            exploration_id,
            {"action": "status", "detail": "Браузер готовий"},
        )
        for page in exp.get("pages_visited") or []:
            url = page.get("url")
            if url:
                sess._seen_page_urls.add(url)
        if exp.get("pages_visited") and not sess.pages_visited:
            sess.pages_visited = list(exp["pages_visited"])
        if exp.get("elements") and not sess.elements:
            sess.elements = list(exp["elements"])
            sess._element_counter = len(sess.elements)
        if exp.get("screenshots") and not sess.screenshots:
            sess.screenshots = list(exp["screenshots"])
        if exp.get("exploration_log") and not sess.exploration_log:
            sess.exploration_log = list(exp["exploration_log"])

    store.append_exploration_log(
        exploration_id,
        {"action": "status", "detail": "Запит до LLM (qa-explorer)…"},
    )
    qa_events.publish_sync(
        {
            "type": "exploration_action",
            "exploration_id": exploration_id,
            "project_id": exp["project_id"],
            "action": "status",
            "detail": {"action": "status", "detail": "Запит до LLM (qa-explorer)…"},
            "summary": "Запит до LLM (qa-explorer)…",
        }
    )

    try:
        async def on_event(event: dict[str, Any]) -> None:
            if event.get("type") != "tool_done":
                return
            tool = str(event.get("tool") or "")
            if not tool.startswith("browser_"):
                return
            args = event.get("args") or {}
            result: Any = None
            raw = event.get("result")
            if raw is not None:
                if isinstance(raw, str):
                    try:
                        result = json.loads(raw)
                    except json.JSONDecodeError:
                        result = {"raw": raw[:4000]}
                else:
                    result = raw
            qa_events.publish_sync(
                {
                    "type": "exploration_tool",
                    "exploration_id": exploration_id,
                    "project_id": exp["project_id"],
                    "tool": tool,
                    "args": args,
                    "result": result,
                }
            )

        try:
            result = await run_agent_loop(
                host=host,
                role="qa-explorer",
                message=_build_explore_message(exp),
                client_id=f"qa-explore-{exploration_id[:8]}",
                use_tools=True,
                persist_messages=False,
                allowed_tools_override=QA_EXPLORER_TOOLS,
                max_iterations_override=settings.qa_explore_max_iterations,
                language_mode="intermediate",
                on_event=on_event,
            )
            log.info(
                "AI explore %s done: iterations=%s tools=%s",
                exploration_id[:8],
                result.iterations_used,
                result.tools_used[:12],
            )
        except Exception as exc:
            log.exception("AI explore loop failed: %s", exc)
            store.update_exploration(
                exploration_id,
                state="failed",
                error_message=str(exc),
                pages_visited=sess.pages_visited,
                elements=sess.elements,
                screenshots=sess.screenshots,
                exploration_log=sess.exploration_log,
            )
            qa_events.publish_sync(
                {
                    "type": "exploration_failed",
                    "exploration_id": exploration_id,
                    "project_id": exp["project_id"],
                    "error": str(exc),
                    "summary": str(exc),
                }
            )
            return store.get_exploration(exploration_id)  # type: ignore[return-value]

        if sess.needs_credentials:
            store.update_exploration(
                exploration_id,
                state="needs_credentials",
                auth_state="anonymous",
                pages_visited=sess.pages_visited,
                elements=sess.elements,
                screenshots=sess.screenshots,
                exploration_log=sess.exploration_log,
            )
            qa_events.publish_sync(
                {
                    "type": "needs_credentials",
                    "exploration_id": exploration_id,
                    "project_id": exp["project_id"],
                }
            )
            return store.get_exploration(exploration_id)  # type: ignore[return-value]

        if not sess.finished and not exploration_has_flow_actions(sess.exploration_log):
            hint = (result.reply or "")[:500]
            ctx_hint = ""
            if result.tools_used and not sess.pages_visited:
                ctx_hint = (
                    " Browser tools викликались, але сторінки не відкривались — "
                    "перевірте, що orchestrator перезапущено після оновлення."
                )
            store.update_exploration(
                exploration_id,
                state="failed",
                error_message=(
                    "AI explore не завершив flow: потрібно ≥2 дії (navigate/click/fill) "
                    f"і browser_finish_exploration.{ctx_hint} LLM: {hint}"
                ),
                pages_visited=sess.pages_visited,
                elements=sess.elements,
                screenshots=sess.screenshots,
                exploration_log=sess.exploration_log,
            )
            qa_events.publish_sync(
                {
                    "type": "exploration_failed",
                    "exploration_id": exploration_id,
                    "project_id": exp["project_id"],
                    "error": "incomplete flow",
                    "summary": "AI не завершив flow",
                }
            )
            return store.get_exploration(exploration_id)  # type: ignore[return-value]

        from app.qa.bot_protection import exploration_blocked_reason, user_facing_bot_message

        blocked = exploration_blocked_reason(
            {
                "pages_visited": sess.pages_visited,
                "elements": sess.elements,
            }
        )
        if blocked:
            msg = user_facing_bot_message(blocked)
            store.update_exploration(
                exploration_id,
                state="failed",
                error_message=msg,
                pages_visited=sess.pages_visited,
                elements=sess.elements,
                screenshots=sess.screenshots,
                exploration_log=sess.exploration_log,
            )
            qa_events.publish_sync(
                {
                    "type": "exploration_failed",
                    "exploration_id": exploration_id,
                    "project_id": exp["project_id"],
                    "error": blocked,
                    "summary": blocked,
                }
            )
            return store.get_exploration(exploration_id)  # type: ignore[return-value]

        auth_state = "anonymous"
        if any(e.get("action") == "fill" for e in sess.exploration_log):
            auth_state = "authenticated"

        store.update_exploration(
            exploration_id,
            state="completed",
            auth_state=auth_state,
            pages_visited=sess.pages_visited,
            elements=sess.elements,
            screenshots=sess.screenshots,
            exploration_log=sess.exploration_log,
        )
        qa_events.publish_sync(
            {
                "type": "exploration_done",
                "exploration_id": exploration_id,
                "project_id": exp["project_id"],
                "elements_count": len(sess.elements),
                "pages_count": len(sess.pages_visited),
            }
        )
        return store.get_exploration(exploration_id)  # type: ignore[return-value]
    finally:
        await async_run_in_browser_thread(ExplorationSessionManager.close, exploration_id)
        reset_exploration_id(ctx_token)


def run_ai_exploration_sync(exploration_id: str, host: Any) -> dict[str, Any]:
    """Run async AI explore from a worker thread."""
    loop = asyncio.new_event_loop()
    try:
        asyncio.set_event_loop(loop)
        return loop.run_until_complete(run_ai_exploration(exploration_id, host))
    finally:
        loop.close()
        asyncio.set_event_loop(None)
