"""Sandbox script execution API — кнопка «Запустити» на кодових блоках у чаті."""
from __future__ import annotations

import json

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app.config import settings
from app.logging.structured import log_event, sanitize_sandbox_output
from app.sandbox.artifacts import artifact_csp_header, artifact_store
from app.sandbox.processes import is_directory_listing, process_manager, resolve_static_entry_path
from app.sandbox.runner import normalize_script_language, run_script

router = APIRouter()

MAX_CODE_CHARS = 200_000
_PREVIEW_TIMEOUT = 60.0
_HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "host",
        "content-length",
    }
)


class RunScriptBody(BaseModel):
    language: str = "python"
    code: str = Field(min_length=1, max_length=MAX_CODE_CHARS)
    timeout: int = 60


class StartServerBody(BaseModel):
    cmd: str = Field(min_length=1, max_length=2000)
    cwd: str | None = None
    port: int | None = Field(default=None, ge=7500, le=7509)
    name: str = Field(default="", max_length=120)


class RenderArtifactBody(BaseModel):
    app_id: str = Field(default="", max_length=64, pattern=r"^[a-zA-Z0-9_-]*$")
    html: str = Field(min_length=1, max_length=500_000)
    title: str = Field(default="", max_length=120)


@router.post("/run")
def run_script_endpoint(body: RunScriptBody):
    """Виконати скрипт із чату в sandbox (process або docker — за SANDBOX_MODE)."""
    if normalize_script_language(body.language) is None:
        raise HTTPException(400, f"unsupported language: {body.language}")
    timeout = max(1, min(body.timeout, 120))
    # sync-ендпоінт: FastAPI виконує його в threadpool, event loop не блокується
    result = run_script(body.language, body.code, settings.hiveade_workspace, timeout=timeout)
    log_event(
        "chat_script_run",
        language=body.language,
        exit_code=result.exit_code,
        code_chars=len(body.code),
    )
    return {
        "exit_code": result.exit_code,
        "stdout": sanitize_sandbox_output(result.stdout),
        "stderr": sanitize_sandbox_output(result.stderr),
        "command": result.command,
    }


# ── Фонові dev-сервери (запущені агентом через start_server) ────────


@router.get("/servers")
def list_servers():
    from app.sandbox.artifacts import artifact_store

    return {"servers": process_manager.list(), "artifacts": artifact_store.list_active()}


@router.post("/servers/start")
def start_server(body: StartServerBody):
    """Запуск dev-сервера з UI (▶ у чаті після зупинки або перезапуск)."""
    from app.sandbox.processes import execute_server_tool

    raw = execute_server_tool(
        "start_server",
        {
            "cmd": body.cmd,
            "cwd": body.cwd or "",
            "port": body.port,
            "name": body.name,
        },
    )
    if not raw.startswith("{"):
        raise HTTPException(400, raw)
    result = json.loads(raw)
    if result.get("error"):
        raise HTTPException(400, str(result["error"]))
    log_event("server_started_via_api", server_id=result.get("server_id"))
    return result


@router.delete("/servers/{server_id}")
def stop_server(server_id: str):
    result = process_manager.stop(server_id)
    if "error" in result:
        raise HTTPException(404, result["error"])
    log_event("server_stopped_via_api", server_id=server_id)
    return result


@router.get("/servers/{server_id}/logs")
def server_logs(server_id: str, tail_chars: int = 4000):
    result = process_manager.logs(server_id, tail_chars=min(tail_chars, 16_000))
    if "error" in result:
        raise HTTPException(404, result["error"])
    return result


