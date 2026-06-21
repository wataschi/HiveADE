"""Playwright browser session for QA explore and execute."""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.config import settings


@dataclass
class BrowserElement:
    ref: str
    selector: str
    role: str
    label: str
    page_url: str
    verified: bool = False
    bbox: dict[str, float] = field(default_factory=dict)


class QABrowserSession:
    """Headless Chromium session for site exploration and step execution."""

    def __init__(self, base_url: str, viewport: dict[str, int] | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.viewport = viewport or {"width": 1280, "height": 720}
        self._playwright = None
        self._browser = None
        self._page = None
        self.current_url = ""
        self.console_errors: list[str] = []
        self.network_failures: list[str] = []

    def __enter__(self) -> QABrowserSession:
        from playwright.sync_api import sync_playwright

        self._playwright = sync_playwright().start()
        launch_timeout = getattr(settings, "qa_browser_launch_timeout_ms", 60000)
        self._browser = self._playwright.chromium.launch(
            headless=True,
            timeout=launch_timeout,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        context = self._browser.new_context(
            viewport=self.viewport,
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/122.0.0.0 Safari/537.36"
            ),
            locale="uk-UA",
        )
        self._page = context.new_page()
        self._page.on("console", lambda msg: self._on_console(msg))
        self._page.on("requestfailed", lambda req: self.network_failures.append(req.url))
        return self

    def __exit__(self, *args: Any) -> None:
        if self._browser:
            self._browser.close()
        if self._playwright:
            self._playwright.stop()

    def _on_console(self, msg: Any) -> None:
        if msg.type in ("error", "warning"):
            self.console_errors.append(msg.text)

    @property
    def page(self):
        if not self._page:
            raise RuntimeError("Browser session not started")
        return self._page

    def navigate(self, url: str, wait_until: str = "domcontentloaded") -> dict[str, Any]:
        if url.startswith("/"):
            url = f"{self.base_url}{url}"
        timeout = settings.qa_browser_timeout_ms if hasattr(settings, "qa_browser_timeout_ms") else 30000
        resp = self.page.goto(url, wait_until=wait_until, timeout=timeout)
        self.current_url = self.page.url
        status = resp.status if resp else 0
        return {"url": self.current_url, "status": status}

    def screenshot(self, label: str = "page") -> str:
        evidence_dir = Path(settings.qa_evidence_dir)
        evidence_dir.mkdir(parents=True, exist_ok=True)
        path = evidence_dir / f"{label}-{uuid.uuid4().hex[:12]}.png"
        self.page.screenshot(path=str(path), full_page=False)
        return str(path)

    def discover_interactive_elements(self, limit: int = 40) -> list[BrowserElement]:
        """Find buttons, links, inputs on current page."""
        script = """
        () => {
          const out = [];
          const sel = 'a, button, input, select, textarea, [role="button"], [data-testid]';
          const nodes = document.querySelectorAll(sel);
          let i = 0;
          for (const el of nodes) {
            if (i >= %d) break;
            const rect = el.getBoundingClientRect();
            if (rect.width < 2 || rect.height < 2) continue;
            const testId = el.getAttribute('data-testid');
            const id = el.id;
            const name = el.getAttribute('name');
            let selector = el.tagName.toLowerCase();
            if (testId) selector = `[data-testid="${testId}"]`;
            else if (id) selector = `#${CSS.escape(id)}`;
            else if (name) selector = `${el.tagName.toLowerCase()}[name="${name}"]`;
            const label = (el.innerText || el.getAttribute('aria-label') || el.getAttribute('placeholder') || '').trim().slice(0, 120);
            out.push({
              ref: `el-${i}`,
              selector,
              role: el.getAttribute('role') || el.tagName.toLowerCase(),
              label,
              bbox: { x: rect.x, y: rect.y, w: rect.width, h: rect.height }
            });
            i++;
          }
          return out;
        }
        """ % limit
        raw = self.page.evaluate(script)
        elements: list[BrowserElement] = []
        for item in raw:
            sel = item.get("selector", "")
            verified = False
            try:
                loc = self.page.query_selector(sel)
                verified = loc is not None and loc.is_visible()
            except Exception:
                verified = False
            elements.append(
                BrowserElement(
                    ref=item.get("ref", ""),
                    selector=sel,
                    role=item.get("role", ""),
                    label=item.get("label", ""),
                    page_url=self.current_url,
                    verified=verified,
                    bbox=item.get("bbox") or {},
                )
            )
        return elements

    def click(self, selector: str) -> bool:
        try:
            self.page.click(selector, timeout=10000)
            return True
        except Exception:
            return False

    def fill(self, selector: str, value: str) -> bool:
        try:
            self.page.fill(selector, value, timeout=10000)
            return True
        except Exception:
            return False

    def assert_visible(self, selector: str) -> bool:
        try:
            return self.page.is_visible(selector)
        except Exception:
            return False

    def page_title(self) -> str:
        return self.page.title()

    def accessibility_tree(self, max_nodes: int = 80) -> list[dict[str, Any]]:
        """Compact a11y snapshot for LLM orientation."""
        try:
            snapshot = self.page.accessibility.snapshot()
        except Exception:
            return []

        out: list[dict[str, Any]] = []

        def walk(node: dict[str, Any] | None, depth: int = 0) -> None:
            if not node or len(out) >= max_nodes:
                return
            role = node.get("role") or ""
            name = (node.get("name") or "").strip()[:120]
            if role or name:
                out.append({"role": role, "name": name, "depth": depth})
            for child in node.get("children") or []:
                if len(out) >= max_nodes:
                    break
                walk(child, depth + 1)

        walk(snapshot)
        return out

    def dom_snippet(self, selector: str, max_chars: int = 500) -> str:
        try:
            html = self.page.eval_on_selector(selector, "el => el.outerHTML")
            return (html or "")[:max_chars]
        except Exception:
            return ""

    def detect_login_wall(self) -> bool:
        """Heuristic: password field visible on page."""
        try:
            return self.page.is_visible('input[type="password"]')
        except Exception:
            return False

    def detect_bot_protection(self) -> str | None:
        """Heuristic: Cloudflare or similar challenge page."""
        from app.qa.bot_protection import bot_protection_reason

        reason = bot_protection_reason(self.current_url or self.page.url, self.page_title())
        if reason:
            return reason
        try:
            markers = self.page.evaluate(
                """() => {
                  const sel = '#challenge-form, .cf-browser-verification, '
                    + '[id*="turnstile"], iframe[src*="challenges.cloudflare"]';
                  if (document.querySelector(sel)) return 'cloudflare_dom';
                  const body = (document.body?.innerText || '').slice(0, 800).toLowerCase();
                  if (body.includes('checking your browser') || body.includes('verify you are human'))
                    return 'cloudflare_body';
                  return '';
                }"""
            )
            return markers or None
        except Exception:
            return None

    def try_login(
        self,
        username: str,
        password: str,
        user_selector: str = 'input[type="email"], input[type="text"], input[name*="user" i], input[name*="login" i]',
        pass_selector: str = 'input[type="password"]',
        submit_selector: str = 'button[type="submit"], input[type="submit"], button:has-text("Log in"), button:has-text("Sign in"), button:has-text("Увійти")',
    ) -> bool:
        try:
            if self.page.is_visible(user_selector):
                self.page.fill(user_selector, username)
            if self.page.is_visible(pass_selector):
                self.page.fill(pass_selector, password)
            if self.page.is_visible(submit_selector):
                self.page.click(submit_selector)
                self.page.wait_for_load_state("domcontentloaded", timeout=15000)
            return not self.detect_login_wall()
        except Exception:
            return False

    def elements_to_dicts(self, elements: list[BrowserElement]) -> list[dict[str, Any]]:
        return [
            {
                "ref": e.ref,
                "selector": e.selector,
                "role": e.role,
                "label": e.label,
                "page_url": e.page_url,
                "verified": e.verified,
                "bbox": e.bbox,
            }
            for e in elements
        ]


def run_step(session: QABrowserSession, step: dict[str, Any]) -> dict[str, Any]:
    """Execute one test step and return actual result + evidence."""
    action = (step.get("action") or "").lower()
    selector = step.get("selector") or ""
    expected = step.get("expected") or ""
    actual = ""
    status = "passed"
    evidence: dict[str, Any] = {}

    try:
        if action in ("navigate", "goto"):
            url = step.get("data") or step.get("target") or session.base_url
            nav = session.navigate(str(url))
            actual = f"status={nav['status']} url={nav['url']}"
            status = "passed" if nav["status"] < 400 else "failed"
        elif action == "click":
            ok = session.click(selector) if selector else False
            actual = "clicked" if ok else "click failed"
            status = "passed" if ok else "failed"
        elif action in ("fill", "type"):
            value = step.get("data") or ""
            ok = session.fill(selector, str(value)) if selector else False
            actual = "filled" if ok else "fill failed"
            status = "passed" if ok else "failed"
        elif action in ("assert_visible", "verify"):
            visible = session.assert_visible(selector) if selector else False
            actual = "visible" if visible else "not visible"
            status = "passed" if visible else "failed"
        else:
            actual = f"unknown action: {action}"
            status = "skipped"
        evidence["screenshot"] = session.screenshot(f"step-{step.get('order', 0)}")
        if selector:
            evidence["dom_snippet"] = session.dom_snippet(selector)
        evidence["console_errors"] = session.console_errors[-5:]
        evidence["network_failures"] = session.network_failures[-5:]
    except Exception as exc:
        actual = str(exc)
        status = "failed"
        try:
            evidence["screenshot"] = session.screenshot("step-error")
        except Exception:
            pass

    return {
        "action": action,
        "expected": expected,
        "actual": actual,
        "status": status,
        "evidence": evidence,
    }
