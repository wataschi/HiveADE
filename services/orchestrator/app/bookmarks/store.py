"""Bookmarks SQLite store — shared by REST API and MCP bridge."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.bookmarks.import_html import parse_bookmarks_html
from app.bookmarks.url_guard import UrlValidationError, domain_from_url, normalize_url
from app.config import settings

DEFAULT_CATEGORY = "Uncategorized"
SOURCES = frozenset({"manual", "import", "agent"})
PIN_MIN = 1
PIN_MAX = 99


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _db_path() -> Path:
    return Path(settings.bookmarks_db)


@contextmanager
def _conn():
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()


_CREATE_BOOKMARKS = """
CREATE TABLE bookmarks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'Uncategorized',
    tags TEXT NOT NULL DEFAULT '[]',
    visit_count INTEGER NOT NULL DEFAULT 0,
    last_opened_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'manual',
    pin_position INTEGER
)
"""

_CREATE_FTS = """
CREATE VIRTUAL TABLE bookmarks_fts USING fts5(
    title, url, description, tags,
    content='bookmarks',
    content_rowid='id'
)
"""

_FTS_TRIGGERS = [
    """
    CREATE TRIGGER bookmarks_ai AFTER INSERT ON bookmarks BEGIN
        INSERT INTO bookmarks_fts(rowid, title, url, description, tags)
        VALUES (new.id, new.title, new.url, new.description, new.tags);
    END
    """,
    """
    CREATE TRIGGER bookmarks_ad AFTER DELETE ON bookmarks BEGIN
        INSERT INTO bookmarks_fts(bookmarks_fts, rowid, title, url, description, tags)
        VALUES ('delete', old.id, old.title, old.url, old.description, old.tags);
    END
    """,
    """
    CREATE TRIGGER bookmarks_au AFTER UPDATE ON bookmarks BEGIN
        INSERT INTO bookmarks_fts(bookmarks_fts, rowid, title, url, description, tags)
        VALUES ('delete', old.id, old.title, old.url, old.description, old.tags);
        INSERT INTO bookmarks_fts(rowid, title, url, description, tags)
        VALUES (new.id, new.title, new.url, new.description, new.tags);
    END
    """,
]


def _migrate_db(con: sqlite3.Connection) -> None:
    cols = {r["name"] for r in con.execute("PRAGMA table_info(bookmarks)").fetchall()}
    if "pin_position" not in cols:
        con.execute("ALTER TABLE bookmarks ADD COLUMN pin_position INTEGER")
    con.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_bookmarks_pin_position "
        "ON bookmarks(pin_position) WHERE pin_position IS NOT NULL"
    )


def init_db() -> None:
    with _conn() as con:
        row = con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='bookmarks'"
        ).fetchone()
        if row is None:
            con.execute(_CREATE_BOOKMARKS)
            con.execute("CREATE INDEX idx_bookmarks_category ON bookmarks(category)")
            con.execute("CREATE INDEX idx_bookmarks_visit ON bookmarks(visit_count DESC)")
            con.execute(_CREATE_FTS)
            for sql in _FTS_TRIGGERS:
                con.execute(sql)
            _rebuild_fts(con)
        else:
            _migrate_db(con)


def _rebuild_fts(con: sqlite3.Connection) -> None:
    con.execute("INSERT INTO bookmarks_fts(bookmarks_fts) VALUES('rebuild')")


def _parse_tags(raw: str | list[str] | None) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(t).strip() for t in raw if str(t).strip()]
    text = str(raw).strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            data = json.loads(text)
            if isinstance(data, list):
                return [str(t).strip() for t in data if str(t).strip()]
        except json.JSONDecodeError:
            pass
    return [t.strip() for t in text.split(",") if t.strip()]


def _tags_json(tags: list[str] | str | None) -> str:
    return json.dumps(_parse_tags(tags), ensure_ascii=False)


def _normalize_pin(raw: int | str | None) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        pos = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"pin_position must be {PIN_MIN}-{PIN_MAX}") from exc
    if pos <= 0:
        return None
    if pos < PIN_MIN or pos > PIN_MAX:
        raise ValueError(f"pin_position must be {PIN_MIN}-{PIN_MAX}")
    return pos


def _assign_pin(con: sqlite3.Connection, bookmark_id: int, position: int | None) -> None:
    if position is None:
        con.execute("UPDATE bookmarks SET pin_position = NULL WHERE id = ?", (bookmark_id,))
        return
    con.execute(
        "UPDATE bookmarks SET pin_position = NULL WHERE pin_position = ? AND id != ?",
        (position, bookmark_id),
    )
    con.execute("UPDATE bookmarks SET pin_position = ? WHERE id = ?", (position, bookmark_id))


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    tags = _parse_tags(row["tags"])
    url = row["url"]
    pin = row["pin_position"]
    return {
        "id": row["id"],
        "url": url,
        "title": row["title"],
        "description": row["description"],
        "category": row["category"],
        "tags": tags,
        "visit_count": row["visit_count"],
        "last_opened_at": row["last_opened_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "source": row["source"],
        "pin_position": pin,
        "domain": domain_from_url(url),
    }


def list_bookmarks(
    *,
    q: str | None = None,
    category: str | None = None,
    tag: str | None = None,
    limit: int = 500,
    offset: int = 0,
) -> list[dict[str, Any]]:
    init_db()
    limit = max(1, min(limit, 2000))
    offset = max(0, offset)
    params: list[Any] = []
    clauses: list[str] = []

    if category:
        clauses.append("category = ?")
        params.append(category.strip())

    if tag:
        tag_lit = json.dumps(tag.strip())
        clauses.append("(tags LIKE ? OR tags LIKE ? OR tags LIKE ?)")
        params.extend([f'"{tag.strip()}"', f'"{tag.strip()}",', f', "{tag.strip()}"'])

    if q and q.strip():
        query = q.strip()
        fts_query = " OR ".join(f'"{part}"' for part in query.split() if part)
        if fts_query:
            sql = """
                SELECT b.* FROM bookmarks b
                JOIN bookmarks_fts ON bookmarks_fts.rowid = b.id
                WHERE bookmarks_fts MATCH ?
            """
            params_fts = [fts_query]
            if clauses:
                sql += " AND " + " AND ".join(clauses)
                params_fts.extend(params)
            sql += " ORDER BY b.visit_count DESC, b.title LIMIT ? OFFSET ?"
            params_fts.extend([limit, offset])
            with _conn() as con:
                rows = con.execute(sql, params_fts).fetchall()
            if rows:
                return [_row_to_dict(r) for r in rows]
        # LIKE fallback
        like = f"%{query.lower()}%"
        clauses.append(
            "(LOWER(title) LIKE ? OR LOWER(url) LIKE ? OR LOWER(description) LIKE ? OR LOWER(tags) LIKE ?)"
        )
        params.extend([like, like, like, like])

    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"SELECT * FROM bookmarks{where} ORDER BY category, title LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    with _conn() as con:
        rows = con.execute(sql, params).fetchall()
    return [_row_to_dict(r) for r in rows]


def search_bookmarks(query: str, limit: int = 50) -> list[dict[str, Any]]:
    return list_bookmarks(q=query, limit=limit)


def get_tiles(limit: int = 12) -> list[dict[str, Any]]:
    """Pinned slots (1..limit) first, then fill gaps with popular unpinned bookmarks."""
    init_db()
    limit = max(1, min(limit, PIN_MAX))
    with _conn() as con:
        pinned_rows = con.execute(
            """
            SELECT * FROM bookmarks
            WHERE pin_position IS NOT NULL AND pin_position BETWEEN ? AND ?
            ORDER BY pin_position
            """,
            (PIN_MIN, limit),
        ).fetchall()
        pinned = [_row_to_dict(r) for r in pinned_rows]
        pinned_ids = {b["id"] for b in pinned}
        placeholders = ",".join("?" * len(pinned_ids)) if pinned_ids else ""
        exclude_sql = f" AND id NOT IN ({placeholders})" if pinned_ids else ""
        popular_params: list[Any] = list(pinned_ids)
        popular_params.append(limit)
        popular_rows = con.execute(
            f"""
            SELECT * FROM bookmarks
            WHERE pin_position IS NULL{exclude_sql}
            ORDER BY
                CASE WHEN visit_count > 0 THEN 0 ELSE 1 END,
                visit_count DESC,
                last_opened_at DESC,
                updated_at DESC
            LIMIT ?
            """,
            popular_params,
        ).fetchall()

    slots: list[dict[str, Any] | None] = [None] * limit
    for b in pinned:
        pos = b.get("pin_position")
        if isinstance(pos, int) and PIN_MIN <= pos <= limit:
            slots[pos - 1] = b

    pop_iter = iter(_row_to_dict(r) for r in popular_rows)
    for i in range(limit):
        if slots[i] is None:
            try:
                slots[i] = next(pop_iter)
            except StopIteration:
                break

    return [s for s in slots if s is not None]


def get_popular(limit: int = 12) -> list[dict[str, Any]]:
    return get_tiles(limit=limit)


def get_bookmark(*, bookmark_id: int | None = None, url: str | None = None) -> dict[str, Any] | None:
    init_db()
    with _conn() as con:
        if bookmark_id is not None:
            row = con.execute("SELECT * FROM bookmarks WHERE id = ?", (bookmark_id,)).fetchone()
        elif url:
            try:
                norm = normalize_url(url)
            except UrlValidationError:
                return None
            row = con.execute("SELECT * FROM bookmarks WHERE url = ?", (norm,)).fetchone()
        else:
            return None
    return _row_to_dict(row) if row else None


def create_bookmark(
    url: str,
    *,
    title: str = "",
    description: str = "",
    category: str = DEFAULT_CATEGORY,
    tags: list[str] | str | None = None,
    source: str = "manual",
    pin_position: int | None = None,
) -> dict[str, Any]:
    init_db()
    norm = normalize_url(url)
    cat = (category or DEFAULT_CATEGORY).strip() or DEFAULT_CATEGORY
    src = source if source in SOURCES else "manual"
    pin: int | None = None
    if pin_position is not None:
        pin = _normalize_pin(pin_position)
    ts = _now()
    title_val = (title or "").strip() or norm
    tags_val = _tags_json(tags)
    with _conn() as con:
        try:
            cur = con.execute(
                """
                INSERT INTO bookmarks (
                    url, title, description, category, tags,
                    created_at, updated_at, source, pin_position
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (norm, title_val, (description or "").strip(), cat, tags_val, ts, ts, src, pin),
            )
            bookmark_id = cur.lastrowid
            if pin is not None:
                _assign_pin(con, bookmark_id, pin)
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"bookmark already exists: {norm}") from exc
        row = con.execute("SELECT * FROM bookmarks WHERE id = ?", (bookmark_id,)).fetchone()
    return _row_to_dict(row)


