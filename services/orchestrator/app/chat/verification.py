"""Shared verification gates for chat pipelines."""
from __future__ import annotations

import json
import re
from typing import Any

from app.agents.loop import run_agent_loop
from app.agents.router import AgentRole
from app.chat.metrics import QualityReport, confidence_label

_JSON_RE = re.compile(r"\{[^{}]*\"verdict\"[^{}]*\}", re.DOTALL)


async def verify_facts_light(
    host,
    *,
    draft_reply: str,
    sources: list[str],
    client_id: str = "default",
) -> tuple[str, float]:
    """Single-pass Auditor check for QA mode when web sources were used."""
    if not sources or not draft_reply.strip():
        return draft_reply, 0.7

    source_block = "\n".join(f"- {s}" for s in sources[:8])
    message = (
        "Verify the draft answer against sources. Reply JSON only:\n"
        '{"verdict":"ok|revise","confidence":0.0-1.0,"revised_reply":"..."}\n\n'
        f"Draft:\n{draft_reply[:6000]}\n\nSources:\n{source_block}"
    )
    result = await run_agent_loop(
        host=host,
        role=AgentRole.AUDITOR,
        message=message,
        client_id=client_id,
        use_tools=False,
        persist_messages=False,
        allow_reasoning=True,
        research_mode=True,
        max_iterations_override=1,
        max_tokens_override=2048,
    )
    raw = result.reply or ""
    match = _JSON_RE.search(raw)
    if not match:
        return draft_reply, 0.65
    try:
        data = json.loads(match.group(0))
        conf = float(data.get("confidence", 0.65))
        if data.get("verdict") == "revise" and data.get("revised_reply"):
            return str(data["revised_reply"]), conf
        return draft_reply, conf
    except (json.JSONDecodeError, TypeError, ValueError):
        return draft_reply, 0.65


async def verify_aggregate_writes(
    host,
    *,
    extracted_facts: str,
    source_excerpt: str,
    client_id: str = "default",
) -> tuple[bool, float, str]:
    """Cross-check extracted facts against source chunk."""
    message = (
        "Compare extracted facts to source. Reply JSON only:\n"
        '{"verdict":"approved|rejected","score":0.0-1.0,"feedback":"..."}\n\n'
        f"Extracted:\n{extracted_facts[:4000]}\n\nSource:\n{source_excerpt[:4000]}"
    )
    result = await run_agent_loop(
        host=host,
        role=AgentRole.AUDITOR,
        message=message,
        client_id=client_id,
        use_tools=False,
        persist_messages=False,
        allow_reasoning=True,
        research_mode=True,
        max_iterations_override=1,
    )
    raw = result.reply or ""
    match = _JSON_RE.search(raw)
    if not match:
        return True, 0.6, ""
    try:
        data = json.loads(match.group(0))
        score = float(data.get("score", 0.6))
        approved = data.get("verdict") == "approved" and score >= 0.6
        return approved, score, str(data.get("feedback", ""))
    except (json.JSONDecodeError, TypeError, ValueError):
        return True, 0.6, ""


def apply_quality_gate(
    report: QualityReport,
    *,
    draft_confidence: float | None = None,
) -> QualityReport:
    if draft_confidence is not None:
        report.confidence = max(0.0, min(1.0, draft_confidence))
    report.confidence_label = confidence_label(report.confidence)
    return report


def extract_tool_sources(tools_used: list[str], tool_results: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    urls: list[str] = []
    note_ids: list[str] = []
    for entry in tool_results:
        tool = entry.get("tool", "")
        result = str(entry.get("result", ""))
        if tool == "web_search":
            for line in result.splitlines():
                if line.startswith("http"):
                    urls.append(line.strip())
        if tool in ("get_note", "search_notes", "create_note", "update_note"):
            for token in re.findall(r"[\w-]+\.md", result):
                if token not in note_ids:
                    note_ids.append(token)
    return urls[:10], note_ids[:10]
