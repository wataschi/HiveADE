"""Kanban REST API — direct SQLite access for rich board data + DnD ordering.

The MCP server (bridge-kanban) shares the same SQLite file and is still used
by agents through MCP tools; this REST layer powers the web UI.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.config import settings

router = APIRouter()

COLUMNS = ("todo", "in_progress", "in_review", "complete")
LEGACY_COLUMNS = {"backlog": "todo", "review": "in_review", "done": "complete"}
COLUMN_TITLES = {
    "todo": "Todo",
    "in_progress": "In Progress",
    "in_review": "In Review",
    "complete": "Complete",
}
PRIORITIES = ("P0", "P1", "P2")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def _conn():
    path = Path(settings.kanban_db)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()


_CREATE_TASKS_SQL = """
CREATE TABLE tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    description TEXT DEFAULT '',
    priority TEXT NOT NULL CHECK(priority IN ('P0','P1','P2')),
    "column" TEXT NOT NULL CHECK("column" IN ('todo','in_progress','in_review','complete')),
    position REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
"""


def _init_db() -> None:
    with _conn() as con:
        row = con.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='tasks'"
        ).fetchone()
        if row is None:
            con.execute(_CREATE_TASKS_SQL)
            return
        if "backlog" in (row["sql"] or ""):
            # Legacy schema: old CHECK constraint — rebuild the table.
            cols = {r["name"] for r in con.execute("PRAGMA table_info(tasks)").fetchall()}
            pos_expr = "position" if "position" in cols else "id"
            con.execute("ALTER TABLE tasks RENAME TO tasks_legacy")
            con.execute(_CREATE_TASKS_SQL)
            con.execute(
                f"""
                INSERT INTO tasks (id, title, description, priority, "column", position, created_at, updated_at)
                SELECT id, title, description, priority,
                       CASE "column"
                           WHEN 'backlog' THEN 'todo'
                           WHEN 'review' THEN 'in_review'
                           WHEN 'done' THEN 'complete'
                           ELSE "column"
                       END,
                       {pos_expr}, created_at, updated_at
                FROM tasks_legacy
                """
            )
            con.execute("DROP TABLE tasks_legacy")
            return
        cols = {r["name"] for r in con.execute("PRAGMA table_info(tasks)").fetchall()}
        if "position" not in cols:
            con.execute("ALTER TABLE tasks ADD COLUMN position REAL NOT NULL DEFAULT 0")
        con.execute("UPDATE tasks SET position = id WHERE position = 0")


_init_db()


def _normalize_column(column: str) -> str:
    col = (column or "").strip().lower()
    col = LEGACY_COLUMNS.get(col, col)
    if col not in COLUMNS:
        raise HTTPException(400, f"column must be one of {COLUMNS}")
    return col


def _task_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "title": row["title"],
        "description": row["description"],
        "priority": row["priority"],
        "column": row["column"],
        "position": row["position"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _get_task(task_id: int) -> dict[str, Any]:
    with _conn() as con:
        row = con.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if not row:
        raise HTTPException(404, f"task #{task_id} not found")
    return _task_dict(row)


class TaskCreate(BaseModel):
    title: str
    description: str = ""
    priority: str = "P1"
    column: str = "todo"


class TaskUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    priority: str | None = None
    column: str | None = None


class TaskMove(BaseModel):
    column: str
    position: float | None = None
    before_id: int | None = None
    after_id: int | None = None


class ToolCall(BaseModel):
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class RunRequest(BaseModel):
    client_id: str = "default"


@router.get("/board")
async def list_board():
    with _conn() as con:
        rows = con.execute("SELECT * FROM tasks ORDER BY position, id").fetchall()
    columns = [
        {"id": c, "title": COLUMN_TITLES[c], "cards": []} for c in COLUMNS
    ]
    by_id = {c["id"]: c for c in columns}
    for row in rows:
        task = _task_dict(row)
        col = by_id.get(task["column"])
        if col:
            col["cards"].append(task)
    return {"columns": columns}


@router.get("/tasks")
async def list_tasks(column: str | None = None):
    with _conn() as con:
        if column:
            col = _normalize_column(column)
            rows = con.execute(
                "SELECT * FROM tasks WHERE column = ? ORDER BY position, id", (col,)
            ).fetchall()
        else:
            rows = con.execute("SELECT * FROM tasks ORDER BY column, position, id").fetchall()
    return {"tasks": [_task_dict(r) for r in rows]}


@router.get("/tasks/{task_id}")
async def get_task(task_id: int):
    return _get_task(task_id)


@router.post("/tasks")
async def create_task(body: TaskCreate):
    if body.priority not in PRIORITIES:
        raise HTTPException(400, f"priority must be one of {PRIORITIES}")
    col = _normalize_column(body.column)
    ts = _now()
    with _conn() as con:
        max_pos = con.execute(
            "SELECT COALESCE(MAX(position), 0) AS m FROM tasks WHERE column = ?", (col,)
        ).fetchone()["m"]
        cur = con.execute(
            """
            INSERT INTO tasks (title, description, priority, column, position, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (body.title, body.description, body.priority, col, max_pos + 1, ts, ts),
        )
        task_id = cur.lastrowid
    return {"id": task_id, "task_id": task_id, "result": f"created task #{task_id}"}