def update_bookmark(
    bookmark_id: int,
    *,
    url: str | None = None,
    title: str | None = None,
    description: str | None = None,
    category: str | None = None,
    tags: list[str] | str | None = None,
    pin_position: int | None = None,
    pin_position_set: bool = False,
) -> dict[str, Any]:
    init_db()
    existing = get_bookmark(bookmark_id=bookmark_id)
    if not existing:
        raise ValueError(f"bookmark #{bookmark_id} not found")

    updates: dict[str, Any] = {"updated_at": _now()}
    if url is not None:
        updates["url"] = normalize_url(url)
    if title is not None:
        updates["title"] = title.strip()
    if description is not None:
        updates["description"] = description.strip()
    if category is not None:
        updates["category"] = category.strip() or DEFAULT_CATEGORY
    if tags is not None:
        updates["tags"] = _tags_json(tags)

    pin_value: int | None | object = ...
    if pin_position_set:
        pin_value = _normalize_pin(pin_position)

    sets = ", ".join(f"{k} = ?" for k in updates)
    with _conn() as con:
        try:
            con.execute(f"UPDATE bookmarks SET {sets} WHERE id = ?", (*updates.values(), bookmark_id))
            if pin_position_set:
                assert pin_value is not ...
                _assign_pin(con, bookmark_id, pin_value)  # type: ignore[arg-type]
        except sqlite3.IntegrityError as exc:
            raise ValueError("URL already used by another bookmark") from exc
    updated = get_bookmark(bookmark_id=bookmark_id)
    assert updated is not None
    return updated


