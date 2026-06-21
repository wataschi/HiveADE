"""Live site exploration for grounded test case generation."""
from __future__ import annotations

import logging
from typing import Any

from app.qa import store
from app.qa.browser import QABrowserSession
from app.qa.credentials import get_auth_credentials
from app.qa.events import qa_events

log = logging.getLogger("hiveade.qa.explorer")


def run_exploration(exploration_id: str, host: Any | None = None) -> dict[str, Any]:
    """Explore site: AI agent loop when host available, else mechanical snapshot."""
    if host is not None:
        from app.qa.browser_agent import run_ai_exploration_sync

        return run_ai_exploration_sync(exploration_id, host)
    log.info("exploration %s: no MCP host — mechanical snapshot", exploration_id[:8])
    return _run_mechanical_exploration(exploration_id)


def _run_mechanical_exploration(exploration_id: str) -> dict[str, Any]:
    """Legacy single-page Playwright snapshot (fallback without LLM)."""
    exp = store.get_exploration(exploration_id)
    if not exp:
        raise ValueError("exploration not found")
    proj = store.get_project(exp["project_id"])
    if not proj:
        raise ValueError("project not found")

    store.update_exploration(exploration_id, state="exploring")
    qa_events.publish_sync(
        {"type": "exploration_started", "exploration_id": exploration_id, "project_id": exp["project_id"]}
    )

    pages: list[dict[str, Any]] = []
    elements: list[dict[str, Any]] = []
    screenshots: list[str] = []
    log_entries: list[dict[str, Any]] = []
    auth_state = "anonymous"

    viewport = (proj.get("config") or {}).get("viewport") or {"width": 1280, "height": 720}

    try:
        with QABrowserSession(exp["base_url"], viewport=viewport) as session:
            nav = session.navigate(exp["base_url"])
            shot = session.screenshot("explore-start")
            screenshots.append(shot)
            pages.append({"url": nav["url"], "status": nav["status"], "title": session.page_title()})
            log_entries.append({"action": "navigate", "url": nav["url"], "detail": f"status={nav['status']}"})

            bot = session.detect_bot_protection()
            if bot:
                from app.qa.bot_protection import user_facing_bot_message

                msg = user_facing_bot_message(bot)
                store.update_exploration(
                    exploration_id,
                    state="failed",
                    error_message=msg,
                    pages_visited=pages,
                    elements=elements,
                    screenshots=screenshots,
                    exploration_log=log_entries + [{"action": "bot_protection", "detail": bot}],
                )
                qa_events.publish_sync(
                    {
                        "type": "exploration_failed",
                        "exploration_id": exploration_id,
                        "project_id": exp["project_id"],
                        "error": msg,
                        "summary": msg,
                    }
                )
                return store.get_exploration(exploration_id)  # type: ignore[return-value]

            if session.detect_login_wall():
                profile_id = proj.get("auth_profile_id")
                creds = get_auth_credentials(profile_id) if profile_id else None
                if creds:
                    ok = session.try_login(creds[0], creds[1])
                    auth_state = "authenticated" if ok else "blocked"
                    log_entries.append({"action": "login", "detail": "auth_profile", "success": ok})
                    if not ok:
                        store.update_exploration(
                            exploration_id,
                            state="needs_credentials",
                            auth_state="blocked",
                            pages_visited=pages,
                            elements=elements,
                            screenshots=screenshots,
                            exploration_log=log_entries,
                        )
                        qa_events.publish_sync(
                            {
                                "type": "needs_credentials",
                                "exploration_id": exploration_id,
                                "project_id": exp["project_id"],
                            }
                        )
                        return store.get_exploration(exploration_id)  # type: ignore[return-value]
                else:
                    store.update_exploration(
                        exploration_id,
                        state="needs_credentials",
                        auth_state="anonymous",
                        pages_visited=pages,
                        elements=elements,
                        screenshots=screenshots,
                        exploration_log=log_entries,
                    )
                    qa_events.publish_sync(
                        {
                            "type": "needs_credentials",
                            "exploration_id": exploration_id,
                            "project_id": exp["project_id"],
                        }
                    )
                    return store.get_exploration(exploration_id)  # type: ignore[return-value]

            found = session.discover_interactive_elements(limit=50)
            elements.extend(session.elements_to_dicts(found))
            log_entries.append({"action": "discover", "count": len(found)})

            for el in found[:5]:
                if el.verified and el.selector:
                    qa_events.publish_sync(
                        {
                            "type": "element_found",
                            "exploration_id": exploration_id,
                            "project_id": exp["project_id"],
                            "element": el.ref,
                            "label": el.label,
                            "summary": f"🔎 {el.label or el.ref}",
                        }
                    )

            shot2 = session.screenshot("explore-done")
            screenshots.append(shot2)

            store.update_exploration(
                exploration_id,
                state="completed",
                auth_state=auth_state,
                pages_visited=pages,
                elements=elements,
                screenshots=screenshots,
                exploration_log=log_entries,
            )
            qa_events.publish_sync(
                {
                    "type": "exploration_done",
                    "exploration_id": exploration_id,
                    "project_id": exp["project_id"],
                    "elements_count": len(elements),
                }
            )
    except Exception as exc:
        log.exception("exploration failed: %s", exc)
        store.update_exploration(
            exploration_id,
            state="failed",
            error_message=str(exc),
            pages_visited=pages,
            elements=elements,
            screenshots=screenshots,
            exploration_log=log_entries,
        )
        qa_events.publish_sync(
            {"type": "exploration_failed", "exploration_id": exploration_id, "error": str(exc)}
        )

    return store.get_exploration(exploration_id)  # type: ignore[return-value]


