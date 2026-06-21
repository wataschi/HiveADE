"""Extract structured Guide facts from tool-loop messages (mechanical fallback)."""
from __future__ import annotations

import re
from typing import Any

_URL_LINE_RE = re.compile(r"^\s*URL:\s*(https?://\S+)", re.I | re.M)
_WEB_RESULT_RE = re.compile(r"^\d+\.\s+", re.M)
_SKIP_PREFIXES = (
    "ERROR:",
    "(no results for:",
    "ERROR: duplicate tool call blocked",
    "Max agent iterations reached",
)


def _tool_content(message: dict[str, Any]) -> tuple[str, str]:
    name = str(message.get("tool") or message.get("name") or "tool")
    content = str(message.get("content") or "").strip()
    return name, content


def _skip_content(content: str) -> bool:
    if not content or len(content) < 12:
        return True
    lower = content.lower()
    return any(lower.startswith(p.lower()) for p in _SKIP_PREFIXES)


def iter_tool_results(messages: list[dict[str, Any]]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for message in messages:
        if message.get("role") != "tool":
            continue
        tool, content = _tool_content(message)
        if _skip_content(content):
            continue
        out.append((tool, content))
    return out


def _parse_web_search(content: str) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    if content.startswith("ANSWER:"):
        answer = content.split("\n", 1)[0].replace("ANSWER:", "").strip()
        if answer:
            items.append({"text": answer, "url": "", "source": "web_search"})
    chunks = re.split(r"(?=^\d+\.\s)", content, flags=re.M)
    for chunk in chunks:
        chunk = chunk.strip()
        if not chunk or not re.match(r"^\d+\.", chunk):
            continue
        url_match = _URL_LINE_RE.search(chunk)
        url = url_match.group(1).rstrip(").,]") if url_match else ""
        title_line = chunk.split("\n", 1)[0].strip()
        title = re.sub(r"^\d+\.\s*", "", title_line)
        snippet_lines = [
            ln.strip()
            for ln in chunk.splitlines()[1:]
            if ln.strip() and not ln.strip().upper().startswith("URL:")
        ]
        snippet = re.sub(r"\s+", " ", " ".join(snippet_lines))[:400]
        text = f"{title}. {snippet}".strip(". ")
        if text:
            items.append({"text": text, "url": url, "source": "web"})
    if not items and content.strip():
        snippet = re.sub(r"\s+", " ", content.strip())[:400]
        items.append({"text": snippet, "url": "", "source": "web_search"})
    return items


def extract_evidence(messages: list[dict[str, Any]], *, max_items: int = 16) -> list[dict[str, str]]:
    """Distinct evidence snippets from successful tool outputs."""
    evidence: list[dict[str, str]] = []
    seen: set[str] = set()
    for tool, content in iter_tool_results(messages):
        parsed: list[dict[str, str]] = []
        if tool == "web_search":
            parsed = _parse_web_search(content)
        elif tool in ("fetch_url", "fetch_url_js"):
            snippet = re.sub(r"\s+", " ", content.strip())[:500]
            url_match = re.search(r"https?://\S+", content[:800])
            parsed = [
                {
                    "text": snippet,
                    "url": url_match.group(0).rstrip(").,]") if url_match else "",
                    "source": tool,
                }
            ]
        elif tool in ("search_notes", "get_note", "read_file"):
            snippet = re.sub(r"\s+", " ", content.strip())[:500]
            parsed = [{"text": snippet, "url": "", "source": "memory"}]
        else:
            snippet = re.sub(r"\s+", " ", content.strip())[:300]
            if snippet:
                parsed = [{"text": snippet, "url": "", "source": tool}]
        for item in parsed:
            key = (item.get("url") or item.get("text", ""))[:120]
            if not key or key in seen:
                continue
            seen.add(key)
            evidence.append(item)
            if len(evidence) >= max_items:
                return evidence
    return evidence


def format_tool_evidence_digest(messages: list[dict[str, Any]], *, max_chars: int = 28000) -> str:
    parts: list[str] = []
    for tool, content in iter_tool_results(messages):
        parts.append(f"### {tool}\n{content[:2500]}")
    text = "\n\n".join(parts)
    if len(text) > max_chars:
        return text[:max_chars] + "\n\n...(tool evidence truncated)"
    return text


def guide_payload_from_tools(
    messages: list[dict[str, Any]],
    *,
    max_facts: int = 8,
) -> dict[str, Any] | None:
    """Build Guide JSON from tool outputs when LLM did not return facts[]."""
    evidence = extract_evidence(messages, max_items=max_facts)
    if not evidence:
        return None
    facts: list[dict[str, str]] = []
    for index, item in enumerate(evidence[:max_facts], start=1):
        text = str(item.get("text", "")).strip()
        if not text:
            continue
        url = str(item.get("url", "")).strip()
        source = str(item.get("source", "web")).strip() or "web"
        if not url and source == "web":
            source = "web_search"
        facts.append(
            {
                "id": f"f{index}",
                "text": text,
                "source": source,
                "url": url,
            }
        )
    if not facts:
        return None
    tool_count = len(iter_tool_results(messages))
    return {
        "summary": (
            f"Mechanical digest from {tool_count} successful tool call(s) "
            f"({len(facts)} evidence items)."
        ),
        "facts": facts,
        "gaps": ["Structured JSON was synthesized from raw tool outputs — verify URLs manually."],
    }
