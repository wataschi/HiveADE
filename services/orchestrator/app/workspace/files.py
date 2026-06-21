"""Local workspace file operations (worktree-aware)."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from app.workspace.write_guard import workspace_write_blocked


def safe_path(root: Path, rel: str) -> Path:
    base = root.resolve()
    target = (root / rel).resolve()
    if not str(target).startswith(str(base)):
        raise ValueError(f"path escapes workspace: {rel}")
    return target


def list_files(root: Path, glob_pattern: str = "**/*") -> str:
    root.mkdir(parents=True, exist_ok=True)
    paths: list[str] = []
    for p in sorted(root.glob(glob_pattern)):
        if not p.is_file():
            continue
        rel = p.relative_to(root)
        if any(part.startswith(".") for part in rel.parts):
            continue
        paths.append(rel.as_posix())
    return "\n".join(paths) if paths else "(empty)"


def read_file(root: Path, path: str) -> str:
    target = safe_path(root, path)
    if not target.is_file():
        return f"ERROR: file not found: {path}"
    return target.read_text(encoding="utf-8", errors="replace")


def read_file_range(root: Path, path: str, offset: int = 0, limit: int = 4000) -> str:
    """Read a slice of a file; returns JSON with content, total_chars, truncated."""
    import json

    target = safe_path(root, path)
    if not target.is_file():
        return json.dumps({"error": f"file not found: {path}"}, ensure_ascii=False)
    text = target.read_text(encoding="utf-8", errors="replace")
    start = max(0, int(offset))
    end = start + max(1, int(limit))
    chunk = text[start:end]
    payload = {
        "path": path,
        "offset": start,
        "limit": int(limit),
        "content": chunk,
        "total_chars": len(text),
        "truncated": end < len(text),
    }
    return json.dumps(payload, ensure_ascii=False)


def patch_file(root: Path, path: str, search: str, replace: str) -> str:
    """Exact block replace; fails if search missing or ambiguous."""
    blocked = workspace_write_blocked(path, replace)
    if blocked:
        return blocked
    target = safe_path(root, path)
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


def write_file(root: Path, path: str, content: str) -> str:
    blocked = workspace_write_blocked(path, content)
    if blocked:
        return blocked
    target = safe_path(root, path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return f"wrote {path} ({len(content.encode('utf-8'))} bytes)"


def delete_file(root: Path, path: str) -> str:
    """Delete a workspace file or directory (recursive for folders)."""
    rel = (path or "").strip().replace("\\", "/").strip("/")
    if not rel:
        return "ERROR: path is empty"
    target = safe_path(root, rel)
    if not target.exists():
        return f"ERROR: path not found: {path}"
    if target.resolve() == root.resolve():
        return "ERROR: cannot delete workspace root"
    if target.is_dir():
        shutil.rmtree(target)
        return f"deleted directory {rel}"
    target.unlink()
    return f"deleted {rel}"


def search_code(root: Path, query: str, path: str = ".") -> str:
    search_root = safe_path(root, path)
    if not search_root.exists():
        return f"ERROR: path not found: {path}"
    try:
        proc = subprocess.run(
            ["rg", "-n", "-i", "--max-count", "50", query, str(search_root)],
            capture_output=True,
            text=True,
            timeout=30,
            cwd=str(root),
        )
        out = proc.stdout.strip()
        return out if out else "(no matches)"
    except FileNotFoundError:
        hits: list[str] = []
        q = query.lower()
        base = search_root if search_root.is_dir() else search_root.parent
        for p in base.rglob("*"):
            if not p.is_file():
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for i, line in enumerate(text.splitlines(), 1):
                if q in line.lower():
                    rel = p.relative_to(root)
                    hits.append(f"{rel}:{i}:{line.strip()[:200]}")
                    if len(hits) >= 50:
                        return "\n".join(hits)
        return "\n".join(hits) if hits else "(no matches)"


def get_diff(root: Path, path: str = ".") -> str:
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
    out = proc.stdout.strip()
    return out if out else "(no diff)"


def execute_workspace_tool(root: Path, tool_name: str, args: dict) -> str:
    if tool_name == "list_files":
        return list_files(root, args.get("glob_pattern", "**/*"))
    if tool_name == "read_file":
        return read_file(root, args["path"])
    if tool_name == "read_file_range":
        return read_file_range(
            root,
            args["path"],
            offset=int(args.get("offset", 0)),
            limit=int(args.get("limit", 4000)),
        )
    if tool_name == "patch_file":
        return patch_file(root, args["path"], args.get("search", ""), args.get("replace", ""))
    if tool_name == "write_file":
        return write_file(root, args["path"], args.get("content", ""))
    if tool_name == "delete_file":
        return delete_file(root, args["path"])
    if tool_name == "search_code":
        return search_code(root, args["query"], args.get("path", "."))
    if tool_name == "get_diff":
        return get_diff(root, args.get("path", "."))
    raise KeyError(tool_name)
