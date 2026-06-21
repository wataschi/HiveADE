"""SQLite state for Memory Guardian (hashes, cooldown, queue, dedup cache)."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.config import settings
from app.memory import parser as mp
from app.memory.guardian.policies import NotePolicy

if False:  # TYPE_CHECKING
    from app.memory.guardian.reporting import GuardianReport


def parse_created(created: str) -> datetime | None:
    if not created:
        return None
    try:
        dt = datetime.fromisoformat(created.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


class GuardianStore:
    """Стан Guardian у hiveade.db."""

    def __init__(self, db_path: str | None = None) -> None:
        self.db_path = Path(db_path or settings.hiveade_db)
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
                CREATE TABLE IF NOT EXISTS memory_guardian_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    started_at TEXT NOT NULL,
                    finished_at TEXT NOT NULL,
                    scanned INTEGER NOT NULL DEFAULT 0,
                    repaired INTEGER NOT NULL DEFAULT 0,
                    merged INTEGER NOT NULL DEFAULT 0,
                    links_added INTEGER NOT NULL DEFAULT 0,
                    detail_json TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE IF NOT EXISTS memory_guardian_note_hashes (
                    note_id TEXT PRIMARY KEY,
                    content_hash TEXT NOT NULL,
                    last_checked_at TEXT NOT NULL,
                    last_touched_at TEXT NOT NULL DEFAULT '',
                    last_verified_at TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS memory_guardian_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    note_id TEXT NOT NULL,
                    tier INTEGER NOT NULL,
                    priority INTEGER NOT NULL DEFAULT 0,
                    scheduled_at TEXT NOT NULL,
                    attempts INTEGER DEFAULT 0,
                    last_error TEXT
                );
                CREATE TABLE IF NOT EXISTS memory_dedup_cache (
                    cache_key TEXT PRIMARY KEY,
                    decision TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_guardian_queue_sched
                    ON memory_guardian_queue(scheduled_at, tier);
                """
            )
            self._migrate_schema(con)

    def _migrate_schema(self, con: sqlite3.Connection) -> None:
        cols = {row[1] for row in con.execute("PRAGMA table_info(memory_guardian_note_hashes)")}
        additions = {
            "last_touched_at": "TEXT NOT NULL DEFAULT ''",
            "last_verified_at": "TEXT NOT NULL DEFAULT ''",
            "state": "TEXT NOT NULL DEFAULT 'unknown'",
            "health_score": "INTEGER NOT NULL DEFAULT 0",
            "note_type": "TEXT NOT NULL DEFAULT 'note'",
            "last_processed_at": "TEXT NOT NULL DEFAULT ''",
            "next_eligible_at": "TEXT NOT NULL DEFAULT ''",
            "touch_source": "TEXT NOT NULL DEFAULT ''",
        }
        for col, typedef in additions.items():
            if col not in cols:
                con.execute(
                    f"ALTER TABLE memory_guardian_note_hashes ADD COLUMN {col} {typedef}"
                )
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS memory_guardian_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_type TEXT NOT NULL,
                payload_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,
                result_json TEXT
            )
            """
        )
        con.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_guardian_jobs_status
            ON memory_guardian_jobs(status, created_at)
            """
        )

    def _row(self, note_id: str) -> sqlite3.Row | None:
        with self._conn() as con:
            return con.execute(
                """
                SELECT note_id, content_hash, last_checked_at, last_touched_at,
                       last_verified_at, state, health_score, note_type,
                       last_processed_at, next_eligible_at, touch_source
                FROM memory_guardian_note_hashes WHERE note_id = ?
                """,
                (note_id,),
            ).fetchone()

    def note_hash(self, note_id: str) -> str | None:
        row = self._row(note_id)
        return row["content_hash"] if row else None

    def set_note_hash(self, note_id: str, content_hash: str) -> None:
        ts = mp.utc_now_iso()
        with self._conn() as con:
            con.execute(
                """
                INSERT INTO memory_guardian_note_hashes
                (note_id, content_hash, last_checked_at, last_touched_at, last_verified_at)
                VALUES (?, ?, ?, '', '')
                ON CONFLICT(note_id) DO UPDATE SET
                    content_hash = excluded.content_hash,
                    last_checked_at = excluded.last_checked_at
                """,
                (note_id, content_hash, ts),
            )

    def touch_note(
        self,
        note_id: str,
        *,
        content_hash: str = "",
        source: str = "agent",
        cooldown_hours: int | None = None,
    ) -> None:
        ts = mp.utc_now_iso()
        hours = cooldown_hours if cooldown_hours is not None else settings.memory_guardian_cooldown_hours
        next_eligible = (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()
        with self._conn() as con:
            con.execute(
                """
                INSERT INTO memory_guardian_note_hashes
                (note_id, content_hash, last_checked_at, last_touched_at, last_verified_at,
                 state, touch_source, next_eligible_at)
                VALUES (?, ?, ?, ?, '', 'touched', ?, ?)
                ON CONFLICT(note_id) DO UPDATE SET
                    last_touched_at = excluded.last_touched_at,
                    touch_source = excluded.touch_source,
                    state = 'touched',
                    next_eligible_at = excluded.next_eligible_at,
                    content_hash = CASE
                        WHEN excluded.content_hash != '' THEN excluded.content_hash
                        ELSE memory_guardian_note_hashes.content_hash
                    END
                """,
                (note_id, content_hash or "", ts, ts, source, next_eligible),
            )
        self.enqueue(note_id, tier=1, priority=10, scheduled_at=next_eligible)

    def touch_note_with_policy(self, note: mp.ParsedNote, *, content_hash: str = "") -> None:
        hours = NotePolicy.cooldown_hours_for(note)
        self.touch_note(note.note_id, content_hash=content_hash, source="agent", cooldown_hours=hours)
        note_type = NotePolicy.classify(note).value
        with self._conn() as con:
            con.execute(
                "UPDATE memory_guardian_note_hashes SET note_type = ? WHERE note_id = ?",
                (note_type, note.note_id),
            )

    def mark_verified(self, note_id: str, content_hash: str) -> None:
        ts = mp.utc_now_iso()
        with self._conn() as con:
            con.execute(
                """
                INSERT INTO memory_guardian_note_hashes
                (note_id, content_hash, last_checked_at, last_touched_at, last_verified_at, state)
                VALUES (?, ?, ?, '', ?, 'verified')
                ON CONFLICT(note_id) DO UPDATE SET
                    content_hash = excluded.content_hash,
                    last_checked_at = excluded.last_checked_at,
                    last_verified_at = excluded.last_verified_at,
                    state = 'verified',
                    last_processed_at = excluded.last_checked_at
                """,
                (note_id, content_hash, ts, ts),
            )

    def mark_processed(self, note_id: str) -> None:
        ts = mp.utc_now_iso()
        with self._conn() as con:
            con.execute(
                """
                UPDATE memory_guardian_note_hashes
                SET last_processed_at = ? WHERE note_id = ?
                """,
                (ts, note_id),
            )

    @staticmethod
    def _cooldown_hours_for_row(row: sqlite3.Row | None, override: int | None = None) -> int:
        if override is not None:
            return override
        if row is None:
            return settings.memory_guardian_cooldown_hours
        ntype = (row["note_type"] or "note").lower()
        mapping = {
            "skill": settings.memory_guardian_cooldown_skill_hours,
            "research": settings.memory_guardian_cooldown_research_hours,
            "research-deep": settings.memory_guardian_cooldown_research_hours,
            "error-log": settings.memory_guardian_cooldown_error_log_hours,
            "system": 0,
        }
        return mapping.get(ntype, settings.memory_guardian_cooldown_hours)

    def is_in_cooldown(self, note_id: str, *, cooldown_hours: int | None = None) -> bool:
        row = self._row(note_id)
        if not row or not row["last_touched_at"]:
            return False
        hours = self._cooldown_hours_for_row(row, cooldown_hours)
        if hours <= 0:
            return False
        touched = parse_created(row["last_touched_at"])
        if not touched:
            return False
        verified = parse_created(row["last_verified_at"] or "")
        if verified and verified >= touched:
            return False
        until = touched + timedelta(hours=hours)
        return datetime.now(timezone.utc) < until

    def is_in_cooldown_for_note(self, note: mp.ParsedNote) -> bool:
        hours = NotePolicy.cooldown_hours_for(note)
        if hours <= 0:
            return False
        return self.is_in_cooldown(note.note_id, cooldown_hours=hours)

    def cooldown_until_iso(self, note_id: str, *, cooldown_hours: int | None = None) -> str | None:
        row = self._row(note_id)
        if not row or not row["last_touched_at"]:
            return None
        hours = self._cooldown_hours_for_row(row, cooldown_hours)
        if hours <= 0:
            return None
        touched = parse_created(row["last_touched_at"])
        if not touched:
            return None
        verified = parse_created(row["last_verified_at"] or "")
        if verified and verified >= touched:
            return None
        until = touched + timedelta(hours=hours)
        if datetime.now(timezone.utc) >= until:
            return None
        return until.isoformat()

    def count_in_cooldown(self, note_ids: list[str]) -> int:
        return sum(1 for nid in note_ids if self.is_in_cooldown(nid))

    def clear_research_cooldown_batch(self, pipeline_prefix: str) -> int:
        """Зняти cooldown для research-{pipeline}-* після WRITTEN у DAG."""
        prefix = pipeline_prefix.lower().strip()
        if not prefix:
            return 0
        pattern = f"research-{prefix}"
        ts = mp.utc_now_iso()
        with self._conn() as con:
            cur = con.execute(
                """
                UPDATE memory_guardian_note_hashes
                SET last_verified_at = ?, state = 'verified', next_eligible_at = ''
                WHERE note_id LIKE ? AND last_touched_at != ''
                  AND (last_verified_at = '' OR last_verified_at < last_touched_at)
                """,
                (ts, f"{pattern}%.md"),
            )
            return cur.rowcount

    def enqueue(
        self,
        note_id: str,
        *,
        tier: int,
        priority: int = 0,
        scheduled_at: str | None = None,
    ) -> None:
        when = scheduled_at or mp.utc_now_iso()
        with self._conn() as con:
            existing = con.execute(
                """
                SELECT id FROM memory_guardian_queue
                WHERE note_id = ? AND tier = ? AND scheduled_at <= ?
                """,
                (note_id, tier, when),
            ).fetchone()
            if existing:
                return
            con.execute(
                """
                INSERT INTO memory_guardian_queue (note_id, tier, priority, scheduled_at)
                VALUES (?, ?, ?, ?)
                """,
                (note_id, tier, priority, when),
            )

    def dequeue_due(self, tier: int, *, limit: int = 50) -> list[str]:
        now = mp.utc_now_iso()
        with self._conn() as con:
            rows = con.execute(
                """
                SELECT id, note_id FROM memory_guardian_queue
                WHERE tier = ? AND scheduled_at <= ?
                ORDER BY priority DESC, scheduled_at ASC
                LIMIT ?
                """,
                (tier, now, limit),
            ).fetchall()
            ids = [r["note_id"] for r in rows]
            if rows:
                con.executemany(
                    "DELETE FROM memory_guardian_queue WHERE id = ?",
                    [(r["id"],) for r in rows],
                )
            return ids

    def queue_counts(self) -> dict[str, int]:
        with self._conn() as con:
            rows = con.execute(
                """
                SELECT tier, COUNT(*) AS cnt FROM memory_guardian_queue
                GROUP BY tier
                """
            ).fetchall()
        out = {"pending_l1": 0, "pending_l2": 0, "pending_l3": 0}
        for row in rows:
            key = f"pending_l{row['tier']}"
            if key in out:
                out[key] = row["cnt"]
        return out

    def notes_by_state(self) -> dict[str, int]:
        with self._conn() as con:
            rows = con.execute(
                """
                SELECT state, COUNT(*) AS cnt FROM memory_guardian_note_hashes
                GROUP BY state
                """
            ).fetchall()
        counts: dict[str, int] = {}
        for row in rows:
            state = row["state"] or "unknown"
            counts[state] = row["cnt"]
        mem_dir = Path(settings.memory_dir)
        all_ids = {p.name for p in mem_dir.rglob("*.md") if p.is_file()}
        tracked = set()
        with self._conn() as con:
            for r in con.execute("SELECT note_id FROM memory_guardian_note_hashes"):
                tracked.add(r["note_id"])
        never = len(all_ids - tracked)
        if never:
            counts["never_verified"] = never
        cooldown = self.count_in_cooldown(list(all_ids))
        if cooldown:
            counts["cooldown"] = cooldown
        return counts

    def get_dedup_cache(self, cache_key: str) -> str | None:
        now = mp.utc_now_iso()
        with self._conn() as con:
            row = con.execute(
                """
                SELECT decision FROM memory_dedup_cache
                WHERE cache_key = ? AND expires_at > ?
                """,
                (cache_key, now),
            ).fetchone()
        return row["decision"] if row else None

    def set_dedup_cache(self, cache_key: str, decision: str) -> None:
        now_dt = datetime.now(timezone.utc)
        created = now_dt.isoformat()
        expires = (now_dt + timedelta(hours=settings.memory_dedup_cache_ttl_hours)).isoformat()
        with self._conn() as con:
            con.execute(
                """
                INSERT INTO memory_dedup_cache (cache_key, decision, created_at, expires_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    decision = excluded.decision,
                    created_at = excluded.created_at,
                    expires_at = excluded.expires_at
                """,
                (cache_key, decision, created, expires),
            )

    def record_run(self, report: Any, *, started: str, finished: str, detail: dict | None = None) -> None:
        payload = detail or {}
        if hasattr(report, "errors"):
            payload.setdefault("errors", report.errors or [])
        with self._conn() as con:
            con.execute(
                """
                INSERT INTO memory_guardian_runs
                (started_at, finished_at, scanned, repaired, merged, links_added, detail_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    started,
                    finished,
                    report.scanned,
                    report.repaired,
                    report.merged,
                    report.links_added,
                    json.dumps(payload, ensure_ascii=False),
                ),
            )

    def last_run_row(self) -> sqlite3.Row | None:
        with self._conn() as con:
            return con.execute(
                """
                SELECT * FROM memory_guardian_runs ORDER BY id DESC LIMIT 1
                """
            ).fetchone()

    def set_note_state(self, note_id: str, state: str) -> None:
        ts = mp.utc_now_iso()
        with self._conn() as con:
            con.execute(
                """
                INSERT INTO memory_guardian_note_hashes
                (note_id, content_hash, last_checked_at, state)
                VALUES (?, '', ?, ?)
                ON CONFLICT(note_id) DO UPDATE SET state = excluded.state
                """,
                (note_id, ts, state),
            )

    def note_guardian_meta(self, note_id: str) -> dict[str, str | None]:
        row = self._row(note_id)
        if not row:
            return {"state": "never_verified", "cooldown_until": None, "note_type": "note"}
        hours = self._cooldown_hours_for_row(row)
        cooldown_until = None
        if self.is_in_cooldown(note_id, cooldown_hours=hours):
            cooldown_until = self.cooldown_until_iso(note_id, cooldown_hours=hours)
        return {
            "state": row["state"] or "unknown",
            "cooldown_until": cooldown_until,
            "note_type": row["note_type"] or "note",
            "last_verified_at": row["last_verified_at"] or None,
        }

    def bulk_note_meta(self, note_ids: list[str]) -> dict[str, dict]:
        return {nid: self.note_guardian_meta(nid) for nid in note_ids}

    def enqueue_job(self, job_type: str, payload_json: str) -> int:
        ts = mp.utc_now_iso()
        with self._conn() as con:
            cur = con.execute(
                """
                INSERT INTO memory_guardian_jobs (job_type, payload_json, status, created_at)
                VALUES (?, ?, 'pending', ?)
                """,
                (job_type, payload_json, ts),
            )
            return int(cur.lastrowid)

    def pending_job_count(self) -> int:
        with self._conn() as con:
            row = con.execute(
                "SELECT COUNT(*) AS cnt FROM memory_guardian_jobs WHERE status = 'pending'"
            ).fetchone()
        return int(row["cnt"]) if row else 0

    def claim_next_job(self) -> sqlite3.Row | None:
        ts = mp.utc_now_iso()
        with self._conn() as con:
            row = con.execute(
                """
                SELECT * FROM memory_guardian_jobs
                WHERE status = 'pending'
                ORDER BY id ASC LIMIT 1
                """
            ).fetchone()
            if not row:
                return None
            con.execute(
                """
                UPDATE memory_guardian_jobs
                SET status = 'running', started_at = ? WHERE id = ?
                """,
                (ts, row["id"]),
            )
            return row

    def finish_job(self, job_id: int, *, success: bool, detail: dict | None = None) -> None:
        ts = mp.utc_now_iso()
        status = "done" if success else "failed"
        with self._conn() as con:
            con.execute(
                """
                UPDATE memory_guardian_jobs
                SET status = ?, finished_at = ?, result_json = ? WHERE id = ?
                """,
                (status, ts, json.dumps(detail or {}, ensure_ascii=False), job_id),
            )

    def purge_old_error_logs(self, *, max_age_days: int | None = None) -> int:
        """Archive/purge skill-error-* older than N days."""
        days = max_age_days if max_age_days is not None else settings.memory_guardian_archive_error_log_days
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        mem_dir = Path(settings.memory_dir)
        purged = 0
        for path in mem_dir.rglob("skill-error-*.md"):
            if not path.is_file():
                continue
            note = mp.parse_note(path)
            created = parse_created(note.created)
            mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
            ref = created or mtime
            if ref >= cutoff:
                continue
            archive_dir = mem_dir / "archive"
            archive_dir.mkdir(parents=True, exist_ok=True)
            dest = archive_dir / path.name
            if dest.exists():
                path.unlink(missing_ok=True)
            else:
                path.rename(dest)
            self.set_note_state(dest.name, "archived")
            purged += 1
        return purged


_guardian_store = GuardianStore()