def resume_with_credentials(
    exploration_id: str,
    username: str,
    password: str,
    save_profile: bool = False,
    profile_name: str = "default",
    host: Any | None = None,
) -> dict[str, Any]:
    from app.qa.credentials import save_auth_profile

    exp = store.get_exploration(exploration_id)
    if not exp:
        raise ValueError("exploration not found")
    if save_profile:
        prof = save_auth_profile(
            exp["project_id"],
            profile_name,
            exp["base_url"],
            username,
            password,
        )
        store.update_project(exp["project_id"], auth_profile_id=prof["id"])

    if host is not None:
        viewport = {"width": 1280, "height": 720}
        proj = store.get_project(exp["project_id"])
        if proj:
            viewport = (proj.get("config") or {}).get("viewport") or viewport
        from app.qa.browser_tools import ExplorationSessionManager, run_in_browser_thread
        from app.qa.explore_context import reset_exploration_id, set_exploration_id

        ctx_token = set_exploration_id(exploration_id)

        def _login_in_browser() -> tuple[bool, list[dict[str, Any]]]:
            sess = ExplorationSessionManager.open(exploration_id, exp["base_url"], viewport)
            browser = sess._require_browser()
            browser.navigate(exp["base_url"])
            ok = browser.try_login(username, password)
            sess._append_log({"action": "login", "detail": "user_credentials", "success": ok})
            if not ok:
                ExplorationSessionManager.close(exploration_id)
            return ok, list(sess.exploration_log)

        ok, log_entries = run_in_browser_thread(_login_in_browser)
        if not ok:
            reset_exploration_id(ctx_token)
            store.update_exploration(
                exploration_id,
                state="needs_credentials",
                auth_state="blocked",
                exploration_log=log_entries,
            )
            return store.get_exploration(exploration_id)  # type: ignore[return-value]
        return run_exploration(exploration_id, host=host)

    viewport = {"width": 1280, "height": 720}
    proj = store.get_project(exp["project_id"])
    if proj:
        viewport = (proj.get("config") or {}).get("viewport") or viewport

    store.update_exploration(exploration_id, state="exploring")
    pages = list(exp.get("pages_visited") or [])
    elements = list(exp.get("elements") or [])
    screenshots = list(exp.get("screenshots") or [])
    log_entries = list(exp.get("exploration_log") or [])

    with QABrowserSession(exp["base_url"], viewport=viewport) as session:
        session.navigate(exp["base_url"])
        ok = session.try_login(username, password)
        log_entries.append({"action": "login", "detail": "user_credentials", "success": ok})
        if not ok:
            store.update_exploration(
                exploration_id,
                state="needs_credentials",
                auth_state="blocked",
                exploration_log=log_entries,
            )
            return store.get_exploration(exploration_id)  # type: ignore[return-value]
        found = session.discover_interactive_elements(limit=50)
        elements.extend(session.elements_to_dicts(found))
        screenshots.append(session.screenshot("explore-after-login"))
        store.update_exploration(
            exploration_id,
            state="completed",
            auth_state="authenticated",
            pages_visited=pages,
            elements=elements,
            screenshots=screenshots,
            exploration_log=log_entries,
        )
    qa_events.publish_sync({"type": "exploration_done", "exploration_id": exploration_id})
    return store.get_exploration(exploration_id)  # type: ignore[return-value]
