"""QA panel REST API — projects, cases, suites, explorations, runs."""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.bookmarks.url_guard import UrlValidationError
from app.qa import store
from app.qa.designer import generate_cases_from_exploration
from app.qa.events import qa_events, sse_format
from app.qa.explorer import resume_with_credentials
from app.qa.explore_worker import start_exploration_background
from app.qa.pipeline.state_machine import cancel_run, start_run_background
from app.qa.reporter import run_summary_html

router = APIRouter()

store.init_db()


# --- Request models ---


class ProjectCreate(BaseModel):
    name: str
    base_url_test: str
    base_url_prod: str = ""
    allowed_hosts: list[str] = Field(default_factory=list)
    config: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)


class ProjectUpdate(BaseModel):
    name: str | None = None
    base_url_test: str | None = None
    base_url_prod: str | None = None
    allowed_hosts: list[str] | None = None
    config: dict[str, Any] | None = None
    tags: list[str] | None = None
    auth_profile_id: str | None = None


class CaseCreate(BaseModel):
    project_id: str
    title: str
    description: str = ""
    priority: str = "P1"
    type: str = "hybrid"
    preconditions: str = ""
    steps: list[dict[str, Any]] = Field(default_factory=list)
    expected_result: str = ""
    tags: list[str] = Field(default_factory=list)
    status: str = "draft"


class CaseUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    priority: str | None = None
    type: str | None = None
    preconditions: str | None = None
    steps: list[dict[str, Any]] | None = None
    expected_result: str | None = None
    tags: list[str] | None = None
    status: str | None = None


class SuiteCreate(BaseModel):
    project_id: str
    name: str
    description: str = ""
    strategy: str = "custom"
    items: list[dict[str, Any]] = Field(default_factory=list)


class SuiteUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    strategy: str | None = None


class SuiteItemsUpdate(BaseModel):
    items: list[dict[str, Any]]


class ExplorationStart(BaseModel):
    project_id: str
    intent: str
    environment: str = "test"


class CredentialsSubmit(BaseModel):
    username: str
    password: str
    save_profile: bool = False
    profile_name: str = "default"


class GenerateRequest(BaseModel):
    exploration_id: str
    intent: str = ""


class RunStart(BaseModel):
    project_id: str
    environment: str = "test"
    suite_id: str | None = None
    case_id: str | None = None


def _url_error(exc: Exception) -> HTTPException:
    return HTTPException(400, str(exc))


def _event_matches_project(event: dict[str, Any], project_id: str | None) -> bool:
    if not project_id:
        return True
    ev_pid = event.get("project_id")
    if ev_pid is None and event.get("exploration_id"):
        exp = store.get_exploration(str(event["exploration_id"]))
        ev_pid = exp.get("project_id") if exp else None
    return ev_pid in (None, project_id)


# --- Activity & SSE ---


@router.get("/activity")
async def get_activity(
    limit: int = 20,
    project_id: str | None = None,
):
    return {"events": store.get_activity_feed(limit=limit, project_id=project_id)}


@router.get("/runs/history")
async def run_history(
    limit: int = 50,
    project_id: str | None = None,
    status: str | None = None,
    environment: str | None = None,
):
    return {
        "items": store.get_run_history(
            limit=limit,
            project_id=project_id,
            status=status,
            environment=environment,
        )
    }


@router.get("/events/stream")
async def events_stream(project_id: str | None = None):
    queue = qa_events.subscribe()

    async def gen():
        try:
            initial = store.get_activity_feed(limit=5, project_id=project_id)
            yield sse_format({"type": "init", "events": initial})
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=25.0)
                    if not _event_matches_project(event, project_id):
                        continue
                    yield sse_format(event)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            qa_events.unsubscribe(queue)

    return StreamingResponse(gen(), media_type="text/event-stream")


# --- Projects ---


@router.get("/projects")
async def list_projects():
    return {"projects": store.list_projects()}


@router.post("/projects")
async def create_project(body: ProjectCreate):
    try:
        p = store.create_project(
            body.name,
            body.base_url_test,
            base_url_prod=body.base_url_prod,
            allowed_hosts=body.allowed_hosts or None,
            config=body.config,
            tags=body.tags,
        )
        return p
    except UrlValidationError as exc:
        raise _url_error(exc) from exc