@router.patch("/tasks/{task_id}")
async def update_task(task_id: int, body: TaskUpdate):
    task = _get_task(task_id)
    updates: dict[str, Any] = {}
    if body.title is not None:
        updates["title"] = body.title
    if body.description is not None:
        updates["description"] = body.description
    if body.priority is not None:
        if body.priority not in PRIORITIES:
            raise HTTPException(400, f"priority must be one of {PRIORITIES}")
        updates["priority"] = body.priority
    if body.column is not None:
        col = _normalize_column(body.column)
        updates["column"] = col
        with _conn() as con:
            max_pos = con.execute(
                "SELECT COALESCE(MAX(position), 0) AS m FROM tasks WHERE column = ?", (col,)
            ).fetchone()["m"]
        updates["position"] = max_pos + 1
    if not updates:
        return {"result": "no changes", "task": task}
    updates["updated_at"] = _now()
    sets = ", ".join(f"{k} = ?" for k in updates)
    with _conn() as con:
        con.execute(f"UPDATE tasks SET {sets} WHERE id = ?", (*updates.values(), task_id))
    return {"result": f"task #{task_id} updated", "task": _get_task(task_id)}


@router.patch("/tasks/{task_id}/move")
async def move_task(task_id: int, body: TaskMove):
    """Drag-and-drop: move task into a column at a specific position."""
    _get_task(task_id)
    col = _normalize_column(body.column)

    with _conn() as con:
        if body.position is not None:
            pos = body.position
        elif body.before_id is not None or body.after_id is not None:
            anchor_id = body.before_id if body.before_id is not None else body.after_id
            anchor = con.execute(
                "SELECT position FROM tasks WHERE id = ?", (anchor_id,)
            ).fetchone()
            if not anchor:
                raise HTTPException(404, f"anchor task #{anchor_id} not found")
            pos = anchor["position"] - 0.5 if body.before_id is not None else anchor["position"] + 0.5
        else:
            max_pos = con.execute(
                "SELECT COALESCE(MAX(position), 0) AS m FROM tasks WHERE column = ?", (col,)
            ).fetchone()["m"]
            pos = max_pos + 1
        con.execute(
            "UPDATE tasks SET column = ?, position = ?, updated_at = ? WHERE id = ?",
            (col, pos, _now(), task_id),
        )
        # Renumber to keep positions tidy.
        rows = con.execute(
            "SELECT id FROM tasks WHERE column = ? ORDER BY position, id", (col,)
        ).fetchall()
        for i, r in enumerate(rows):
            con.execute("UPDATE tasks SET position = ? WHERE id = ?", (float(i + 1), r["id"]))
    return {"result": f"task #{task_id} -> {col}", "task": _get_task(task_id)}


@router.delete("/tasks/{task_id}")
async def delete_task(task_id: int):
    _get_task(task_id)
    with _conn() as con:
        con.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    return {"result": f"task #{task_id} deleted"}


@router.post("/tasks/{task_id}/run")
async def run_task(task_id: int, body: RunRequest, request: Request):
    """Launch the Researcher→Analyst→Reviewer pipeline from a kanban card."""
    host = getattr(request.app.state, "mcp", None)
    if not host:
        raise HTTPException(503, "MCP host not ready")
    _get_task(task_id)

    from app.agents.orchestration import launch_kanban_task

    try:
        result = await launch_kanban_task(host, task_id, client_id=body.client_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc

    return {
        "pipeline_id": result["pipeline_id"],
        "task_id": task_id,
        "phase": result["phase"],
        "state": result["state"],
    }


@router.get("/ready")
async def ready_tasks():
    with _conn() as con:
        rows = con.execute(
            """
            SELECT * FROM tasks
            WHERE column IN ('todo', 'in_progress') AND priority IN ('P0', 'P1')
            ORDER BY priority, position, id
            """
        ).fetchall()
    return {"ready": [_task_dict(r) for r in rows]}


@router.post("/tool")
async def call_tool(body: ToolCall, request: Request):
    host = getattr(request.app.state, "mcp", None)
    if not host:
        raise HTTPException(503, "MCP host not ready")
    return {"result": await host.call_tool(body.tool, body.arguments)}
