#!/usr/bin/env python3
"""Bridge Search FastMCP server — web search via SearXNG + safe URL fetch + Playwright."""
from __future__ import annotations

import os
import re
from urllib.parse import urlparse

import httpx
from mcp.server.fastmcp import FastMCP

from common import REQUEST_TIMEOUT, html_to_text, is_private_host, validate_public_url
from crawler import fetch_url_js_sync
from search_throttle import before_search_request, record_search_error, record_search_success

SEARXNG_URL = os.environ.get("SEARXNG_URL", "http://searxng:8080").rstrip("/")
MAX_RESULTS = 10
MAX_FETCH_CHARS = 8000

mcp = FastMCP("bridge-search")


@mcp.tool()
def web_search(query: str, category: str = "general", limit: int = 5, language: str = "uk") -> str:
    """Search the web via SearXNG. Categories: general, it, science, news, files.
    Returns numbered results with title, URL and snippet."""
    limit = max(1, min(int(limit), MAX_RESULTS))
    params = {
        "q": query,
        "format": "json",
        "categories": category,
        "language": language,
        "safesearch": "0",
    }
    before_search_request()
    try:
        resp = httpx.get(f"{SEARXNG_URL}/search", params=params, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        record_search_success()
    except httpx.HTTPError as exc:
        record_search_error()
        return f"ERROR: SearXNG unavailable: {exc}"
    except ValueError:
        record_search_error()
        return "ERROR: SearXNG returned non-JSON response (check formats: [html, json] in settings.yml)"

    results = data.get("results", [])[:limit]
    if not results:
        return f"(no results for: {query})"

    lines: list[str] = []
    for i, r in enumerate(results, 1):
        title = (r.get("title") or "").strip()
        url = (r.get("url") or "").strip()
        snippet = re.sub(r"\s+", " ", (r.get("content") or "").strip())[:300]
        lines.append(f"{i}. {title}\n   URL: {url}\n   {snippet}")

    answers = data.get("answers") or []
    if answers:
        first = answers[0]
        answer_text = first.get("answer") if isinstance(first, dict) else str(first)
        if answer_text:
            lines.insert(0, f"ANSWER: {answer_text}")

    return "\n".join(lines)


@mcp.tool()
def fetch_url(url: str, max_chars: int = 4000) -> str:
    """Fetch a public http(s) URL and return its text content (HTML stripped).
    Private/internal addresses are blocked."""
    max_chars = max(200, min(int(max_chars), MAX_FETCH_CHARS))
    ok, err, _ = validate_public_url(url)
    if not ok:
        return err

    try:
        resp = httpx.get(
            url,
            timeout=REQUEST_TIMEOUT,
            follow_redirects=True,
            headers={"User-Agent": "HiveSpan-Agent/1.0"},
        )
        resp.raise_for_status()
    except httpx.HTTPError as exc:
        return f"ERROR: fetch failed: {exc}"

    final_host = urlparse(str(resp.url)).hostname or ""
    if is_private_host(final_host):
        return f"ERROR: redirect to blocked host: {final_host}"

    content_type = resp.headers.get("content-type", "")
    body = resp.text
    if "html" in content_type:
        body = html_to_text(body)
    truncated = len(body) > max_chars
    out = body[:max_chars]
    if truncated:
        out += f"\n...[truncated, total {len(body)} chars]"
    return out or "(empty response)"


@mcp.tool()
def fetch_url_js(url: str, max_chars: int = 6000) -> str:
    """Fetch a public URL with Playwright (JavaScript rendering) and return Markdown-ish text.
    Falls back to httpx if Playwright is unavailable. Private/internal addresses are blocked."""
    return fetch_url_js_sync(url, max_chars=max_chars)


@mcp.tool()
def search_internet(query: str, category: str = "general", limit: int = 5, language: str = "uk") -> str:
    """Alias for web_search (prompt compatibility)."""
    return web_search(query, category=category, limit=limit, language=language)


if __name__ == "__main__":
    mcp.run()