def delete_bookmark(bookmark_id: int) -> bool:
    init_db()
    with _conn() as con:
        cur = con.execute("DELETE FROM bookmarks WHERE id = ?", (bookmark_id,))
    return cur.rowcount > 0


def record_open(bookmark_id: int) -> dict[str, Any] | None:
    init_db()
    ts = _now()
    with _conn() as con:
        con.execute(
            """
            UPDATE bookmarks
            SET visit_count = visit_count + 1, last_opened_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (ts, ts, bookmark_id),
        )
    return get_bookmark(bookmark_id=bookmark_id)


def list_categories() -> list[dict[str, Any]]:
    init_db()
    with _conn() as con:
        rows = con.execute(
            """
            SELECT category, COUNT(*) AS count
            FROM bookmarks
            GROUP BY category
            ORDER BY count DESC, category
            """
        ).fetchall()
    return [{"category": r["category"], "count": r["count"]} for r in rows]


def list_tags() -> list[dict[str, Any]]:
    init_db()
    counts: dict[str, int] = {}
    with _conn() as con:
        rows = con.execute("SELECT tags FROM bookmarks").fetchall()
    for row in rows:
        for tag in _parse_tags(row["tags"]):
            counts[tag] = counts.get(tag, 0) + 1
    return [{"tag": t, "count": n} for t, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]


def import_html_content(html: str) -> dict[str, Any]:
    init_db()
    items = parse_bookmarks_html(html)
    imported = 0
    skipped = 0
    errors: list[str] = []

    for item in items:
        raw_url = item.get("url", "")
        try:
            norm = normalize_url(raw_url)
        except UrlValidationError as exc:
            errors.append(f"{raw_url[:80]}: {exc}")
            skipped += 1
            continue
        try:
            create_bookmark(
                norm,
                title=item.get("title", ""),
                description=item.get("description", ""),
                category=item.get("category", DEFAULT_CATEGORY),
                source="import",
            )
            imported += 1
        except ValueError:
            skipped += 1

    return {
        "imported": imported,
        "skipped": skipped,
        "errors": errors[:50],
        "total_parsed": len(items),
    }


def format_bookmark_line(b: dict[str, Any]) -> str:
    tags = ", ".join(b.get("tags") or [])
    tag_part = f" [{tags}]" if tags else ""
    pin = b.get("pin_position")
    pin_part = f" pin={pin}" if pin else ""
    return f"#{b['id']} {b['title']} | {b['url']} | {b['category']}{tag_part}{pin_part}"


def format_bookmark_summary(b: dict[str, Any]) -> str:
    pin = b.get("pin_position")
    pin_part = f" pin={pin}" if pin else ""
    return f"#{b['id']} {b['title']} — {b['url']}{pin_part}"


def format_bookmark_list(bookmarks: list[dict[str, Any]]) -> str:
    if not bookmarks:
        return "(empty)"
    return "\n".join(format_bookmark_line(b) for b in bookmarks)
