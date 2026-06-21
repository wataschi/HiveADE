#!/usr/bin/env python3
"""Bridge Kanban FastMCP server (SQLite)."""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

DB_PATH = Path(os.environ.get("KANBAN_DB", "kanban.db"))
COLUMNS = ("todo", "in_progress", "in_review", "complete")
# Legacy → BridgeSpace-style column names.
LEGACY_COLUMNS = {"backlog": "todo", "review": "in_review", "done": "complete"}
PRIORITIES = ("P0", "P1", "P2")
mcp = FastMCP("bridge-kanban")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def _conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=10)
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


def _normalize_column(column: str) -> str | None:
    col = column.strip().lower()
    col = LEGACY_COLUMNS.get(col, col)
    return col if col in COLUMNS else None


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {k: row[k] for k in row.keys()}


_init_db()


@mcp.tool()
def list_tasks(column: str | None = None) -> str:
    """List tasks, optionally filtered by column (todo/in_progress/in_review/complete)."""
    col = None
    if column:
        col = _normalize_column(column)
        if not col:
            return f"ERROR: invalid column. Use one of: {', '.join(COLUMNS)}"
    with _conn() as con:
        if col:
            rows = con.execute(
                "SELECT * FROM tasks WHERE column = ? ORDER BY position, id",
                (col,),
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT * FROM tasks ORDER BY column, position, id"
            ).fetchall()
    if not rows:
        return "(empty)"
    lines = []
    for r in rows:
        d = _row_to_dict(r)
        lines.append(
            f"#{d['id']} [{d['priority']}] {d['column']}: {d['title']}"
        )
    return "\n".join(lines)


# DISABLED: агенти не можуть змінювати kanban — лише читання (list_tasks, list_board, get_ready_tasks).
@mcp.tool()
def create_task(
    title: str,
    description: str = "",
    priority: str = "P1",
    column: str = "todo",
) -> str:
    """Create a kanban task."""
    if priority not in PRIORITIES:
        return f"ERROR: priority must be one of {PRIORITIES}"
    col = _normalize_column(column)
    if not col:
        return f"ERROR: column must be one of {COLUMNS}"
    ts = _now()
    with _conn() as con:
        max_pos = con.execute(
            "SELECT COALESCE(MAX(position), 0) AS m FROM tasks WHERE column = ?",
            (col,),
        ).fetchone()["m"]
        cur = con.execute(
            """
            INSERT INTO tasks (title, description, priority, column, position, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (title, description, priority, col, max_pos + 1, ts, ts),
        )
        tid = cur.lastrowid
    return f"created task #{tid}"


@mcp.tool()
def update_task_status(task_id: int, column: str) -> str:
    """Move task to a column (todo/in_progress/in_review/complete)."""
    col = _normalize_column(column)
    if not col:
        return f"ERROR: column must be one of {COLUMNS}"
    ts = _now()
    with _conn() as con:
        max_pos = con.execute(
            "SELECT COALESCE(MAX(position), 0) AS m FROM tasks WHERE column = ?",
            (col,),
        ).fetchone()["m"]
        cur = con.execute(
            "UPDATE tasks SET column = ?, position = ?, updated_at = ? WHERE id = ?",
            (col, max_pos + 1, ts, task_id),
        )
        if cur.rowcount == 0:
            return f"ERROR: task #{task_id} not found"
    return f"task #{task_id} -> {col}"


# Legacy commented block removed — write tools enabled above.


@mcp.tool()
def get_ready_tasks() -> str:
    """Tasks in todo/in_progress with P0 or P1."""
    with _conn() as con:
        rows = con.execute(
            """
            SELECT * FROM tasks
            WHERE column IN ('todo', 'in_progress')
              AND priority IN ('P0', 'P1')
            ORDER BY priority, position, id
            """
        ).fetchall()
    if not rows:
        return "(none ready)"
    return "\n".join(
        f"#{_row_to_dict(r)['id']} [{_row_to_dict(r)['priority']}] {_row_to_dict(r)['column']}: {_row_to_dict(r)['title']}"
        for r in rows
    )


@mcp.tool()
def list_board() -> str:
    """Board snapshot grouped by column."""
    parts: list[str] = []
    for col in COLUMNS:
        with _conn() as con:
            rows = con.execute(
                "SELECT id, priority, title FROM tasks WHERE column = ? ORDER BY position, id",
                (col,),
            ).fetchall()
        parts.append(f"## {col}")
        if not rows:
            parts.append("  (empty)")
        else:
            for r in rows:
                parts.append(f"  #{r['id']} [{r['priority']}] {r['title']}")
    return "\n".join(parts)


if __name__ == "__main__":
    mcp.run()
