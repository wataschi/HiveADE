#!/usr/bin/env python3
"""Bridge QA FastMCP server — agent tools for test registry and runs."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

_APP_ROOT = Path(os.environ.get("HIVEADE_APP_ROOT", "/app"))
if _APP_ROOT.is_dir() and str(_APP_ROOT) not in sys.path:
    sys.path.insert(0, str(_APP_ROOT))

from mcp.server.fastmcp import FastMCP

from app.qa import store
from app.qa.designer import generate_cases_from_exploration
from app.qa.explorer import run_exploration
from app.qa.pipeline.state_machine import start_run_background

mcp = FastMCP("bridge-qa")
store.init_db()


@mcp.tool()
def list_qa_projects() -> str:
    """List all QA web projects."""
    projects = store.list_projects()
    if not projects:
        return "No QA projects."
    lines = [f"- {p['name']} ({p['id'][:8]}…) test={p['base_url_test']}" for p in projects]
    return "\n".join(lines)


@mcp.tool()
def list_test_cases(project_id: str, limit: int = 30) -> str:
    """List test cases for a QA project."""
    cases = store.list_cases(project_id=project_id, limit=limit)
    if not cases:
        return "No test cases."
    return "\n".join(
        f"- [{c['priority']}] {c['title']} ({c['status']}) id={c['id'][:8]}…"
        for c in cases
    )


@mcp.tool()
def create_test_case(
    project_id: str,
    title: str,
    steps_json: str = "[]",
    description: str = "",
    priority: str = "P1",
) -> str:
    """Create a manual test case. steps_json: JSON array of steps."""
    try:
        steps = json.loads(steps_json) if steps_json.strip() else []
    except json.JSONDecodeError:
        return "ERROR: invalid steps_json"
    try:
        c = store.create_case(
            project_id,
            title,
            description=description,
            priority=priority,
            steps=steps,
        )
        return f"Created case {c['id']}: {c['title']}"
    except ValueError as exc:
        return f"ERROR: {exc}"


@mcp.tool()
def start_exploration(project_id: str, intent: str, environment: str = "test") -> str:
    """Start live site exploration before generating test cases."""
    proj = store.get_project(project_id)
    if not proj:
        return "ERROR: project not found"
    base_url = store.resolve_base_url(proj, environment)
    exp = store.create_exploration(project_id, base_url, intent, environment=environment)
    run_exploration(exp["id"])
    exp = store.get_exploration(exp["id"])
    return json.dumps(
        {"exploration_id": exp["id"], "state": exp["state"], "elements": len(exp.get("elements") or [])},
        ensure_ascii=False,
    )


@mcp.tool()
def generate_test_cases(exploration_id: str, intent: str = "") -> str:
    """Generate grounded test cases from completed exploration."""
    try:
        cases = generate_cases_from_exploration(exploration_id, intent)
        return json.dumps(
            [{"id": c["id"], "title": c["title"], "grounding_score": c["grounding_score"]} for c in cases],
            ensure_ascii=False,
        )
    except ValueError as exc:
        return f"ERROR: {exc}"


@mcp.tool()
def start_qa_run(
    project_id: str,
    environment: str = "test",
    suite_id: str = "",
    case_id: str = "",
) -> str:
    """Start QA test run for suite or single case."""
    proj = store.get_project(project_id)
    if not proj:
        return "ERROR: project not found"
    sid = suite_id.strip() or None
    cid = case_id.strip() or None
    if not sid and not cid:
        return "ERROR: provide suite_id or case_id"
    run = store.create_run(
        project_id,
        store.resolve_base_url(proj, environment),
        environment=environment,
        suite_id=sid,
        case_id=cid,
        triggered_by="agent",
    )
    start_run_background(run["id"])
    return json.dumps({"run_id": run["id"], "state": run["state"]}, ensure_ascii=False)


@mcp.tool()
def get_qa_run_status(run_id: str) -> str:
    """Get QA run status and results."""
    run = store.get_run(run_id)
    if not run:
        return "ERROR: run not found"
    return json.dumps(
        {
            "id": run["id"],
            "state": run["state"],
            "summary": run.get("summary"),
            "items": run.get("items"),
        },
        ensure_ascii=False,
    )


if __name__ == "__main__":
    mcp.run()
