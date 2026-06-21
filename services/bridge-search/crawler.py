"""Playwright-based JS page fetch for deep research."""
from __future__ import annotations

import html
import re

import httpx

from common import REQUEST_TIMEOUT, html_to_text, is_private_host, validate_public_url

_MAX_CHARS = 12000


def _html_to_markdown(raw: str) -> str:
    text = html_to_text(raw)
    for level in range(1, 4):
        text = re.sub(
            rf"<h{level}[^>]*>(.*?)</h{level}>",
            rf"\n{'#' * level} \1\n",
            text,
            flags=re.I,
        )
    return html.unescape(text).strip()


def fetch_url_js_sync(url: str, max_chars: int = 8000) -> str:
    max_chars = max(200, min(int(max_chars), _MAX_CHARS))
    ok, err, _ = validate_public_url(url)
    if not ok:
        return err

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return _fetch_fallback(url, max_chars)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.goto(url, wait_until="networkidle", timeout=int(REQUEST_TIMEOUT * 1000))
                content = page.content()
            finally:
                browser.close()
    except Exception as exc:
        fallback = _fetch_fallback(url, max_chars)
        if not fallback.startswith("ERROR:"):
            return f"[playwright failed: {exc}; fallback httpx]\n{fallback}"
        return f"ERROR: fetch_url_js failed: {exc}"

    body = _html_to_markdown(content)
    truncated = len(body) > max_chars
    out = body[:max_chars]
    if truncated:
        out += f"\n...[truncated, total {len(body)} chars]"
    return out or "(empty response)"


def _fetch_fallback(url: str, max_chars: int) -> str:
    try:
        resp = httpx.get(
            url,
            timeout=REQUEST_TIMEOUT,
            follow_redirects=True,
            headers={"User-Agent": "HiveSpan-Agent/1.0"},
        )
        resp.raise_for_status()
        final_host = __import__("urllib.parse").urlparse(str(resp.url)).hostname or ""
        if is_private_host(final_host):
            return f"ERROR: redirect to blocked host: {final_host}"
        body = html_to_text(resp.text)
        return body[:max_chars] or "(empty response)"
    except httpx.HTTPError as exc:
        return f"ERROR: fetch failed: {exc}"
