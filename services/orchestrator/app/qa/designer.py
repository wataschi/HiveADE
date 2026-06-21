"""Grounded test case synthesis from exploration evidence."""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from app.agents.prompts import load_prompt
from app.llm.sync_client import qa_llm_model, sync_chat_text
from app.qa import store
from app.qa.bot_protection import exploration_blocked_reason
from app.qa.events import qa_events

log = logging.getLogger("hiveade.qa.designer")


def _element_refs(elements: list[dict[str, Any]]) -> set[str]:
    return {e.get("ref", "") for e in elements if e.get("ref")}


def _validate_steps(steps: list[dict[str, Any]], exploration_id: str, catalog: list[dict[str, Any]]) -> list[dict[str, Any]]:
    refs = _element_refs(catalog)
    catalog_by_ref = {e["ref"]: e for e in catalog if e.get("ref")}
    out: list[dict[str, Any]] = []
    for i, step in enumerate(steps):
        prov = step.get("provenance") or {}
        ref = prov.get("element_ref", "")
        if ref and ref not in refs:
            continue
        if ref and ref in catalog_by_ref:
            el = catalog_by_ref[ref]
            step["selector"] = step.get("selector") or el.get("selector", "")
            step["target"] = step.get("target") or el.get("label", "")
            prov["page_url"] = prov.get("page_url") or el.get("page_url", "")
            prov["verified"] = bool(el.get("verified"))
        prov["exploration_id"] = exploration_id
        step["provenance"] = prov
        step["order"] = i + 1
        out.append(step)
    return out


def _fallback_cases_from_exploration(exp: dict[str, Any], intent: str) -> list[dict[str, Any]]:
    """Mechanical fallback when LLM unavailable."""
    blocked = exploration_blocked_reason(exp)
    if blocked:
        return []
    elements = [e for e in (exp.get("elements") or []) if e.get("verified")]
    if not elements:
        return []
    steps = []
    for i, el in enumerate(elements[:8]):
        action = "click"
        if el.get("role") in ("input", "textarea") or "input" in el.get("selector", ""):
            action = "fill"
        steps.append(
            {
                "order": i + 1,
                "action": action,
                "target": el.get("label") or el.get("selector"),
                "selector": el.get("selector"),
                "expected": f"Елемент {el.get('label') or el.get('ref')} доступний",
                "provenance": {
                    "exploration_id": exp["id"],
                    "element_ref": el.get("ref"),
                    "page_url": el.get("page_url"),
                    "verified": True,
                },
            }
        )
    return [
        {
            "title": intent[:80] or "Smoke flow",
            "description": (
                f"[fallback — LLM недоступний] Auto-generated from exploration {exp['id'][:8]}"
            ),
            "priority": "P1",
            "preconditions": f"Відкрити {exp['base_url']}",
            "steps": steps,
            "expected_result": "Всі кроки виконано успішно",
        }
    ]


def generate_cases_from_exploration(
    exploration_id: str,
    intent: str = "",
) -> list[dict[str, Any]]:
    exp = store.get_exploration(exploration_id)
    if not exp:
        raise ValueError("exploration not found")
    if exp["state"] != "completed":
        raise ValueError("exploration must be completed before design")

    blocked = exploration_blocked_reason(exp)
    if blocked:
        raise ValueError(blocked)

    catalog = exp.get("elements") or []
    user_intent = intent or exp.get("intent") or "smoke test"

    system = load_prompt("qa-designer")
    payload = {
        "intent": user_intent,
        "exploration_id": exploration_id,
        "base_url": exp["base_url"],
        "pages_visited": exp.get("pages_visited"),
        "elements": catalog,
        "exploration_log": exp.get("exploration_log"),
    }

    cases_raw: list[dict[str, Any]] = []
    llm_error: Exception | None = None
    model = qa_llm_model()
    try:
        log.info("qa-designer LLM call model=%s exploration=%s", model, exploration_id[:8])
        reply = sync_chat_text(
            system=system,
            user=json.dumps(payload, ensure_ascii=False),
            max_tokens=4096,
            temperature=0.2,
            model=model,
        )
        match = re.search(r"\{[\s\S]*\}", reply)
        if match:
            data = json.loads(match.group())
            cases_raw = data.get("cases") or data.get("test_cases") or []
        if not cases_raw and "[" in reply:
            arr = re.search(r"\[[\s\S]*\]", reply)
            if arr:
                cases_raw = json.loads(arr.group())
    except Exception as exc:
        llm_error = exc
        log.warning("LLM design failed: %s", exc)

    use_fallback = False
    if not cases_raw:
        if llm_error:
            cases_raw = _fallback_cases_from_exploration(exp, user_intent)
            use_fallback = True
            if not cases_raw:
                raise ValueError(
                    f"LLM недоступний (model={model}): {llm_error}. "
                    "Перевірте /api/llm/status та LLM_BASE_URL/LLM_MODEL у .env."
                ) from llm_error
        else:
            raise ValueError(
                "LLM не згенерував кейси з exploration evidence — уточніть intent або повторіть explore"
            )

    created: list[dict[str, Any]] = []
    for raw in cases_raw:
        steps = _validate_steps(raw.get("steps") or [], exploration_id, catalog)
        if not steps:
            continue
        case = store.create_case(
            exp["project_id"],
            raw.get("title") or "Generated case",
            description=raw.get("description") or "",
            priority=raw.get("priority") or "P1",
            preconditions=raw.get("preconditions") or "",
            steps=steps,
            expected_result=raw.get("expected_result") or "",
            source="ai-fallback" if use_fallback else "ai",
            status="draft" if use_fallback else "ready",
            exploration_id=exploration_id,
        )
        created.append(case)
        qa_events.publish_sync(
            {
                "type": "case_generated",
                "project_id": exp["project_id"],
                "case_id": case["id"],
                "case_title": case.get("title"),
                "summary": case.get("title"),
                "exploration_id": exploration_id,
            }
        )

    if not created:
        raise ValueError("Не вдалося зберегти жодного кейса з verified кроками")
    return created