@router.api_route(
    "/preview/{server_id}",
    methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
@router.api_route(
    "/preview/{server_id}/",
    methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
@router.api_route(
    "/preview/{server_id}/{path:path}",
    methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
async def preview_server(server_id: str, request: Request, path: str = ""):
    """Reverse proxy до фонового dev-сервера (Railway: один публічний порт).

    Дозволено лише на керовані процеси з process_manager — без довільних URL (SSRF).
    """
    proc = process_manager.get(server_id)
    if proc is None:
        raise HTTPException(404, f"unknown server_id: {server_id}")
    if not proc.running:
        raise HTTPException(503, "server not running")

    upstream_path = path.lstrip("/")
    target = f"http://127.0.0.1:{proc.port}/{upstream_path}"
    if request.url.query:
        target = f"{target}?{request.url.query}"

    headers = {
        k: v
        for k, v in request.headers.items()
        if k.lower() not in _HOP_BY_HOP
    }
    body = await request.body()

    try:
        async with httpx.AsyncClient(follow_redirects=False, timeout=_PREVIEW_TIMEOUT) as client:
            upstream = await client.request(
                request.method,
                target,
                headers=headers,
                content=body if body else None,
            )
    except httpx.RequestError as exc:
        log_event("preview_proxy_error", server_id=server_id, target=target, error=str(exc))
        raise HTTPException(502, f"upstream unreachable: {exc}") from exc

    if (
        request.method == "GET"
        and not upstream_path
        and is_directory_listing(upstream.content, upstream.headers.get("content-type"))
    ):
        entry = resolve_static_entry_path(
            proc.cwd,
            " ".join(proc.command),
            name=proc.name,
        )
        if entry:
            redirect_path = f"/api/sandbox/preview/{server_id}/{entry}"
            if request.url.query:
                redirect_path = f"{redirect_path}?{request.url.query}"
            log_event("preview_redirect_entry", server_id=server_id, entry=entry)
            return RedirectResponse(redirect_path, status_code=302)

    resp_headers = {
        k: v for k, v in upstream.headers.items() if k.lower() not in _HOP_BY_HOP
    }
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        headers=resp_headers,
        media_type=upstream.headers.get("content-type"),
    )


# ── HTML artifacts (render_web_app) ─────────────────────────────────


@router.post("/artifacts")
def store_artifact(body: RenderArtifactBody):
    from app.sandbox.artifacts import execute_artifact_tool

    raw = execute_artifact_tool(
        "render_web_app",
        {
            "app_id": body.app_id or None,
            "html": body.html,
            "title": body.title,
        },
    )
    if not raw.startswith("{"):
        raise HTTPException(400, raw)
    result = json.loads(raw)
    if result.get("error"):
        raise HTTPException(400, str(result["error"]))
    return result


@router.get("/artifact/{app_id}")
@router.get("/artifact/{app_id}/")
def get_artifact(app_id: str):
    item = artifact_store.get(app_id)
    if item is None:
        raise HTTPException(404, f"unknown artifact: {app_id}")
    return Response(
        content=item.html.encode("utf-8"),
        media_type="text/html; charset=utf-8",
        headers={
            "Content-Security-Policy": artifact_csp_header(),
            "X-Frame-Options": "SAMEORIGIN",
            "Cache-Control": "no-store",
        },
    )


class VerifyArtifactBody(BaseModel):
    profile: str = Field(default="auto", max_length=64)


@router.post("/artifact/{app_id}/bundle")
@router.post("/artifact/{app_id}/bundle/")
def bundle_artifact(app_id: str):
    raise HTTPException(410, "HTML artifact pipeline removed; use run_script for scripts")


@router.post("/artifact/{app_id}/verify")
@router.post("/artifact/{app_id}/verify/")
def verify_artifact(app_id: str, body: VerifyArtifactBody | None = None):
    raise HTTPException(410, "HTML artifact pipeline removed")


@router.delete("/artifact/{app_id}")
@router.delete("/artifact/{app_id}/")
def delete_artifact(app_id: str):
    """Зупинити HTML artifact — видалити snapshot (кнопка ▶ перестає працювати)."""
    if not artifact_store.delete(app_id):
        raise HTTPException(404, f"unknown artifact: {app_id}")
    log_event("artifact_deleted", app_id=app_id)
    return {"deleted": True, "app_id": app_id}
