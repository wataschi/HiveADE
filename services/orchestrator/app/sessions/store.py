"""SQLite-backed agent chat sessions."""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import settings

# Службові сесії research-pipeline (не показувати в архіві чату)
PIPELINE_CLIENT_ID = "pipeline"
PIPELINE_ROLE = "pipeline"
_RESEARCH_STAGE_TITLE_PREFIXES = (
    "Research goal:",
    "Stage:",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class SessionStore:
    def __init__(self, db_path: str | None = None) -> None:
        path = db_path or settings.hiveade_db
        self.db_path = Path(path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _conn(self):
        con = sqlite3.connect(self.db_path)
        con.row_factory = sqlite3.Row
        try:
            yield con
            con.commit()
        finally:
            con.close()

    def _init_db(self) -> None:
        with self._conn() as con:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS agent_sessions (
                    session_id TEXT PRIMARY KEY,
                    client_id TEXT NOT NULL DEFAULT 'default',
                    role TEXT NOT NULL DEFAULT 'scout',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS agent_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (session_id) REFERENCES agent_sessions(session_id)
                );
                CREATE TABLE IF NOT EXISTS hitl_actions (
                    action_id TEXT PRIMARY KEY,
                    session_id TEXT,
                    action_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    state TEXT NOT NULL DEFAULT 'pending',
                    resume_json TEXT,
                    created_at TEXT NOT NULL,
                    resolved_at TEXT
                );
                CREATE TABLE IF NOT EXISTS pipeline_runs (
                    pipeline_id TEXT PRIMARY KEY,
                    task_id INTEGER,
                    goal TEXT NOT NULL,
                    phase TEXT NOT NULL,
                    context_json TEXT NOT NULL DEFAULT '{}',
                    state TEXT NOT NULL DEFAULT 'running',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS ui_layouts (
                    layout_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    layout_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS custom_agents (
                    agent_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE,
                    system_prompt TEXT NOT NULL,
                    allowed_tools_json TEXT NOT NULL DEFAULT '[]',
                    model TEXT NOT NULL DEFAULT 'default',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS prompts (
                    prompt_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL,
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            # Міграція для існуючих БД: вкладення (зображення) повідомлень.
            try:
                con.execute(
                    "ALTER TABLE agent_messages ADD COLUMN attachments_json TEXT DEFAULT '[]'"
                )
            except sqlite3.OperationalError:
                pass  # колонка вже існує

    def create_session(self, client_id: str = "default", role: str = "scout") -> str:
        sid = str(uuid.uuid4())
        ts = _now()
        with self._conn() as con:
            con.execute(
                """
                INSERT INTO agent_sessions (session_id, client_id, role, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (sid, client_id, role, ts, ts),
            )
        return sid

    def ensure_session(self, session_id: str | None, client_id: str, role: str) -> str:
        if session_id:
            with self._conn() as con:
                row = con.execute(
                    "SELECT session_id, client_id, role FROM agent_sessions WHERE session_id = ?",
                    (session_id,),
                ).fetchone()
                if row:
                    # Службова сесія pipeline — не перезаписувати роль на researcher/analyst
                    if row["client_id"] == PIPELINE_CLIENT_ID or row["role"] == PIPELINE_ROLE:
                        con.execute(
                            "UPDATE agent_sessions SET updated_at = ? WHERE session_id = ?",
                            (_now(), session_id),
                        )
                    else:
                        con.execute(
                            "UPDATE agent_sessions SET role = ?, updated_at = ? WHERE session_id = ?",
                            (role, _now(), session_id),
                        )
                    return session_id
        create_role = PIPELINE_ROLE if client_id == PIPELINE_CLIENT_ID else role
        return self.create_session(client_id, create_role)

    def append_message(
        self,
        session_id: str,
        role: str,
        content: str,
        attachments: list[str] | None = None,
    ) -> None:
        ts = _now()
        with self._conn() as con:
            con.execute(
                """
                INSERT INTO agent_messages (session_id, role, content, attachments_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (session_id, role, content, json.dumps(attachments or []), ts),
            )
            con.execute(
                "UPDATE agent_sessions SET updated_at = ? WHERE session_id = ?",
                (ts, session_id),
            )

    def get_messages(self, session_id: str, limit: int = 50) -> list[dict[str, Any]]:
        with self._conn() as con:
            rows = con.execute(
                """
                SELECT role, content, attachments_json FROM agent_messages
                WHERE session_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (session_id, limit),
            ).fetchall()
        return [
            {
                "role": r["role"],
                "content": r["content"],
                "attachments": json.loads(r["attachments_json"] or "[]"),
            }
            for r in reversed(rows)
        ]

    def get_first_user_message(self, session_id: str) -> dict[str, Any] | None:
        """Перше user-повідомлення сесії (якір контексту при обрізаній історії)."""
        with self._conn() as con:
            row = con.execute(
                """
                SELECT role, content, attachments_json FROM agent_messages
                WHERE session_id = ? AND role = 'user'
                ORDER BY id ASC
                LIMIT 1
                """,
                (session_id,),
            ).fetchone()
        if not row:
            return None
        return {
            "role": row["role"],
            "content": row["content"],
            "attachments": json.loads(row["attachments_json"] or "[]"),
        }

    def _is_research_internal_session(self, session_id: str) -> bool:
        """Сесія — проміжна стадія research-pipeline, не користувацький чат."""
        with self._conn() as con:
            row = con.execute(
                "SELECT client_id, role FROM agent_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if not row:
                return False
            if row["client_id"] == PIPELINE_CLIENT_ID or row["role"] == PIPELINE_ROLE:
                return True
            first_user = con.execute(
                """
                SELECT content FROM agent_messages
                WHERE session_id = ? AND role = 'user'
                ORDER BY id LIMIT 1
                """,
                (session_id,),
            ).fetchone()
            if not first_user:
                return False
            text = (first_user["content"] or "").strip()
            if any(text.startswith(p) for p in _RESEARCH_STAGE_TITLE_PREFIXES):
                return True
            if text.startswith("Запит:") and "Stage: FINAL REPORT" in text:
                return True
            if "Your previous answer was not valid JSON for stage" in text:
                return True
            return False

    def purge_research_internal_sessions(self) -> int:
        """Видалити сміттєві сесії проміжних стадій research-pipeline."""
        with self._conn() as con:
            rows = con.execute(
                """
                SELECT session_id FROM agent_sessions
                WHERE client_id = ? OR role = ?
                """,
                (PIPELINE_CLIENT_ID, PIPELINE_ROLE),
            ).fetchall()
            ids = {r["session_id"] for r in rows}
            rows = con.execute(
                """
                SELECT DISTINCT s.session_id FROM agent_sessions s
                JOIN agent_messages m ON m.session_id = s.session_id
                WHERE m.role = 'user'
                  AND (
                    m.content LIKE 'Research goal:%'
                    OR m.content LIKE 'Stage:%'
                    OR (m.content LIKE 'Запит:%' AND m.content LIKE '%FINAL REPORT%')
                    OR m.content LIKE 'Your previous answer was not valid JSON for stage%'
                  )
                """
            ).fetchall()
            ids.update(r["session_id"] for r in rows)
        deleted = 0
        for sid in ids:
            if self.delete_session(sid):
                deleted += 1
        return deleted

    def list_sessions(self, limit: int = 100) -> list[dict[str, Any]]:
        """Архів чатів: лише сесії з повідомленнями, нові згори."""
        self.purge_research_internal_sessions()
        with self._conn() as con:
            rows = con.execute(
                """
                SELECT s.session_id, s.role, s.created_at, s.updated_at,
                       COUNT(m.id) AS message_count,
                       (SELECT content FROM agent_messages
                        WHERE session_id = s.session_id AND role = 'user'
                        ORDER BY id LIMIT 1) AS title
                FROM agent_sessions s
                JOIN agent_messages m ON m.session_id = s.session_id
                WHERE s.role != ?
                  AND s.client_id != ?
                GROUP BY s.session_id
                ORDER BY s.updated_at DESC
                LIMIT ?
                """,
                (PIPELINE_ROLE, PIPELINE_CLIENT_ID, limit),
            ).fetchall()
        sessions = []
        for r in rows:
            sid = r["session_id"]
            if self._is_research_internal_session(sid):
                continue
            title = (r["title"] or "").strip().replace("\n", " ")
            if len(title) > 80:
                title = title[:77] + "…"
            sessions.append(
                {
                    "session_id": sid,
                    "role": r["role"],
                    "title": title,
                    "message_count": r["message_count"],
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                }
            )
        return sessions

    def delete_session(self, session_id: str) -> bool:
        with self._conn() as con:
            con.execute("DELETE FROM agent_messages WHERE session_id = ?", (session_id,))
            cur = con.execute(
                "DELETE FROM agent_sessions WHERE session_id = ?", (session_id,)
            )
            return cur.rowcount > 0

    def clear_messages(self, session_id: str) -> int:
        with self._conn() as con:
            cur = con.execute(
                "DELETE FROM agent_messages WHERE session_id = ?",
                (session_id,),
            )
            con.execute(
                "UPDATE agent_sessions SET updated_at = ? WHERE session_id = ?",
                (_now(), session_id),
            )
            return cur.rowcount

    def save_hitl(
        self,
        action_id: str,
        action_type: str,
        payload: dict[str, Any],
        resume: dict[str, Any] | None = None,
        session_id: str | None = None,
    ) -> None:
        with self._conn() as con:
            con.execute(
                """
                INSERT INTO hitl_actions
                (action_id, session_id, action_type, payload_json, state, resume_json, created_at)
                VALUES (?, ?, ?, ?, 'pending', ?, ?)
                """,
                (
                    action_id,
                    session_id,
                    action_type,
                    json.dumps(payload),
                    json.dumps(resume or {}),
                    _now(),
                ),
            )

    def resolve_hitl(self, action_id: str, approved: bool) -> dict[str, Any] | None:
        state = "approved" if approved else "rejected"
        with self._conn() as con:
            row = con.execute(
                "SELECT * FROM hitl_actions WHERE action_id = ?",
                (action_id,),
            ).fetchone()
            if not row:
                return None
            con.execute(
                """
                UPDATE hitl_actions SET state = ?, resolved_at = ? WHERE action_id = ?
                """,
                (state, _now(), action_id),
            )
        return {
            "action_id": row["action_id"],
            "action_type": row["action_type"],
            "payload": json.loads(row["payload_json"]),
            "resume": json.loads(row["resume_json"] or "{}"),
            "state": state,
            "session_id": row["session_id"],
        }

    def get_hitl(self, action_id: str) -> dict[str, Any] | None:
        with self._conn() as con:
            row = con.execute(
                "SELECT * FROM hitl_actions WHERE action_id = ?",
                (action_id,),
            ).fetchone()
        if not row:
            return None
        return {
            "action_id": row["action_id"],
            "action_type": row["action_type"],
            "payload": json.loads(row["payload_json"]),
            "resume": json.loads(row["resume_json"] or "{}"),
            "state": row["state"],
            "session_id": row["session_id"],
        }


session_store = SessionStore()
