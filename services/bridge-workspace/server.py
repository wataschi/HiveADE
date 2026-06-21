#!/usr/bin/env python3
"""Bridge Workspace FastMCP server — file tools for agents."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from mcp.server.fastmcp import FastMCP

WORKSPACE = Path(os.environ.get("HIVEADE_WORKSPACE", "/workspace"))
mcp = FastMCP("bridge-workspace")


def _safe_path(rel: str) -> Path:
    base = WORKSPACE.resolve()
    target = (WORKSPACE / rel).resolve()
    if not str(target).startswith(str(base)):
        raise ValueError(f"path escapes workspace: {rel}")
    return target


@mcp.tool()
def list_files(glob_pattern: str = "**/*") -> str:
    """List files in workspace (relative paths)."""
    WORKSPACE.mkdir(parents=True, exist_ok=True)
    paths: list[str] = []
    for p in sorted(WORKSPACE.glob(glob_pattern)):
        if not p.is_file():
            continue
        rel = p.relative_to(WORKSPACE)
        if any(part.startswith(".") for part in rel.parts):
            continue
        paths.append(rel.as_posix())
    return "\n".join(paths) if paths else "(empty)"


@mcp.tool()
def read_file(path: str) -> str:
    """Read a workspace file by relative path."""
    target = _safe_path(path)
    if not target.is_file():
        return f"ERROR: file not found: {path}"
    return target.read_text(encoding="utf-8", errors="replace")


@mcp.tool()
def read_file_range(path: str, offset: int = 0, limit: int = 4000) -> str:
    """Read a slice of a workspace file (offset/limit in characters)."""
    import json

    target = _safe_path(path)
    if not target.is_file():
        return json.dumps({"error": f"file not found: {path}"}, ensure_ascii=False)
    text = target.read_text(encoding="utf-8", errors="replace")
    start = max(0, int(offset))
    end = start + max(1, int(limit))
    chunk = text[start:end]
    return json.dumps(
        {
            "path": path,
            "offset": start,
            "limit": int(limit),
            "content": chunk,
            "total_chars": len(text),
            "truncated": end < len(text),
        },
        ensure_ascii=False,
    )


@mcp.tool()
def patch_file(path: str, search: str, replace: str) -> str:
    """Replace an exact block in a file (semantic patch). Fails if search is missing or ambiguous."""
    target = _safe_path(path)
    if not target.is_file():
        return f"ERROR: file not found: {path}"
    text = target.read_text(encoding="utf-8", errors="replace")
    if not search:
        return "ERROR: search block is empty"
    count = text.count(search)
    if count == 0:
        return "ERROR: search block not found in file"
    if count > 1:
        return f"ERROR: search block is ambiguous ({count} matches); provide more context"
    updated = text.replace(search, replace, 1)
    target.write_text(updated, encoding="utf-8")
    return f"patched {path} ({len(search)} -> {len(replace)} chars)"


@mcp.tool()
def write_file(path: str, content: str) -> str:
    """Write program code, scripts, or project config to workspace.

    NOT for skills, lessons, research notes, or markdown knowledge — use create_note in Memory instead."""
    target = _safe_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return f"wrote {path} ({len(content.encode('utf-8'))} bytes)"


@mcp.tool()
def delete_file(path: str) -> str:
    """Delete a workspace file or directory (recursive for folders; requires HITL approval)."""
    import shutil

    rel = (path or "").strip().replace("\\", "/").strip("/")
    if not rel:
        return "ERROR: path is empty"
    target = _safe_path(rel)
    if not target.exists():
        return f"ERROR: path not found: {path}"
    if target.resolve() == WORKSPACE.resolve():
        return "ERROR: cannot delete workspace root"
    if target.is_dir():
        shutil.rmtree(target)
        return f"deleted directory {rel}"
    target.unlink()
    return f"deleted {rel}"


@mcp.tool()
def search_code(query: str, path: str = ".") -> str:
    """Search code in workspace using ripgrep (case-insensitive)."""
    root = _safe_path(path)
    if not root.exists():
        return f"ERROR: path not found: {path}"
    try:
        proc = subprocess.run(
            ["rg", "-n", "-i", "--max-count", "50", query, str(root)],
            capture_output=True,
            text=True,
            timeout=30,
            cwd=str(WORKSPACE),
        )
    except FileNotFoundError:
        hits: list[str] = []
        q = query.lower()
        search_root = root if root.is_dir() else root.parent
        for p in search_root.rglob("*"):
            if not p.is_file() or p.suffix not in {".py", ".md", ".js", ".ts", ".json", ".svelte"}:
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for i, line in enumerate(text.splitlines(), 1):
                if q in line.lower():
                    rel = p.relative_to(WORKSPACE)
                    hits.append(f"{rel}:{i}:{line.strip()[:200]}")
                    if len(hits) >= 50:
                        break
            if len(hits) >= 50:
                break
        return "\n".join(hits) if hits else "(no matches)"
    out = proc.stdout.strip()
    return out if out else "(no matches)"


@mcp.tool()
def get_diff(path: str = ".") -> str:
    """Show git diff for path in workspace."""
    root = WORKSPACE.resolve()
    try:
        proc = subprocess.run(
            ["git", "diff", "--", path],
            capture_output=True,
            text=True,
            timeout=30,
            cwd=str(root),
        )
    except FileNotFoundError:
        return "ERROR: git not available"
    if proc.returncode not in (0, 1):
        return proc.stderr.strip() or "ERROR: git diff failed"
    out = proc.stdout.strip()
    return out if out else "(no diff)"


if __name__ == "__main__":
    mcp.run()
