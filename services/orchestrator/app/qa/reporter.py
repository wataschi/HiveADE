"""QA run report generation."""
from __future__ import annotations

from typing import Any

from app.qa import store


def build_run_summary(run_id: str) -> dict[str, Any]:
    run = store.get_run(run_id)
    if not run:
        return {}
    items = run.get("items") or []
    passed = sum(1 for i in items if i["status"] == "passed")
    failed = sum(1 for i in items if i["status"] == "failed")
    total = len(items)
    return {
        "run_id": run_id,
        "state": run["state"],
        "environment": run["environment"],
        "base_url": run["base_url"],
        "passed": passed,
        "failed": failed,
        "total": total,
        "items": items,
    }


def run_summary_html(run_id: str) -> str:
    summary = build_run_summary(run_id)
    if not summary:
        return "<p>Run not found</p>"
    rows = ""
    for item in summary.get("items") or []:
        case = store.get_case(item["case_id"]) or {}
        rows += f"<tr><td>{case.get('title', item['case_id'])}</td><td>{item['status']}</td><td>{item.get('llm_verdict', '')}</td></tr>"
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>QA Run {run_id[:8]}</title></head>
<body>
<h1>QA Run Report</h1>
<p>State: {summary['state']} | Passed: {summary['passed']}/{summary['total']}</p>
<table border="1"><tr><th>Case</th><th>Status</th><th>LLM</th></tr>{rows}</table>
</body></html>"""
