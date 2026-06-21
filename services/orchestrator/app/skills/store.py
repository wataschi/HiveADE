"""SQLite-сховище вивчених скілів + матчинг за сигнатурою помилки."""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import settings
from app.skills.signature import ErrorSignature, jaccard, tokens_from_text

# Дві схожі сигнатури вважаємо дублікатом — оновлюємо існуючий скіл
DEDUP_THRESHOLD = 0.8


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class SkillMatch:
    skill_id: str
    title: str
    instruction: str
    score: float
    note_id: str = ""


class SkillStore:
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
                CREATE TABLE IF NOT EXISTS learned_skills (
                    skill_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    tool TEXT NOT NULL DEFAULT '',
                    error_kind TEXT NOT NULL DEFAULT '',
                    error_core TEXT NOT NULL,
                    tokens_json TEXT NOT NULL DEFAULT '[]',
                    instruction TEXT NOT NULL,
                    use_count INTEGER NOT NULL DEFAULT 0,
                    hit_count INTEGER NOT NULL DEFAULT 1,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    note_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            # Міграція для існуючих БД: привʼязка скіла до memory-нотатки
            try:
                con.execute(
                    "ALTER TABLE learned_skills ADD COLUMN note_id TEXT NOT NULL DEFAULT ''"
                )
            except sqlite3.OperationalError:
                pass  # колонка вже існує

    # ── Матчинг ──────────────────────────────────────────────────────

    def find_matching(
        self,
        sig: ErrorSignature,
        tool: str = "",
        *,
        limit: int = 2,
        threshold: float | None = None,
    ) -> list[SkillMatch]:
        """Скіли, схожі на сигнатуру: Jaccard токенів + бонуси за kind/tool."""
        thr = threshold if threshold is not None else settings.skills_match_threshold
        with self._conn() as con:
            rows = con.execute(
                "SELECT * FROM learned_skills WHERE enabled = 1"
            ).fetchall()
        scored: list[SkillMatch] = []
        for r in rows:
            tokens = frozenset(json.loads(r["tokens_json"] or "[]"))
            score = jaccard(sig.tokens, tokens)
            if sig.kind and r["error_kind"] and sig.kind == r["error_kind"]:
                score += 0.35
            if tool and r["tool"] == tool:
                score += 0.1
            if score >= thr:
                scored.append(
                    SkillMatch(
                        r["skill_id"],
                        r["title"],
                        r["instruction"],
                        round(score, 3),
                        r["note_id"] or "",
                    )
                )
        scored.sort(key=lambda m: m.score, reverse=True)
        return scored[:limit]

    def find_relevant(
        self,
        text: str,
        tool: str = "",
        *,
        limit: int = 3,
        threshold: float | None = None,
    ) -> list[SkillMatch]:
        """Проактивний пошук скілів: vector RAG + Jaccard fallback."""
        thr = threshold if threshold is not None else settings.skills_match_threshold
        scored: list[SkillMatch] = []
        seen_ids: set[str] = set()

        if settings.vector_memory_enabled and (text or "").strip():
            try:
                from app.memory.search import search_notes_hybrid

                note_names = search_notes_hybrid(
                    text,
                    mode="hybrid",
                    tag="skill",
                    limit=limit * 2,
                )
                for note_id in note_names:
                    row = self.find_by_note(note_id)
                    if not row or row["skill_id"] in seen_ids:
                        continue
                    if tool and row.get("tool") and row["tool"] != tool:
                        continue
                    seen_ids.add(row["skill_id"])
                    scored.append(
                        SkillMatch(
                            row["skill_id"],
                            row["title"],
                            row["instruction"],
                            0.75,
                            row["note_id"] or "",
                        )
                    )
            except Exception:
                pass

        query_tokens = tokens_from_text(text)
        if query_tokens:
            text_low = (text or "").lower()
            with self._conn() as con:
                rows = con.execute(
                    "SELECT * FROM learned_skills WHERE enabled = 1"
                ).fetchall()
            for r in rows:
                if r["skill_id"] in seen_ids:
                    continue
                skill_tokens = frozenset(json.loads(r["tokens_json"] or "[]"))
                if not skill_tokens:
                    skill_tokens = tokens_from_text(r["error_core"] or "")
                score = jaccard(query_tokens, skill_tokens)
                if tool and r["tool"] == tool:
                    score += 0.12
                overlap = query_tokens & skill_tokens
                if overlap and any(t in text_low for t in overlap if len(t) >= 4):
                    score += 0.08
                if score >= thr:
                    seen_ids.add(r["skill_id"])
                    scored.append(
                        SkillMatch(
                            r["skill_id"],
                            r["title"],
                            r["instruction"],
                            round(score, 3),
                            r["note_id"] or "",
                        )
                    )
        scored.sort(key=lambda m: m.score, reverse=True)
        return scored[:limit]

    def find_duplicate(self, sig: ErrorSignature, threshold: float = DEDUP_THRESHOLD) -> str | None:
        """Дублікат — той самий kind і високий чистий Jaccard токенів
        (без бонусів kind/tool, інакше різні модулі/пакети злипаються)."""
        with self._conn() as con:
            rows = con.execute("SELECT * FROM learned_skills").fetchall()
        for r in rows:
            if (r["error_kind"] or "") != sig.kind:
                continue
            tokens = frozenset(json.loads(r["tokens_json"] or "[]"))
            if jaccard(sig.tokens, tokens) >= threshold:
                return r["skill_id"]
        return None

    # ── CRUD ─────────────────────────────────────────────────────────

    def add_skill(
        self,
        *,
        title: str,
        instruction: str,
        sig: ErrorSignature,
        tool: str = "",
        note_id: str = "",
    ) -> tuple[str, bool]:
        """Додати скіл; якщо дуже схожий вже існує — лише оновити лічильник
        (інструкцію не перезаписуємо: канонічне джерело — нотатка, яку міг
        відредагувати користувач).

        Повертає (skill_id, created): created=False, якщо це був дублікат.
        """
        duplicate = self.find_duplicate(sig)
        ts = _now()
        if duplicate:
            sid = duplicate
            with self._conn() as con:
                con.execute(
                    """
                    UPDATE learned_skills
                    SET hit_count = hit_count + 1, updated_at = ?
                    WHERE skill_id = ?
                    """,
                    (ts, sid),
                )
            return sid, False
        sid = str(uuid.uuid4())
        with self._conn() as con:
            con.execute(
                """
                INSERT INTO learned_skills
                (skill_id, title, tool, error_kind, error_core, tokens_json,
                 instruction, note_id, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    title,
                    tool,
                    sig.kind,
                    sig.core,
                    json.dumps(sorted(sig.tokens), ensure_ascii=False),
                    instruction,
                    note_id,
                    ts,
                    ts,
                ),
            )
        return sid, True

    def find_by_note(self, note_id: str) -> dict[str, Any] | None:
        with self._conn() as con:
            row = con.execute(
                "SELECT * FROM learned_skills WHERE note_id = ?", (note_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_related(
        self, *, error_kind: str = "", tool: str = "", exclude_skill_id: str = "", limit: int = 3
    ) -> list[dict[str, Any]]:
        """Скіли тієї ж природи (kind або tool) — кандидати на wikilink-звʼязки."""
        with self._conn() as con:
            rows = con.execute(
                """
                SELECT * FROM learned_skills
                WHERE enabled = 1 AND note_id != '' AND skill_id != ?
                  AND (error_kind = ? OR tool = ?)
                ORDER BY updated_at DESC LIMIT ?
                """,
                (exclude_skill_id, error_kind, tool, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def update_from_fix(
        self,
        skill_id: str,
        *,
        title: str,
        instruction: str,
    ) -> bool:
        """Оновити скіл після повторної пари error→fix (hit_count + інструкція в БД)."""
        ts = _now()
        with self._conn() as con:
            cur = con.execute(
                """
                UPDATE learned_skills
                SET title = ?, instruction = ?, hit_count = hit_count + 1, updated_at = ?
                WHERE skill_id = ?
                """,
                (title, instruction, ts, skill_id),
            )
            return cur.rowcount > 0

    def record_use(self, skill_id: str) -> None:
        with self._conn() as con:
            con.execute(
                "UPDATE learned_skills SET use_count = use_count + 1, updated_at = ? "
                "WHERE skill_id = ?",
                (_now(), skill_id),
            )

    def list_skills(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._conn() as con:
            rows = con.execute(
                "SELECT * FROM learned_skills ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_skill(self, skill_id: str) -> dict[str, Any] | None:
        with self._conn() as con:
            row = con.execute(
                "SELECT * FROM learned_skills WHERE skill_id = ?", (skill_id,)
            ).fetchone()
        return dict(row) if row else None

    def delete_skill(self, skill_id: str) -> bool:
        with self._conn() as con:
            cur = con.execute(
                "DELETE FROM learned_skills WHERE skill_id = ?", (skill_id,)
            )
            return cur.rowcount > 0

    def set_enabled(self, skill_id: str, enabled: bool) -> bool:
        with self._conn() as con:
            cur = con.execute(
                "UPDATE learned_skills SET enabled = ?, updated_at = ? WHERE skill_id = ?",
                (1 if enabled else 0, _now(), skill_id),
            )
            return cur.rowcount > 0

    def rename_note_id(self, old_note_id: str, new_note_id: str) -> None:
        row = self.find_by_note(old_note_id)
        if not row:
            return
        ts = _now()
        with self._conn() as con:
            con.execute(
                "UPDATE learned_skills SET note_id = ?, updated_at = ? WHERE skill_id = ?",
                (new_note_id, ts, row["skill_id"]),
            )

    def merge_note_ids(self, primary_note_id: str, secondary_note_id: str) -> None:
        """Після злиття дублікатів memory-нотаток — один рядок у learned_skills."""
        primary = self.find_by_note(primary_note_id)
        secondary = self.find_by_note(secondary_note_id)
        if not secondary:
            return
        ts = _now()
        if primary:
            with self._conn() as con:
                con.execute(
                    """
                    UPDATE learned_skills
                    SET hit_count = hit_count + ?, use_count = use_count + ?, updated_at = ?
                    WHERE skill_id = ?
                    """,
                    (
                        secondary.get("hit_count", 0),
                        secondary.get("use_count", 0),
                        ts,
                        primary["skill_id"],
                    ),
                )
            self.delete_skill(secondary["skill_id"])
        else:
            with self._conn() as con:
                con.execute(
                    """
                    UPDATE learned_skills SET note_id = ?, updated_at = ? WHERE skill_id = ?
                    """,
                    (primary_note_id, ts, secondary["skill_id"]),
                )


skill_store = SkillStore()
