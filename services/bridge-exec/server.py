#!/usr/bin/env python3
"""Bridge Exec FastMCP server — sandboxed command execution."""
from __future__ import annotations

import os
import sys
from pathlib import Path

# Allow importing shared sandbox runner
_ROOT = Path(os.environ.get("SANDBOX_SHARED", "/app/sandbox-shared"))
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from mcp.server.fastmcp import FastMCP
from sandbox.runner import is_critical_command
from sandbox.runner import parse_command as parse_cmd
from sandbox.runner import run_command as exec_command
from sandbox.runner import run_script as exec_script
from sandbox.runner import run_tests as exec_tests

WORKSPACE = Path(os.environ.get("HIVEADE_WORKSPACE", "/workspace"))
mcp = FastMCP("bridge-exec")


def _cwd(cwd: str | None) -> str:
    if not cwd or cwd == ".":
        return str(WORKSPACE.resolve())
    base = WORKSPACE.resolve()
    target = (WORKSPACE / cwd).resolve()
    if not str(target).startswith(str(base)):
        raise ValueError(f"cwd escapes workspace: {cwd}")
    return str(target)


@mcp.tool()
def run_command(cmd: str, cwd: str | None = None, timeout: int = 60) -> str:
    """Run an allowlisted shell command in sandbox (critical commands need HITL)."""
    work = _cwd(cwd)
    parts = parse_cmd(cmd)
    if is_critical_command(parts):
        return (
            "ERROR: critical command requires HITL approval via orchestrator. "
            f"Command: {cmd}"
        )
    result = exec_command(cmd, work, timeout=min(timeout, 120))
    return result.to_text()


@mcp.tool()
def run_script(code: str, language: str = "python", cwd: str | None = None, timeout: int = 60) -> str:
    """Write and execute a script in the sandbox; returns JSON {exit_code, stdout, stderr}.

    Use this to compute, analyze data, or verify hypotheses by running code.
    Supported languages: python, javascript (node), bash. The script runs in
    the workspace sandbox; print results to stdout.
    """
    work = _cwd(cwd)
    result = exec_script(language, code, work, timeout=min(timeout, 120))
    return result.to_text()


@mcp.tool()
def run_tests(suite: str = "auto", cwd: str | None = None) -> str:
    """Run project tests (pytest or npm test) in sandbox."""
    work = _cwd(cwd)
    result = exec_tests(suite, work)
    return result.to_text()


@mcp.tool()
def start_server(cmd: str, port: int | None = None, cwd: str | None = None, name: str = "") -> str:
    """Start a long-running dev server in the background (e.g. `python -m http.server`).

    Use this INSTEAD of run_command for servers and watchers that never exit.
    The server must listen on 0.0.0.0 and on a port from the published range
    7500-7509 (omit `port` to auto-pick a free one; literal `$PORT` in cmd is
    expanded to the chosen port; env PORT is also set). Returns JSON with
    server_id and url — on Railway a public proxy URL (/api/sandbox/preview/…),
    locally http://localhost:<port>. For static http.server, url includes the
    entry HTML path when there is no index.html. Give the user only the url field.
    """
    return "ERROR: start_server is executed by the orchestrator"


@mcp.tool()
def stop_server(server_id: str) -> str:
    """Stop a background server started with start_server."""
    return "ERROR: stop_server is executed by the orchestrator"


@mcp.tool()
def list_servers() -> str:
    """List running dev servers and HTML web apps (games, calculators).

    Returns JSON {servers: [...], artifacts: [...]}.
    servers — background processes (start_server); artifacts — render_web_app previews.
    """
    return "ERROR: list_servers is executed by the orchestrator"


@mcp.tool()
def get_server_logs(server_id: str, tail_chars: int = 4000) -> str:
    """Get recent stdout/stderr of a background server (for debugging startup)."""
    return "ERROR: get_server_logs is executed by the orchestrator"


@mcp.tool()
def init_web_app_project(
    slug: str,
    type: str = "app-generic",
    title: str = "",
    app_id: str = "",
) -> str:
    """Create apps/{slug}/ workspace project from scaffold (multi-file HTML app/game)."""
    return "ERROR: init_web_app_project is executed by the orchestrator"


@mcp.tool()
def bundle_web_app(app_id: str) -> str:
    """Bundle apps/{slug}/src into HTML artifact preview. Returns url + verified."""
    return "ERROR: bundle_web_app is executed by the orchestrator"


@mcp.tool()
def get_web_app(app_id: str, path: str = "", offset: int = 0, limit: int = 8000) -> str:
    """Read project source file or bundled artifact HTML."""
    return "ERROR: get_web_app is executed by the orchestrator"


@mcp.tool()
def verify_web_app(app_id: str) -> str:
    """Run Playwright smoke tests on app artifact."""
    return "ERROR: verify_web_app is executed by the orchestrator"


@mcp.tool()
def list_web_app_projects() -> str:
    """List workspace web-app projects and active artifact previews."""
    return "ERROR: list_web_app_projects is executed by the orchestrator"


@mcp.tool()
def stop_web_app(app_id: str) -> str:
    """Stop an HTML artifact preview (render_web_app). Same as deleting the snapshot."""
    return "ERROR: stop_web_app is executed by the orchestrator"


@mcp.tool()
def patch_web_app(
    app_id: str,
    search: str,
    replace: str,
    title: str = "",
) -> str:
    """Patch stored HTML artifact (search/replace). Prefer over full render_web_app when fixing bugs."""
    return "ERROR: patch_web_app is executed by the orchestrator"


@mcp.tool()
def render_web_app(
    html: str,
    title: str = "",
    app_id: str = "",
) -> str:
    """Publish a single-file HTML web app for instant iframe preview (Tailwind CDN + vanilla JS).

    Returns JSON {app_id, url, title}. Use for quick demos; for npm projects use start_server instead.
    """
    return "ERROR: render_web_app is executed by the orchestrator"


@mcp.tool()
def git_push(cwd: str | None = None) -> str:
    """Git push (critical — requires HITL via orchestrator)."""
    return "ERROR: git_push requires HITL approval via orchestrator"


@mcp.tool()
def git_merge(branch: str, cwd: str | None = None) -> str:
    """Git merge branch (critical — requires HITL via orchestrator)."""
    return f"ERROR: git_merge({branch}) requires HITL approval via orchestrator"


if __name__ == "__main__":
    mcp.run()
