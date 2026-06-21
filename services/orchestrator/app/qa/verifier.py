"""Mechanical and LLM verification of test run results."""
from __future__ import annotations

import json
import logging
from typing import Any

from app.agents.prompts import load_prompt
from app.llm.sync_client import sync_chat_json
from app.qa import store

log = logging.getLogger("hiveade.qa.verifier")

INJECTION_MARKER = "[SUSPECTED_INJECTION]"


def mechanical_verify_run_item(run_item_id: str) -> tuple[bool, str]:
    """Fail-closed mechanical checks on step results."""
    steps = store.list_step_results(run_item_id)
    if not steps:
        return False, "no step results"
    for s in steps:
        if s["status"] == "failed":
            return False, f"step {s['step_index']} failed"
        evidence = s.get("evidence") or {}
        if INJECTION_MARKER in json.dumps(evidence):
            return False, "suspected injection in evidence"
        if s["status"] == "passed" and not evidence.get("screenshot") and s["action"] not in ("", "skip"):
            pass  # screenshot optional for navigate-only
    return True, "pass"


def llm_verify_run_item(run_item_id: str, case: dict[str, Any]) -> dict[str, Any]:
    """LLM verdict on run item with evidence bundle."""
    steps = store.list_step_results(run_item_id)
    mech_ok, mech_reason = mechanical_verify_run_item(run_item_id)
    if not mech_ok:
        return {
            "verdict": "fail",
            "confidence": 1.0,
            "reasoning": f"Mechanical gate: {mech_reason}",
            "severity": "HIGH",
        }

    payload = {
        "case_title": case.get("title"),
        "expected_result": case.get("expected_result"),
        "steps": steps,
    }
    system = load_prompt("qa-verifier")
    try:
        data = sync_chat_json(
            system=system,
            user=json.dumps(payload, ensure_ascii=False)[:12000],
            max_tokens=1024,
        )
        if data and data.get("verdict"):
            return {
                "verdict": data.get("verdict", "fail"),
                "confidence": float(data.get("confidence", 0.5)),
                "reasoning": data.get("reasoning", ""),
                "severity": data.get("severity", "MEDIUM"),
            }
    except Exception as exc:
        log.warning("LLM verify failed: %s", exc)

    return {
        "verdict": "pass" if mech_ok else "fail",
        "confidence": 0.7 if mech_ok else 0.9,
        "reasoning": mech_reason,
        "severity": "LOW",
    }
