"""Vector index for BridgeMemory markdown notes (canonical files on volume)."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import numpy as np

from app.config import settings
from app.memory.chunking import chunk_text
from app.memory.embeddings import (
    embedding_dims,
    embedding_service,
    expected_stored_model_name,
    stored_model_name_for_backend,
    unpack_embedding,
)
from app.memory import parser as mp

_reindex_lock = threading.Lock()
_reindex_status: dict[str, Any] = {
    "running": False,
    "done": 0,
    "total": 0,
    "error": None,
    "current_note": "",
}
VECTOR_INDEX_SCHEMA_VERSION = 3


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class ChunkHit:
    note_id: str
    chunk_id: str
    chunk_index: int
    text: str
    score: float
    title: str = ""
    tags: list[str] | None = None
    section: str = ""
    created_at: str = ""
    is_skill: bool = False


class VectorMemoryStore:
    def __init__(self, db_path: str | None = None, memory_dir: str | None = None) -> None:
        self.db_path = Path(db_path or settings.hiveade_db)
        self.memory_dir = Path(memory_dir or settings.memory_dir)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.memory_dir.mkdir(parents=True, exist_ok=True)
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
                CREATE TABLE IF NOT EXISTS vec_notes (
                    note_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL DEFAULT '',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    file_path TEXT NOT NULL DEFAULT '',
                    body_hash TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT '',
                    indexed_at TEXT NOT NULL DEFAULT '',
                    deleted_at TEXT
                );
                CREATE TABLE IF NOT EXISTS vec_note_chunks (
                    chunk_id TEXT PRIMARY KEY,
                    note_id TEXT NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    char_start INTEGER NOT NULL DEFAULT 0,
                    char_end INTEGER NOT NULL DEFAULT 0,
                    FOREIGN KEY(note_id) REFERENCES vec_notes(note_id)
                );
                CREATE INDEX IF NOT EXISTS idx_vec_chunks_note ON vec_note_chunks(note_id);
                CREATE TABLE IF NOT EXISTS vec_note_embeddings (
                    chunk_id TEXT PRIMARY KEY,
                    model_name TEXT NOT NULL DEFAULT '',
                    dims INTEGER NOT NULL DEFAULT 0,
                    embedding BLOB NOT NULL,
                    FOREIGN KEY(chunk_id) REFERENCES vec_note_chunks(chunk_id)
                );
                CREATE TABLE IF NOT EXISTS vec_note_links (
                    from_id TEXT NOT NULL,
                    to_id TEXT NOT NULL,
                    label TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY(from_id, to_id)
                );
                CREATE TABLE IF NOT EXISTS vec_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL DEFAULT ''
                );
                """
            )
            self._migrate_schema(con)

    def _migrate_schema(self, con: sqlite3.Connection) -> None:
        chunk_cols = {r[1] for r in con.execute("PRAGMA table_info(vec_note_chunks)").fetchall()}
        if "section" not in chunk_cols:
            con.execute(
                "ALTER TABLE vec_note_chunks ADD COLUMN section TEXT NOT NULL DEFAULT ''"
            )
        note_cols = {r[1] for r in con.execute("PRAGMA table_info(vec_notes)").fetchall()}
        if "is_skill" not in note_cols:
            con.execute(
                "ALTER TABLE vec_notes ADD COLUMN is_skill INTEGER NOT NULL DEFAULT 0"
            )

    @staticmethod
    def _tags_match(tags: list[str], tag: str | None, exclude_tag: str | None) -> bool:
        lower = [t.lower() for t in tags]
        if tag and tag.lower() not in lower:
            return False
        if exclude_tag and exclude_tag.lower() in lower:
            return False
        return True

    def _index_schema_version(self) -> int:
        with self._conn() as con:
            row = con.execute(
                "SELECT value FROM vec_meta WHERE key = 'schema_version'"
            ).fetchone()
        if not row:
            return 0
        try:
            return int(row["value"])
        except ValueError:
            return 0

    def _set_index_schema_version(self, version: int) -> None:
        with self._conn() as con:
            con.execute(
                """
                INSERT INTO vec_meta (key, value) VALUES ('schema_version', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (str(version),),
            )

    def reindex_status(self) -> dict[str, Any]:
        return dict(_reindex_status)

    def _body_hash(self, text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def _note_path(self, note_id: str) -> Path:
        name = note_id if note_id.endswith(".md") else f"{note_id}.md"
        return self.memory_dir / Path(name).name

    def _parse_note_meta(self, path: Path, raw: str) -> tuple[str, list[str], str, bool]:
        parsed = mp.parse_note(path)
        return parsed.title, parsed.tags, parsed.created or _now(), parsed.is_skill

    def _delete_note_vectors(self, con: sqlite3.Connection, note_id: str) -> None:
        rows = con.execute(
            "SELECT chunk_id FROM vec_note_chunks WHERE note_id = ?",
            (note_id,),
        ).fetchall()
        for row in rows:
            con.execute("DELETE FROM vec_note_embeddings WHERE chunk_id = ?", (row["chunk_id"],))
        con.execute("DELETE FROM vec_note_chunks WHERE note_id = ?", (note_id,))
        con.execute("DELETE FROM vec_note_links WHERE from_id = ? OR to_id = ?", (note_id, note_id))
        con.execute("DELETE FROM vec_notes WHERE note_id = ?", (note_id,))

    def _store_links(self, con: sqlite3.Connection, note_id: str, raw: str) -> None:
        stem = Path(note_id).stem
        links = mp.parse_links(raw)
        for target in links:
            con.execute(
                """
                INSERT OR REPLACE INTO vec_note_links (from_id, to_id, label)
                VALUES (?, ?, ?)
                """,
                (note_id, f"{target}.md" if not target.endswith(".md") else target, target),
            )

    def reindex_note(
        self,
        note_id: str,
        *,
        on_progress: Callable[[str], None] | None = None,
    ) -> bool:
        """Index or re-index a single note from disk. Returns False if file missing."""
        if not settings.vector_memory_enabled:
            return False
        path = self._note_path(note_id)
        if not path.is_file():
            self.mark_deleted(note_id)
            return False
        raw = path.read_text(encoding="utf-8", errors="replace")
        body_hash = self._body_hash(raw)
        note_id = path.name
        title, tags, created, is_skill = self._parse_note_meta(path, raw)
        body = mp.strip_frontmatter(raw)
        chunks = chunk_text(
            f"{title}\n\n{body}",
            chunk_size=settings.vector_chunk_size,
            overlap=settings.vector_chunk_overlap,
        )
        if not chunks:
            from app.memory.chunking import TextChunk

            fallback = f"{title}\n\n{body}".strip() or title
            chunks = [TextChunk(0, fallback, 0, len(fallback))]
        chunks_text = [c.text for c in chunks]

        if on_progress:
            on_progress(f"{note_id} — embedding {len(chunks_text)} chunks")
        _reindex_status["current_note"] = note_id

        vectors = embedding_service.embed(chunks_text)
        from app.memory.embeddings import last_embed_backend

        model_name = stored_model_name_for_backend(last_embed_backend())
        dims = len(vectors[0]) if vectors else embedding_dims()
        now = _now()

        with self._conn() as con:
            existing = con.execute(
                "SELECT body_hash FROM vec_notes WHERE note_id = ? AND deleted_at IS NULL",
                (note_id,),
            ).fetchone()
            if existing and existing["body_hash"] == body_hash:
                stale = con.execute(
                    """
                    SELECT e.dims, e.model_name FROM vec_note_embeddings e
                    JOIN vec_note_chunks c ON c.chunk_id = e.chunk_id
                    WHERE c.note_id = ?
                    LIMIT 1
                    """,
                    (note_id,),
                ).fetchone()
                expected_dims = embedding_dims()
                expected_model = expected_stored_model_name()
                if stale and int(stale["dims"]) == expected_dims and stale["model_name"] == expected_model:
                    return True

            self._delete_note_vectors(con, note_id)
            con.execute(
                """
                INSERT INTO vec_notes
                (note_id, title, tags_json, file_path, body_hash, created_at, updated_at, indexed_at, deleted_at, is_skill)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
                ON CONFLICT(note_id) DO UPDATE SET
                    title=excluded.title,
                    tags_json=excluded.tags_json,
                    file_path=excluded.file_path,
                    body_hash=excluded.body_hash,
                    updated_at=excluded.updated_at,
                    indexed_at=excluded.indexed_at,
                    deleted_at=NULL,
                    is_skill=excluded.is_skill
                """,
                (
                    note_id,
                    title,
                    json.dumps(tags, ensure_ascii=False),
                    str(path),
                    body_hash,
                    created,
                    now,
                    now,
                    1 if is_skill else 0,
                ),
            )
            for i, (chunk, vec) in enumerate(zip(chunks, vectors)):
                chunk_id = f"{note_id}#{i}"
                text = chunk.text
                cs = chunk.char_start
                ce = chunk.char_end
                section = chunk.section or ""
                con.execute(
                    """
                    INSERT INTO vec_note_chunks
                    (chunk_id, note_id, chunk_index, text, char_start, char_end, section)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (chunk_id, note_id, i, text, cs, ce, section),
                )
                con.execute(
                    """
                    INSERT INTO vec_note_embeddings (chunk_id, model_name, dims, embedding)
                    VALUES (?, ?, ?, ?)
                    """,
                    (chunk_id, model_name, dims, embedding_service.pack(vec)),
                )
            self._store_links(con, note_id, raw)
        return True

    def mark_deleted(self, note_id: str) -> None:
        name = note_id if note_id.endswith(".md") else f"{note_id}.md"
        with self._conn() as con:
            self._delete_note_vectors(con, name)

    def rename_note(self, old_id: str, new_id: str) -> None:
        old_name = old_id if old_id.endswith(".md") else f"{old_id}.md"
        new_name = new_id if new_id.endswith(".md") else f"{new_id}.md"
        self.mark_deleted(old_name)
        if self._note_path(new_name).is_file():
            self.reindex_note(new_name)

    def reindex_all(
        self,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        with _reindex_lock:
            _reindex_status.update(
                {"running": True, "done": 0, "total": 0, "error": None, "current_note": ""}
            )
        paths = sorted(self.memory_dir.rglob("*.md"))
        total = len(paths)
        _reindex_status["total"] = total
        errors: list[str] = []
        for i, path in enumerate(paths):
            note_name = path.name
            _reindex_status["current_note"] = note_name
            if on_progress:
                on_progress(i, total, note_name)

            def _note_progress(msg: str, *, _i: int = i) -> None:
                _reindex_status["current_note"] = msg
                if on_progress:
                    on_progress(_i, total, msg)

            try:
                self.reindex_note(note_name, on_progress=_note_progress)
            except Exception as exc:
                errors.append(f"{note_name}: {exc}")
            done = i + 1
            _reindex_status["done"] = done
            if on_progress:
                on_progress(done, total, note_name)
        _reindex_status["running"] = False
        _reindex_status["current_note"] = ""
        _reindex_status["error"] = errors[0] if errors else None
        if not errors:
            self._set_index_schema_version(VECTOR_INDEX_SCHEMA_VERSION)
        return {"indexed": total - len(errors), "total": total, "errors": errors[:20]}

    def get_indexed_at(self, note_id: str) -> str | None:
        name = note_id if note_id.endswith(".md") else f"{note_id}.md"
        with self._conn() as con:
            row = con.execute(
                "SELECT indexed_at FROM vec_notes WHERE note_id = ? AND deleted_at IS NULL",
                (name,),
            ).fetchone()
        return row["indexed_at"] if row else None

    def keyword_search(
        self,
        query: str,
        *,
        tag: str | None = None,
        exclude_tag: str | None = None,
        limit: int = 20,
    ) -> list[tuple[str, float]]:
        q = (query or "").lower().strip()
        if not q:
            return []
        hits: list[tuple[str, float]] = []
        with self._conn() as con:
            rows = con.execute(
                """
                SELECT note_id, title, tags_json, is_skill FROM vec_notes
                WHERE deleted_at IS NULL
                """
            ).fetchall()
        if rows:
            for row in rows:
                tags = json.loads(row["tags_json"] or "[]")
                if exclude_tag == "skill" and int(row["is_skill"] or 0):
                    continue
                if not self._tags_match(tags, tag, exclude_tag):
                    continue
                note_id = row["note_id"]
                path = self._note_path(note_id)
                if not path.is_file():
                    continue
                raw = path.read_text(encoding="utf-8", errors="replace")
                text_lower = raw.lower()
                name_lower = note_id.lower()
                score = 0.0
                if q in name_lower:
                    score += 3.0
                if q in text_lower:
                    score += 1.0 + text_lower.count(q) * 0.1
                for w in q.split():
                    if len(w) > 2 and w in text_lower:
                        score += 0.3
                if score > 0:
                    hits.append((note_id, score))
        else:
            for path in sorted(self.memory_dir.glob("*.md")):
                raw = path.read_text(encoding="utf-8", errors="replace")
                tags = mp.parse_tags(raw)
                if exclude_tag == "skill" and mp.is_skill_note(raw, path.name):
                    continue
                if not self._tags_match(tags, tag, exclude_tag):
                    continue
                text_lower = raw.lower()
                name_lower = path.name.lower()
                score = 0.0
                if q in name_lower:
                    score += 3.0
                if q in text_lower:
                    score += 1.0 + text_lower.count(q) * 0.1
                for w in q.split():
                    if len(w) > 2 and w in text_lower:
                        score += 0.3
                if score > 0:
                    hits.append((path.name, score))
        hits.sort(key=lambda x: -x[1])
        return hits[:limit]

    def semantic_search(
        self,
        query: str,
        *,
        tag: str | None = None,
        exclude_tag: str | None = None,
        limit: int = 10,
    ) -> list[ChunkHit]:
        if not settings.vector_memory_enabled:
            return []
        qvec = embedding_service.embed_query(query)
        qarr = np.array(qvec, dtype=np.float32)
        norm = np.linalg.norm(qarr)
        if norm > 0:
            qarr = qarr / norm

        with self._conn() as con:
            rows = con.execute(
                """
                SELECT c.chunk_id, c.note_id, c.chunk_index, c.text, c.section,
                       n.title, n.tags_json, n.created_at, n.is_skill, e.embedding
                FROM vec_note_chunks c
                JOIN vec_notes n ON n.note_id = c.note_id
                JOIN vec_note_embeddings e ON e.chunk_id = c.chunk_id
                WHERE n.deleted_at IS NULL
                """
            ).fetchall()
        if not rows:
            return []

        filtered: list[Any] = []
        for row in rows:
            tags = json.loads(row["tags_json"] or "[]")
            if exclude_tag == "skill" and int(row["is_skill"] or 0):
                continue
            if not self._tags_match(tags, tag, exclude_tag):
                continue
            filtered.append(row)
        if not filtered:
            return []

        matrix = np.vstack([unpack_embedding(r["embedding"]) for r in filtered]).astype(np.float32)
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        matrix = matrix / np.maximum(norms, 1e-9)
        scores = matrix @ qarr

        min_score = max(0.05, settings.memory_semantic_min_score)
        top_n = min(len(filtered), max(limit * 3, limit))
        if top_n <= 0:
            return []
        idx = np.argpartition(-scores, min(top_n - 1, len(scores) - 1))[:top_n]
        idx = idx[np.argsort(-scores[idx])]

        results: list[ChunkHit] = []
        for i in idx:
            if scores[i] <= min_score:
                continue
            row = filtered[int(i)]
            tags = json.loads(row["tags_json"] or "[]")
            results.append(
                ChunkHit(
                    note_id=row["note_id"],
                    chunk_id=row["chunk_id"],
                    chunk_index=int(row["chunk_index"]),
                    text=row["text"],
                    score=float(scores[i]),
                    title=row["title"] or "",
                    tags=tags,
                    section=row["section"] or "",
                    created_at=row["created_at"] or "",
                    is_skill=bool(int(row["is_skill"] or 0)),
                )
            )
            if len(results) >= limit:
                break
        return results

    def hybrid_search(
        self,
        query: str,
        *,
        tag: str | None = None,
        exclude_tag: str | None = None,
        limit: int | None = None,
    ) -> list[str]:
        """RRF fusion of keyword + semantic → note filenames."""
        lim = limit or settings.vector_search_top_k
        sem = self.semantic_search(query, tag=tag, exclude_tag=exclude_tag, limit=lim * 3)
        kw = self.keyword_search(query, tag=tag, exclude_tag=exclude_tag, limit=lim * 3)

        rrf_k = 60
        scores: dict[str, float] = {}
        for rank, hit in enumerate(sem):
            scores[hit.note_id] = scores.get(hit.note_id, 0.0) + 1.0 / (rrf_k + rank + 1)
        for rank, (note_id, _) in enumerate(kw):
            scores[note_id] = scores.get(note_id, 0.0) + 1.0 / (rrf_k + rank + 1)

        # Graph boost: notes linked to top hits
        top_ids = list(scores.keys())[:5]
        with self._conn() as con:
            for nid in top_ids:
                linked = con.execute(
                    "SELECT to_id FROM vec_note_links WHERE from_id = ?",
                    (nid,),
                ).fetchall()
                for row in linked:
                    tid = row["to_id"]
                    scores[tid] = scores.get(tid, 0.0) + 0.05
                backlinks = con.execute(
                    "SELECT from_id FROM vec_note_links WHERE to_id = ?",
                    (nid,),
                ).fetchall()
                for row in backlinks:
                    fid = row["from_id"]
                    scores[fid] = scores.get(fid, 0.0) + 0.05

        ranked = sorted(scores.items(), key=lambda x: -x[1])
        return [note_id for note_id, _ in ranked[:lim]]

    def index_stats(self) -> dict[str, Any]:
        """Summary for /health and ops dashboards."""
        with self._conn() as con:
            notes = con.execute(
                "SELECT COUNT(*) AS n FROM vec_notes WHERE deleted_at IS NULL"
            ).fetchone()["n"]
            chunks = con.execute("SELECT COUNT(*) AS n FROM vec_note_chunks").fetchone()["n"]
            meta = con.execute(
                """
                SELECT dims, model_name, COUNT(*) AS cnt
                FROM vec_note_embeddings
                GROUP BY dims, model_name
                ORDER BY cnt DESC
                LIMIT 3
                """
            ).fetchall()
        variants = [
            {"dims": int(r["dims"]), "model": r["model_name"], "chunks": int(r["cnt"])}
            for r in meta
        ]
        expected = expected_stored_model_name()
        return {
            "indexed_notes": int(notes),
            "chunks": int(chunks),
            "variants": variants,
            "expected_dims": embedding_dims(),
            "expected_model": expected,
            "md_notes": self._md_note_count(),
            "schema_version": self._index_schema_version(),
        }

    def _md_note_count(self) -> int:
        return len(list(self.memory_dir.glob("*.md")))

    def index_has_hash_fallback(self) -> bool:
        if settings.embedding_offline:
            return False
        stats = self.index_stats()
        return any(v["model"] == "hash-fallback" for v in stats.get("variants") or [])

    def index_needs_rebuild(self) -> bool:
        """True якщо потрібен reindex (перший деплой, зміна моделі/dims, hash→api)."""
        if not settings.vector_memory_enabled:
            return False
        md_count = self._md_note_count()
        if md_count == 0:
            return False
        stats = self.index_stats()
        if stats["indexed_notes"] == 0:
            return True
        if stats["indexed_notes"] < md_count:
            return True
        if self._index_schema_version() < VECTOR_INDEX_SCHEMA_VERSION:
            return True
        expected = stats["expected_model"]
        expected_dims = stats["expected_dims"]
        for variant in stats.get("variants") or []:
            if int(variant["dims"]) != expected_dims:
                return True
            model = variant["model"]
            if model == "hash-fallback":
                continue
            if model != expected:
                return True
        return False


vector_store = VectorMemoryStore()