@router.get("/projects/{project_id}")
async def get_project(project_id: str):
    p = store.get_project(project_id)
    if not p:
        raise HTTPException(404, "project not found")
    return p


@router.patch("/projects/{project_id}")
async def update_project(project_id: str, body: ProjectUpdate):
    try:
        p = store.update_project(project_id, **body.model_dump(exclude_unset=True))
    except UrlValidationError as exc:
        raise _url_error(exc) from exc
    if not p:
        raise HTTPException(404, "project not found")
    return p


@router.delete("/projects/{project_id}")
async def delete_project(project_id: str):
    if not store.delete_project(project_id):
        raise HTTPException(404, "project not found")
    return {"ok": True}


# --- Cases ---


@router.get("/cases")
async def list_cases(
    project_id: str | None = None,
    status: str | None = None,
    limit: int = 500,
):
    return {"cases": store.list_cases(project_id=project_id, status=status, limit=limit)}


@router.post("/cases")
async def create_case(body: CaseCreate):
    try:
        return store.create_case(
            body.project_id,
            body.title,
            description=body.description,
            priority=body.priority,
            case_type=body.type,
            preconditions=body.preconditions,
            steps=body.steps,
            expected_result=body.expected_result,
            tags=body.tags,
            status=body.status,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/cases/{case_id}")
async def get_case(case_id: str):
    c = store.get_case(case_id)
    if not c:
        raise HTTPException(404, "case not found")
    return c


@router.patch("/cases/{case_id}")
async def update_case(case_id: str, body: CaseUpdate):
    c = store.update_case(case_id, **body.model_dump(exclude_unset=True))
    if not c:
        raise HTTPException(404, "case not found")
    return c


@router.delete("/cases/{case_id}")
async def delete_case(case_id: str):
    if not store.delete_case(case_id):
        raise HTTPException(404, "case not found")
    return {"ok": True}


# --- Suites ---


@router.get("/suites")
async def list_suites(project_id: str | None = None):
    return {"suites": store.list_suites(project_id=project_id)}


@router.post("/suites")
async def create_suite(body: SuiteCreate):
    return store.create_suite(
        body.project_id,
        body.name,
        description=body.description,
        strategy=body.strategy,
        items=body.items,
    )


@router.get("/suites/{suite_id}")
async def get_suite(suite_id: str):
    s = store.get_suite(suite_id)
    if not s:
        raise HTTPException(404, "suite not found")
    return s


@router.patch("/suites/{suite_id}")
async def update_suite(suite_id: str, body: SuiteUpdate):
    s = store.update_suite(suite_id, **body.model_dump(exclude_unset=True))
    if not s:
        raise HTTPException(404, "suite not found")
    return s


@router.put("/suites/{suite_id}/items")
async def update_suite_items(suite_id: str, body: SuiteItemsUpdate):
    s = store.update_suite_items(suite_id, body.items)
    if not s:
        raise HTTPException(404, "suite not found")
    return s


@router.delete("/suites/{suite_id}")
async def delete_suite(suite_id: str):
    if not store.delete_suite(suite_id):
        raise HTTPException(404, "suite not found")
    return {"ok": True}


# --- Explorations ---


@router.post("/explorations")
async def start_exploration(body: ExplorationStart, request: Request):
    proj = store.get_project(body.project_id)
    if not proj:
        raise HTTPException(404, "project not found")
    base_url = store.resolve_base_url(proj, body.environment)
    try:
        store.cancel_active_explorations(body.project_id)
        exp = store.create_exploration(
            body.project_id,
            base_url,
            body.intent,
            environment=body.environment,
        )
    except UrlValidationError as exc:
        raise _url_error(exc) from exc

    host = getattr(request.app.state, "mcp", None)
    start_exploration_background(exp["id"], host)
    return exp


@router.get("/explorations")
async def list_explorations(
    project_id: str | None = None,
    limit: int = Query(10, ge=1, le=50),
    active_only: bool = False,
):
    return store.list_explorations(project_id, limit=limit, active_only=active_only)


@router.get("/explorations/{exploration_id}")
async def get_exploration(exploration_id: str):
    exp = store.get_exploration(exploration_id)
    if not exp:
        raise HTTPException(404, "exploration not found")
    return exp


@router.post("/explorations/{exploration_id}/credentials")
async def submit_credentials(exploration_id: str, body: CredentialsSubmit, request: Request):
    host = getattr(request.app.state, "mcp", None)
    try:
        return await asyncio.to_thread(
            resume_with_credentials,
            exploration_id,
            body.username,
            body.password,
            save_profile=body.save_profile,
            profile_name=body.profile_name,
            host=host,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/explorations/{exploration_id}/continue")
async def continue_exploration(exploration_id: str, request: Request):
    exp = store.get_exploration(exploration_id)
    if not exp:
        raise HTTPException(404, "exploration not found")
    if exp["state"] != "needs_credentials":
        host = getattr(request.app.state, "mcp", None)
        start_exploration_background(exploration_id, host)
    return exp


@router.get("/explorations/{exploration_id}/stream")
async def exploration_stream(exploration_id: str):
    queue = qa_events.subscribe()

    async def gen():
        try:
            exp = store.get_exploration(exploration_id)
            yield sse_format({"type": "snapshot", "exploration": exp})
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=20.0)
                    if event.get("exploration_id") != exploration_id:
                        continue
                    yield sse_format(event)
                    if event.get("type") in ("exploration_done", "exploration_failed", "needs_credentials"):
                        exp = store.get_exploration(exploration_id)
                        yield sse_format({"type": "snapshot", "exploration": exp})
                        if event.get("type") != "needs_credentials":
                            break
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            qa_events.unsubscribe(queue)

    return StreamingResponse(gen(), media_type="text/event-stream")


# --- Generation ---


@router.post("/generate")
async def generate_cases(body: GenerateRequest):
    exp = store.get_exploration(body.exploration_id)
    if not exp:
        raise HTTPException(404, "exploration not found")
    if exp["state"] != "completed":
        raise HTTPException(400, "exploration must be completed before generate")
    try:
        cases = generate_cases_from_exploration(body.exploration_id, body.intent)
        return {"cases": cases}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


# --- Runs ---


@router.post("/runs")
async def start_run(body: RunStart):
    if not body.suite_id and not body.case_id:
        raise HTTPException(400, "suite_id or case_id required")
    proj = store.get_project(body.project_id)
    if not proj:
        raise HTTPException(404, "project not found")
    base_url = store.resolve_base_url(proj, body.environment)
    run = store.create_run(
        body.project_id,
        base_url,
        environment=body.environment,
        suite_id=body.suite_id,
        case_id=body.case_id,
    )
    start_run_background(run["id"])
    return run


@router.get("/runs/{run_id}")
async def get_run(run_id: str):
    run = store.get_run(run_id)
    if not run:
        raise HTTPException(404, "run not found")
    return run


@router.get("/runs/{run_id}/report")
async def get_run_report(run_id: str, format: str = Query("html")):
    if format == "html":
        return StreamingResponse(
            iter([run_summary_html(run_id)]),
            media_type="text/html",
        )
    from app.qa.reporter import build_run_summary

    return build_run_summary(run_id)


@router.get("/runs/{run_id}/stream")
async def run_stream(run_id: str):
    queue = qa_events.subscribe()

    async def gen():
        try:
            run = store.get_run(run_id)
            yield sse_format({"type": "snapshot", "run": run})
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=20.0)
                    if event.get("run_id") != run_id:
                        continue
                    yield sse_format(event)
                    if event.get("type") == "run_finished":
                        run = store.get_run(run_id)
                        yield sse_format({"type": "snapshot", "run": run})
                        break
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            qa_events.unsubscribe(queue)

    return StreamingResponse(gen(), media_type="text/event-stream")


@router.post("/runs/{run_id}/cancel")
async def cancel_run_endpoint(run_id: str):
    if not cancel_run(run_id):
        raise HTTPException(404, "run not active")
    return {"ok": True}


@router.get("/run-items/{item_id}")
async def get_run_item_detail(item_id: str):
    item = store.get_run_item(item_id)
    if not item:
        raise HTTPException(404, "run item not found")
    case = store.get_case(item["case_id"])
    steps = store.list_step_results(item_id)
    return {"item": item, "case": case, "steps": steps}
