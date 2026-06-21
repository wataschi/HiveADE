#!/usr/bin/env python3
"""HiveSpan research-pipeline E2E test (API structure; повний LLM-прогін опційно).

Запуск:
    python scripts/research_pipeline_test.py                  # структурні перевірки API
    RUN_RESEARCH_E2E_LLM=1 python scripts/research_pipeline_test.py   # + повний прогін з LLM
"""
from __future__ import annotations

import os
import sys
import time

import httpx

BASE = os.environ.get("HIVEADE_URL", "http://127.0.0.1:8000")
POLL_TIMEOUT_S = int(os.environ.get("RESEARCH_E2E_TIMEOUT", "1800"))

_RESEARCH_PHASES = {
    "intake", "planning", "information_retrieval", "deep_analysis",
    "hypothesis_testing", "verification_evidence", "synthesis",
    "verification_claims", "knowledge_organization", "evaluate_convergence",
    "iterative_deepening", "final_report", "hitl", "done", "failed", "cancelled",
}


def main() -> int:
    errors: list[str] = []
    with httpx.Client(base_url=BASE, timeout=120.0) as client:
        r = client.get("/health")
        if r.status_code != 200:
            errors.append(f"health: {r.status_code}")

        r = client.get("/api/pipeline/nonexistent/status")
        if r.status_code != 404:
            errors.append(f"pipeline 404 expected, got {r.status_code}")

        # Невідомий mode не має ламати start (трактується бекендом як simple/research)
        if os.environ.get("RUN_RESEARCH_E2E_LLM") != "1":
            print("RESEARCH E2E: structural checks only (set RUN_RESEARCH_E2E_LLM=1 for full run)")
        else:
            r = client.post(
                "/api/pipeline/start",
                json={"goal": "What is the current LTS version of Node.js and when does its support end?", "mode": "research"},
                timeout=600.0,
            )
            if r.status_code >= 400:
                errors.append(f"research start: {r.status_code} {r.text}")
            else:
                data = r.json()
                pid = data.get("pipeline_id")
                if not pid:
                    errors.append("pipeline_id missing")
                if data.get("mode") != "research":
                    errors.append(f"mode expected research, got {data.get('mode')}")
                if data.get("iteration") is None:
                    errors.append("iteration missing in research response")

                # Полінг до завершення
                deadline = time.time() + POLL_TIMEOUT_S
                final = None
                while time.time() < deadline:
                    s = client.get(f"/api/pipeline/{pid}/status")
                    if s.status_code != 200:
                        errors.append(f"status: {s.status_code}")
                        break
                    final = s.json()
                    phase = final.get("phase")
                    if phase not in _RESEARCH_PHASES:
                        errors.append(f"unknown phase: {phase}")
                        break
                    print(
                        f"  phase={phase} state={final.get('state')} "
                        f"iter={final.get('iteration')} score={final.get('convergence_score')}"
                    )
                    if final.get("state") in ("done", "failed", "cancelled", "awaiting_hitl"):
                        break
                    time.sleep(10)

                if final:
                    if final.get("state") == "failed":
                        errors.append("research pipeline failed")
                    if final.get("state") == "done":
                        if not final.get("reviewer_output"):
                            errors.append("final report (reviewer_output) is empty")
                        score = final.get("convergence_score")
                        if not isinstance(score, (int, float)):
                            errors.append(f"convergence_score missing: {score}")
                        viz = final.get("viz") or {}
                        if not viz.get("convergence_trend"):
                            errors.append("viz.convergence_trend is empty")

    if errors:
        print("RESEARCH E2E FAIL")
        for e in errors:
            print("-", e)
        return 1
    print("RESEARCH E2E OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
