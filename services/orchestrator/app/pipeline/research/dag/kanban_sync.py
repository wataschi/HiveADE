"""Programmatic Kanban sync for DAG research nodes (not via agent tools)."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.config import settings
from app.pipeline.research.dag.graph import NodeStatus, ResearchNode


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


_CREATE_TASKS_SQL = """
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    description TEXT DEFAULT '',
    priority TEXT NOT NULL DEFAULT 'P2',
    "column" TEXT NOT NULL DEFAULT 'todo',
    position REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
"""


def _conn() -> sqlite3.Connection:
    path = Path(settings.kanban_db)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute(_CREATE_TASKS_SQL)
    con.commit()
    return con


_COLUMN_FOR_STATUS = {
    NodeStatus.PLANNED: "todo",
    NodeStatus.EXPLORING: "in_progress",
    NodeStatus.AUDITING: "in_review",
    NodeStatus.APPROVED: "in_review",
    NodeStatus.REJECTED: "todo",
    NodeStatus.WRITTEN: "complete",
}


def create_node_task(pipeline_id: str, node: ResearchNode) -> int:
    title = f"[DR:{pipeline_id[:8]}] {node.title}"
    desc = f"deep-research:{pipeline_id}\nnode:{node.id}"
    with _conn() as con:
        row = con.execute('SELECT COALESCE(MAX(position), 0) + 1 AS p FROM tasks').fetchone()
        position = float(row["p"]) if row else 1.0
        cur = con.execute(
            """
            INSERT INTO tasks (title, description, priority, "column", position, created_at, updated_at)
            VALUES (?, ?, 'P2', 'todo', ?, ?, ?)
            """,
            (title, desc, position, _now(), _now()),
        )
        con.commit()
        return int(cur.lastrowid)


def update_node_task(node: ResearchNode) -> None:
    if node.kanban_task_id is None:
        return
    col = _COLUMN_FOR_STATUS.get(node.status, "todo")
    with _conn() as con:
        con.execute(
            """
            UPDATE tasks SET "column" = ?, updated_at = ? WHERE id = ?
            """,
            (col, _now(), node.kanban_task_id),
        )
        con.commit()


def ensure_node_task(pipeline_id: str, node: ResearchNode) -> int:
    if node.kanban_task_id is not None:
        update_node_task(node)
        return node.kanban_task_id
    tid = create_node_task(pipeline_id, node)
    node.kanban_task_id = tid
    return tid
