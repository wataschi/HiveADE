"""In-process browser tools for AI-driven QA exploration."""
from __future__ import annotations

import asyncio
import contextvars
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable, TypeVar

from app.qa import store
from app.qa.browser import QABrowserSession
from app.qa.events import qa_events
from app.qa.explore_context import get_exploration_id

log = logging.getLogger("hiveade.qa.browser_tools")

T = TypeVar("T")

# Playwright sync API: один потік без asyncio loop + thread affinity для session.
_BROWSER_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="qa-playwright")


def run_in_browser_thread(func: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
    """Sync Playwright ops on dedicated thread (safe from asyncio loop thread)."""
    ctx = contextvars.copy_context()
    future = _BROWSER_EXECUTOR.submit(lambda: ctx.run(func, *args, **kwargs))
    return future.result()


async def async_run_in_browser_thread(func: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
    ctx = contextvars.copy_context()
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        _BROWSER_EXECUTOR,
        lambda: ctx.run(func, *args, **kwargs),
    )


def _exploration_project_id(exploration_id: str) -> str | None:
    exp = store.get_exploration(exploration_id)
    return exp.get("project_id") if exp else None


def _action_summary(action: str, entry: dict[str, Any]) -> str:
    if action == "navigate":
        return f"→ {entry.get('url', '')}"
    if action == "click":
        return f"🖱 {entry.get('label') or entry.get('selector', '')}"
    if action == "fill":
        return f"⌨ {entry.get('label') or entry.get('selector', '')}"
    if action == "discover":
        return f"🔎 {entry.get('count', 0)} елементів"
    if action == "assert_visible":
        return f"✓ {entry.get('label') or entry.get('selector', '')}"
    if action == "finish":
        return f"✅ {entry.get('summary', '')}"
    if action == "needs_credentials":
        return f"🔐 {entry.get('reason', 'login')}"
    if action == "login":
        return "🔑 логін"
    if action == "screenshot":
        return "📷 screenshot"
    return action


def _publish_exploration_event(exploration_id: str, event: dict[str, Any]) -> None:
    event.setdefault("exploration_id", exploration_id)
    if "project_id" not in event:
        event["project_id"] = _exploration_project_id(exploration_id)
    qa_events.publish_sync(event)

BROWSER_TOOLS = frozenset(
    {
        "browser_navigate",
        "browser_click",
        "browser_fill",
        "browser_screenshot",
        "browser_discover_elements",
        "browser_assert_visible",
        "browser_page_info",
        "browser_accessibility_tree",
        "browser_needs_credentials",
        "browser_finish_exploration",
    }
)

BROWSER_OPENAI_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "browser_navigate",
            "description": "Відкрити URL у браузері (absolute або відносний шлях від base_url).",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string", "description": "URL або шлях"}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_click",
            "description": "Клікнути елемент за CSS selector.",
            "parameters": {
                "type": "object",
                "properties": {
                    "selector": {"type": "string"},
                    "label": {"type": "string", "description": "Людська назва елемента для логу"},
                },
                "required": ["selector"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_fill",
            "description": "Заповнити input/textarea.",
            "parameters": {
                "type": "object",
                "properties": {
                    "selector": {"type": "string"},
                    "value": {"type": "string"},
                    "label": {"type": "string"},
                },
                "required": ["selector", "value"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_screenshot",
            "description": "Зробити screenshot поточної сторінки.",
            "parameters": {
                "type": "object",
                "properties": {"label": {"type": "string", "default": "explore"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_discover_elements",
            "description": "Знайти інтерактивні елементи на поточній сторінці та додати до каталогу.",
            "parameters": {
                "type": "object",
                "properties": {"limit": {"type": "integer", "default": 40}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_assert_visible",
            "description": "Перевірити, що selector видимий на сторінці.",
            "parameters": {
                "type": "object",
                "properties": {
                    "selector": {"type": "string"},
                    "label": {"type": "string"},
                },
                "required": ["selector"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_page_info",
            "description": "Поточний URL, title, кількість елементів у каталозі.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_accessibility_tree",
            "description": "Скорочене accessibility дерево сторінки для орієнтації.",
            "parameters": {
                "type": "object",
                "properties": {"max_nodes": {"type": "integer", "default": 80}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_needs_credentials",
            "description": "Сигнал: потрібен логін. Зупиняє explore до введення creds користувачем.",
            "parameters": {
                "type": "object",
                "properties": {"reason": {"type": "string"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_finish_exploration",
            "description": "Завершити дослідження після проходження intent-flow.",
            "parameters": {
                "type": "object",
                "properties": {"summary": {"type": "string"}},
                "required": ["summary"],
            },
        },
    },
]


@dataclass
class ExplorationSession:
    exploration_id: str
    base_url: str
    viewport: dict[str, int]
    browser: QABrowserSession | None = None
    pages_visited: list[dict[str, Any]] = field(default_factory=list)
    elements: list[dict[str, Any]] = field(default_factory=list)
    screenshots: list[str] = field(default_factory=list)
    exploration_log: list[dict[str, Any]] = field(default_factory=list)
    finished: bool = False
    needs_credentials: bool = False
    finish_summary: str = ""
    _element_counter: int = 0
    _seen_page_urls: set[str] = field(default_factory=set)

    def start_browser(self) -> None:
        self.browser = QABrowserSession(self.base_url, viewport=self.viewport)
        self.browser.__enter__()

    def stop_browser(self) -> None:
        if self.browser:
            try:
                self.browser.__exit__(None, None, None)
            except Exception as exc:
                log.warning("browser close: %s", exc)
            self.browser = None

    def _require_browser(self) -> QABrowserSession:
        if not self.browser:
            raise RuntimeError("browser session not started")
        return self.browser

    def _append_log(self, entry: dict[str, Any]) -> None:
        self.exploration_log.append(entry)
        action = str(entry.get("action") or "")
        _publish_exploration_event(
            self.exploration_id,
            {
                "type": "exploration_action",
                "action": action,
                "detail": entry,
                "summary": _action_summary(action, entry),
            },
        )
        store.update_exploration(self.exploration_id, exploration_log=list(self.exploration_log))

    def _record_page(self, url: str, status: int, title: str = "") -> None:
        if url in self._seen_page_urls:
            return
        self._seen_page_urls.add(url)
        self.pages_visited.append({"url": url, "status": status, "title": title})
        _publish_exploration_event(
            self.exploration_id,
            {
                "type": "page_loaded",
                "url": url,
                "summary": f"📄 {url}",
            },
        )

    def _merge_elements(self, found: list) -> list[dict[str, Any]]:
        browser = self._require_browser()
        added: list[dict[str, Any]] = []
        known = {(e.get("selector"), e.get("page_url")) for e in self.elements}
        for el in found:
            key = (el.selector, el.page_url)
            if key in known:
                continue
            self._element_counter += 1
            ref = f"el-{self._element_counter}"
            item = {
                "ref": ref,
                "selector": el.selector,
                "role": el.role,
                "label": el.label,
                "page_url": el.page_url,
                "verified": el.verified,
                "bbox": el.bbox,
            }
            self.elements.append(item)
            known.add(key)
            added.append(item)
            if el.verified:
                _publish_exploration_event(
                    self.exploration_id,
                    {
                        "type": "element_found",
                        "element": ref,
                        "label": el.label,
                        "summary": f"🔎 {el.label or ref}",
                    },
                )
        return added


class ExplorationSessionManager:
    _sessions: dict[str, ExplorationSession] = {}

    @classmethod
    def open(cls, exploration_id: str, base_url: str, viewport: dict[str, int]) -> ExplorationSession:
        existing = cls._sessions.get(exploration_id)
        if existing and existing.browser:
            return existing
        sess = ExplorationSession(exploration_id, base_url, viewport)
        sess.start_browser()
        cls._sessions[exploration_id] = sess
        return sess

    @classmethod
    def get(cls, exploration_id: str) -> ExplorationSession | None:
        return cls._sessions.get(exploration_id)

    @classmethod
    def close(cls, exploration_id: str) -> None:
        sess = cls._sessions.pop(exploration_id, None)
        if sess:
            sess.stop_browser()


def _session_or_error() -> ExplorationSession | str:
    eid = get_exploration_id()
    if not eid:
        return "ERROR: no active exploration context"
    sess = ExplorationSessionManager.get(eid)
    if not sess:
        return f"ERROR: exploration session not found: {eid}"
    return sess


def execute_browser_tool_in_context(
    exploration_id: str | None,
    tool_name: str,
    args: dict[str, Any],
) -> str:
    """Run browser tool with exploration id bound (fallback if contextvar missing in thread)."""
    from app.qa.explore_context import reset_exploration_id, set_exploration_id

    token = None
    if exploration_id:
        token = set_exploration_id(exploration_id)
    try:
        return execute_browser_tool(tool_name, args)
    finally:
        if token is not None:
            reset_exploration_id(token)


def execute_browser_tool(tool_name: str, args: dict[str, Any]) -> str:
    sess_or_err = _session_or_error()
    if isinstance(sess_or_err, str):
        log.warning("browser tool %s skipped: %s", tool_name, sess_or_err)
        return sess_or_err
    sess = sess_or_err
    browser = sess._require_browser()

    try:
        if tool_name == "browser_navigate":
            url = str(args.get("url", "")).strip()
            nav = browser.navigate(url)
            title = browser.page_title()
            sess._record_page(nav["url"], nav["status"], title)
            shot = browser.screenshot("explore-nav")
            sess.screenshots.append(shot)
            sess._append_log({"action": "navigate", "url": nav["url"], "status": nav["status"]})
            bot = browser.detect_bot_protection()
            payload: dict[str, Any] = {
                "ok": True,
                "url": nav["url"],
                "status": nav["status"],
                "title": title,
            }
            if bot:
                from app.qa.bot_protection import user_facing_bot_message

                payload["bot_protection"] = bot
                payload["warning"] = user_facing_bot_message(bot)
                sess._append_log({"action": "bot_protection", "detail": bot, "url": nav["url"]})
            return json.dumps(payload, ensure_ascii=False)

        if tool_name == "browser_click":
            selector = str(args.get("selector", "")).strip()
            label = str(args.get("label", "") or selector)
            ok = browser.click(selector) if selector else False
            sess._append_log({"action": "click", "selector": selector, "label": label, "success": ok})
            if ok:
                shot = browser.screenshot("explore-click")
                sess.screenshots.append(shot)
            return json.dumps({"ok": ok, "selector": selector, "url": browser.current_url}, ensure_ascii=False)

        if tool_name == "browser_fill":
            selector = str(args.get("selector", "")).strip()
            value = str(args.get("value", ""))
            label = str(args.get("label", "") or selector)
            ok = browser.fill(selector, value) if selector else False
            masked = "***" if value else ""
            sess._append_log({"action": "fill", "selector": selector, "label": label, "value": masked, "success": ok})
            return json.dumps({"ok": ok, "selector": selector}, ensure_ascii=False)

        if tool_name == "browser_screenshot":
            label = str(args.get("label", "explore") or "explore")
            path = browser.screenshot(label)
            sess.screenshots.append(path)
            sess._append_log({"action": "screenshot", "path": path})
            return json.dumps({"ok": True, "path": path, "url": browser.current_url}, ensure_ascii=False)

        if tool_name == "browser_discover_elements":
            limit = min(int(args.get("limit", 40)), 60)
            found = browser.discover_interactive_elements(limit=limit)
            added = sess._merge_elements(found)
            sess._append_log({"action": "discover", "count": len(added), "url": browser.current_url})
            return json.dumps(
                {"ok": True, "added": len(added), "total": len(sess.elements), "elements": added[:20]},
                ensure_ascii=False,
            )

        if tool_name == "browser_assert_visible":
            selector = str(args.get("selector", "")).strip()
            label = str(args.get("label", "") or selector)
            visible = browser.assert_visible(selector) if selector else False
            sess._append_log({"action": "assert_visible", "selector": selector, "label": label, "visible": visible})
            return json.dumps({"ok": visible, "selector": selector, "visible": visible}, ensure_ascii=False)

        if tool_name == "browser_page_info":
            bot = browser.detect_bot_protection()
            return json.dumps(
                {
                    "url": browser.current_url,
                    "title": browser.page_title(),
                    "elements_in_catalog": len(sess.elements),
                    "pages_visited": len(sess.pages_visited),
                    "log_entries": len(sess.exploration_log),
                    "bot_protection": bot,
                },
                ensure_ascii=False,
            )

        if tool_name == "browser_accessibility_tree":
            max_nodes = min(int(args.get("max_nodes", 80)), 150)
            tree = browser.accessibility_tree(max_nodes=max_nodes)
            return json.dumps({"ok": True, "tree": tree, "url": browser.current_url}, ensure_ascii=False)

        if tool_name == "browser_needs_credentials":
            reason = str(args.get("reason", "login required"))
            sess.needs_credentials = True
            sess._append_log({"action": "needs_credentials", "reason": reason})
            shot = browser.screenshot("explore-login-wall")
            sess.screenshots.append(shot)
            return json.dumps({"ok": True, "state": "needs_credentials", "reason": reason}, ensure_ascii=False)

        if tool_name == "browser_finish_exploration":
            summary = str(args.get("summary", "")).strip()
            sess.finished = True
            sess.finish_summary = summary
            sess._append_log({"action": "finish", "summary": summary})
            shot = browser.screenshot("explore-done")
            sess.screenshots.append(shot)
            return json.dumps(
                {
                    "ok": True,
                    "state": "completed",
                    "pages": len(sess.pages_visited),
                    "elements": len(sess.elements),
                    "log_entries": len(sess.exploration_log),
                },
                ensure_ascii=False,
            )

        return f"ERROR: unknown browser tool: {tool_name}"
    except Exception as exc:
        log.exception("browser tool %s failed", tool_name)
        return f"ERROR: {tool_name}: {exc}"


def exploration_has_flow_actions(log: list[dict[str, Any]]) -> bool:
    """True if log contains real navigation/interaction beyond bare discover."""
    interactive = {"navigate", "click", "fill", "assert_visible"}
    return sum(1 for e in log if e.get("action") in interactive) >= 2
