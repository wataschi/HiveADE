"""QA SQLite store — projects, cases, suites, runs, explorations."""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.bookmarks.url_guard import UrlValidationError
from app.config import settings
from app.qa.url_guard import default_allowed_hosts, validate_qa_url

PRIORITIES = frozenset({"P0", "P1", "P2", "P3"})
CASE_TYPES = frozenset({"manual", "automated", "hybrid"})
CASE_SOURCES = frozenset({"manual", "ai", "import"})
CASE_STATUSES = frozenset({"draft", "ready", "deprecated"})
RUN_STATES = frozenset({"pending", "running", "passed", "failed", "cancelled"})
ITEM_STATUSES = frozenset({"pending", "running", "passed", "failed", "blocked", "skipped"})
EXPLORATION_STATES = frozenset({"pending", "exploring", "needs_credentials", "completed", "failed"})
ENVIRONMENTS = frozenset({"test", "prod", "custom"})
STRATEGIES = frozenset({"smoke", "regression", "custom"})


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _db_path() -> Path:
    return Path(settings.qa_db)


def _json_load(raw: str | None, default: Any = None) -> Any:
    if not raw:
        return default if default is not None else {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default if default is not None else {}


def _json_dump(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)


@contextmanager
def _conn():
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        yield con
        con.commit()
    finally:
        con.close()


_SCHEMA = """
CREATE TABLE IF NOT EXISTS qa_auth_profiles (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    name TEXT NOT NULL,
    login_url TEXT NOT NULL DEFAULT '',
    username_enc TEXT NOT NULL DEFAULT '',
    password_enc TEXT NOT NULL DEFAULT '',
    mfa_notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS qa_projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    slug TEXT NOT NULL UNIQUE,
    base_url_test TEXT NOT NULL,
    base_url_prod TEXT NOT NULL DEFAULT '',
    allowed_hosts_json TEXT NOT NULL DEFAULT '[]',
    config_json TEXT NOT NULL DEFAULT '{}',
    auth_profile_id TEXT,
    tags_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS qa_explorations (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    job_id TEXT,
    base_url TEXT NOT NULL,
    environment TEXT NOT NULL DEFAULT 'test',
    intent TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'pending',
    pages_visited_json TEXT NOT NULL DEFAULT '[]',
    elements_json TEXT NOT NULL DEFAULT '[]',
    screenshots_json TEXT NOT NULL DEFAULT '[]',
    auth_state TEXT NOT NULL DEFAULT 'anonymous',
    exploration_log_json TEXT NOT NULL DEFAULT '[]',
    error_message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS qa_generation_jobs (
    job_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    exploration_id TEXT,
    prompt TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'pending',
    result_case_ids_json TEXT NOT NULL DEFAULT '[]',
    error_message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS qa_test_cases (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    priority TEXT NOT NULL DEFAULT 'P1',
    type TEXT NOT NULL DEFAULT 'hybrid',
    preconditions TEXT NOT NULL DEFAULT '',
    steps_json TEXT NOT NULL DEFAULT '[]',
    expected_result TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    source TEXT NOT NULL DEFAULT 'manual',
    status TEXT NOT NULL DEFAULT 'draft',
    version INTEGER NOT NULL DEFAULT 1,
    script_path TEXT NOT NULL DEFAULT '',
    exploration_id TEXT,
    grounding_score REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS qa_suites (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    strategy TEXT NOT NULL DEFAULT 'custom',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS qa_suite_items (
    suite_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    order_index INTEGER NOT NULL DEFAULT 0,
    stop_on_failure INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (suite_id, case_id)
);

CREATE TABLE IF NOT EXISTS qa_runs (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    suite_id TEXT,
    case_id TEXT,
    environment TEXT NOT NULL DEFAULT 'test',
    base_url TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending',
    triggered_by TEXT NOT NULL DEFAULT 'ui',
    summary_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS qa_run_items (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    order_index INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    mechanical_verdict TEXT NOT NULL DEFAULT '',
    llm_verdict TEXT NOT NULL DEFAULT '',
    llm_confidence REAL NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    error_message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS qa_step_results (
    id TEXT PRIMARY KEY,
    run_item_id TEXT NOT NULL,
    step_index INTEGER NOT NULL,
    action TEXT NOT NULL DEFAULT '',
    expected TEXT NOT NULL DEFAULT '',
    actual TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    evidence_json TEXT NOT NULL DEFAULT '{}'
);

CREATE VIRTUAL TABLE IF NOT EXISTS qa_cases_fts USING fts5(
    title, description, steps_text,
    content='qa_test_cases',
    content_rowid='rowid'
);
"""


def init_db() -> None:
    with _conn() as con:
        con.executescript(_SCHEMA)
        con.execute("CREATE INDEX IF NOT EXISTS idx_qa_cases_project ON qa_test_cases(project_id)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_qa_runs_project ON qa_runs(project_id)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_qa_run_items_run ON qa_run_items(run_id)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_qa_explorations_project ON qa_explorations(project_id)")


def _row_project(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "slug": row["slug"],
        "base_url_test": row["base_url_test"],
        "base_url_prod": row["base_url_prod"],
        "allowed_hosts": _json_load(row["allowed_hosts_json"], []),
        "config": _json_load(row["config_json"], {}),
        "auth_profile_id": row["auth_profile_id"],
        "tags": _json_load(row["tags_json"], []),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _row_case(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "title": row["title"],
        "description": row["description"],
        "priority": row["priority"],
        "type": row["type"],
        "preconditions": row["preconditions"],
        "steps": _json_load(row["steps_json"], []),
        "expected_result": row["expected_result"],
        "tags": _json_load(row["tags_json"], []),
        "source": row["source"],
        "status": row["status"],
        "version": row["version"],
        "script_path": row["script_path"],
        "exploration_id": row["exploration_id"],
        "grounding_score": row["grounding_score"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _row_exploration(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "job_id": row["job_id"],
        "base_url": row["base_url"],
        "environment": row["environment"],
        "intent": row["intent"],
        "state": row["state"],
        "pages_visited": _json_load(row["pages_visited_json"], []),
        "elements": _json_load(row["elements_json"], []),
        "screenshots": _json_load(row["screenshots_json"], []),
        "auth_state": row["auth_state"],
        "exploration_log": _json_load(row["exploration_log_json"], []),
        "error_message": row["error_message"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _slugify(name: str) -> str:
    s = "".join(c if c.isalnum() else "-" for c in name.lower()).strip("-")
    while "--" in s:
        s = s.replace("--", "-")
    return s or "project"


# --- Projects ---


def list_projects() -> list[dict[str, Any]]:
    init_db()
    with _conn() as con:
        rows = con.execute("SELECT * FROM qa_projects ORDER BY name").fetchall()
    return [_row_project(r) for r in rows]


def get_project(project_id: str) -> dict[str, Any] | None:
    init_db()
    with _conn() as con:
        row = con.execute("SELECT * FROM qa_projects WHERE id = ?", (project_id,)).fetchone()
    return _row_project(row) if row else None


def create_project(
    name: str,
    base_url_test: str,
    base_url_prod: str = "",
    allowed_hosts: list[str] | None = None,
    config: dict[str, Any] | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    init_db()
    test_url = validate_qa_url(base_url_test)
    prod_url = validate_qa_url(base_url_prod) if base_url_prod.strip() else ""
    hosts = allowed_hosts or default_allowed_hosts(test_url, prod_url)
    for h in hosts:
        validate_qa_url(f"https://{h}/")
    pid = str(uuid.uuid4())
    slug = _slugify(name)
    ts = _now()
    with _conn() as con:
        existing = con.execute("SELECT id FROM qa_projects WHERE slug = ?", (slug,)).fetchone()
        if existing:
            slug = f"{slug}-{pid[:8]}"
        con.execute(
            """
            INSERT INTO qa_projects
            (id, name, slug, base_url_test, base_url_prod, allowed_hosts_json,
             config_json, tags_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pid,
                name.strip(),
                slug,
                test_url,
                prod_url,
                _json_dump(hosts),
                _json_dump(config or {}),
                _json_dump(tags or []),
                ts,
                ts,
            ),
        )
    return get_project(pid)  # type: ignore[return-value]


def update_project(project_id: str, **fields: Any) -> dict[str, Any] | None:
    init_db()
    proj = get_project(project_id)
    if not proj:
        return None
    if "base_url_test" in fields and fields["base_url_test"]:
        fields["base_url_test"] = validate_qa_url(
            fields["base_url_test"], proj.get("allowed_hosts")
        )
    if "base_url_prod" in fields and fields["base_url_prod"]:
        fields["base_url_prod"] = validate_qa_url(
            fields["base_url_prod"], proj.get("allowed_hosts")
        )
    mapping = {
        "name": "name",
        "base_url_test": "base_url_test",
        "base_url_prod": "base_url_prod",
        "auth_profile_id": "auth_profile_id",
    }
    sets: list[str] = []
    vals: list[Any] = []
    for key, col in mapping.items():
        if key in fields and fields[key] is not None:
            sets.append(f"{col} = ?")
            vals.append(fields[key])
    if "allowed_hosts" in fields and fields["allowed_hosts"] is not None:
        sets.append("allowed_hosts_json = ?")
        vals.append(_json_dump(fields["allowed_hosts"]))
    if "config" in fields and fields["config"] is not None:
        sets.append("config_json = ?")
        vals.append(_json_dump(fields["config"]))
    if "tags" in fields and fields["tags"] is not None:
        sets.append("tags_json = ?")
        vals.append(_json_dump(fields["tags"]))
    if not sets:
        return proj
    sets.append("updated_at = ?")
    vals.append(_now())
    vals.append(project_id)
    with _conn() as con:
        con.execute(f"UPDATE qa_projects SET {', '.join(sets)} WHERE id = ?", vals)
    return get_project(project_id)


def delete_project(project_id: str) -> bool:
    init_db()
    with _conn() as con:
        cur = con.execute("DELETE FROM qa_projects WHERE id = ?", (project_id,))
    return cur.rowcount > 0


def resolve_base_url(project: dict[str, Any], environment: str) -> str:
    if environment == "prod" and project.get("base_url_prod"):
        return project["base_url_prod"]
    return project["base_url_test"]


# --- Test cases ---


def list_cases(
    project_id: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    init_db()
    sql = "SELECT * FROM qa_test_cases WHERE 1=1"
    params: list[Any] = []
    if project_id:
        sql += " AND project_id = ?"
        params.append(project_id)
    if status:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY updated_at DESC LIMIT ?"
    params.append(limit)
    with _conn() as con:
        rows = con.execute(sql, params).fetchall()
    return [_row_case(r) for r in rows]


def get_case(case_id: str) -> dict[str, Any] | None:
    init_db()
    with _conn() as con:
        row = con.execute("SELECT * FROM qa_test_cases WHERE id = ?", (case_id,)).fetchone()
    return _row_case(row) if row else None


def _compute_grounding(steps: list[dict[str, Any]]) -> float:
    if not steps:
        return 0.0
    verified = sum(
        1 for s in steps if (s.get("provenance") or {}).get("verified")
    )
    return round(verified / len(steps), 3)


def create_case(
    project_id: str,
    title: str,
    *,
    description: str = "",
    priority: str = "P1",
    case_type: str = "hybrid",
    preconditions: str = "",
    steps: list[dict[str, Any]] | None = None,
    expected_result: str = "",
    tags: list[str] | None = None,
    source: str = "manual",
    status: str = "draft",
    exploration_id: str | None = None,
) -> dict[str, Any]:
    init_db()
    if not get_project(project_id):
        raise ValueError("project not found")
    steps = steps or []
    grounding = _compute_grounding(steps)
    if source == "ai" and grounding < 1.0:
        status = "draft"
    cid = str(uuid.uuid4())
    ts = _now()
    with _conn() as con:
        con.execute(
            """
            INSERT INTO qa_test_cases
            (id, project_id, title, description, priority, type, preconditions,
             steps_json, expected_result, tags_json, source, status, version,
             exploration_id, grounding_score, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
            """,
            (
                cid,
                project_id,
                title.strip(),
                description,
                priority if priority in PRIORITIES else "P1",
                case_type if case_type in CASE_TYPES else "hybrid",
                preconditions,
                _json_dump(steps),
                expected_result,
                _json_dump(tags or []),
                source if source in CASE_SOURCES else "manual",
                status if status in CASE_STATUSES else "draft",
                exploration_id,
                grounding,
                ts,
                ts,
            ),
        )
    return get_case(cid)  # type: ignore[return-value]


def update_case(case_id: str, **fields: Any) -> dict[str, Any] | None:
    init_db()
    case = get_case(case_id)
    if not case:
        return None
    sets: list[str] = []
    vals: list[Any] = []
    simple = {
        "title": "title",
        "description": "description",
        "priority": "priority",
        "preconditions": "preconditions",
        "expected_result": "expected_result",
        "status": "status",
        "script_path": "script_path",
    }
    for key, col in simple.items():
        if key in fields and fields[key] is not None:
            sets.append(f"{col} = ?")
            vals.append(fields[key])
    if "type" in fields and fields["type"]:
        sets.append("type = ?")
        vals.append(fields["type"])
    if "steps" in fields and fields["steps"] is not None:
        steps = fields["steps"]
        grounding = _compute_grounding(steps)
        sets.append("steps_json = ?")
        vals.append(_json_dump(steps))
        sets.append("grounding_score = ?")
        vals.append(grounding)
        sets.append("version = version + 1")
    if "tags" in fields and fields["tags"] is not None:
        sets.append("tags_json = ?")
        vals.append(_json_dump(fields["tags"]))
    if not sets:
        return case
    sets.append("updated_at = ?")
    vals.append(_now())
    vals.append(case_id)
    with _conn() as con:
        con.execute(f"UPDATE qa_test_cases SET {', '.join(sets)} WHERE id = ?", vals)
    return get_case(case_id)


def delete_case(case_id: str) -> bool:
    init_db()
    with _conn() as con:
        con.execute("DELETE FROM qa_suite_items WHERE case_id = ?", (case_id,))
        cur = con.execute("DELETE FROM qa_test_cases WHERE id = ?", (case_id,))
    return cur.rowcount > 0


# --- Suites ---


def list_suites(project_id: str | None = None) -> list[dict[str, Any]]:
    init_db()
    sql = "SELECT * FROM qa_suites"
    params: list[Any] = []
    if project_id:
        sql += " WHERE project_id = ?"
        params.append(project_id)
    sql += " ORDER BY name"
    with _conn() as con:
        rows = con.execute(sql, params).fetchall()
    out = []
    for r in rows:
        suite = {
            "id": r["id"],
            "project_id": r["project_id"],
            "name": r["name"],
            "description": r["description"],
            "strategy": r["strategy"],
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
            "items": get_suite_items(r["id"]),
        }
        out.append(suite)
    return out


def get_suite(suite_id: str) -> dict[str, Any] | None:
    init_db()
    with _conn() as con:
        row = con.execute("SELECT * FROM qa_suites WHERE id = ?", (suite_id,)).fetchone()
    if not row:
        return None
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "name": row["name"],
        "description": row["description"],
        "strategy": row["strategy"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "items": get_suite_items(suite_id),
    }


def get_suite_items(suite_id: str) -> list[dict[str, Any]]:
    init_db()
    with _conn() as con:
        rows = con.execute(
            """
            SELECT si.*, c.title, c.priority
            FROM qa_suite_items si
            JOIN qa_test_cases c ON c.id = si.case_id
            WHERE si.suite_id = ?
            ORDER BY si.order_index
            """,
            (suite_id,),
        ).fetchall()
    return [
        {
            "case_id": r["case_id"],
            "order_index": r["order_index"],
            "stop_on_failure": bool(r["stop_on_failure"]),
            "title": r["title"],
            "priority": r["priority"],
        }
        for r in rows
    ]


def create_suite(
    project_id: str,
    name: str,
    description: str = "",
    strategy: str = "custom",
    items: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    init_db()
    sid = str(uuid.uuid4())
    ts = _now()
    with _conn() as con:
        con.execute(
            """
            INSERT INTO qa_suites (id, project_id, name, description, strategy, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (sid, project_id, name.strip(), description, strategy, ts, ts),
        )
        if items:
            for i, item in enumerate(items):
                con.execute(
                    """
                    INSERT OR REPLACE INTO qa_suite_items (suite_id, case_id, order_index, stop_on_failure)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        sid,
                        item["case_id"],
                        item.get("order_index", i),
                        1 if item.get("stop_on_failure") else 0,
                    ),
                )
    return get_suite(sid)  # type: ignore[return-value]


def update_suite(suite_id: str, **fields: Any) -> dict[str, Any] | None:
    init_db()
    suite = get_suite(suite_id)
    if not suite:
        return None
    mapping = {"name": "name", "description": "description", "strategy": "strategy"}
    sets: list[str] = []
    vals: list[Any] = []
    for key, col in mapping.items():
        if key in fields and fields[key] is not None:
            sets.append(f"{col} = ?")
            vals.append(fields[key].strip() if key == "name" else fields[key])
    if not sets:
        return suite
    sets.append("updated_at = ?")
    vals.append(_now())
    vals.append(suite_id)
    with _conn() as con:
        con.execute(f"UPDATE qa_suites SET {', '.join(sets)} WHERE id = ?", vals)
    return get_suite(suite_id)


def update_suite_items(suite_id: str, items: list[dict[str, Any]]) -> dict[str, Any] | None:
    init_db()
    with _conn() as con:
        con.execute("DELETE FROM qa_suite_items WHERE suite_id = ?", (suite_id,))
        for i, item in enumerate(items):
            con.execute(
                """
                INSERT INTO qa_suite_items (suite_id, case_id, order_index, stop_on_failure)
                VALUES (?, ?, ?, ?)
                """,
                (
                    suite_id,
                    item["case_id"],
                    item.get("order_index", i),
                    1 if item.get("stop_on_failure") else 0,
                ),
            )
        con.execute("UPDATE qa_suites SET updated_at = ? WHERE id = ?", (_now(), suite_id))
    return get_suite(suite_id)


def delete_suite(suite_id: str) -> bool:
    init_db()
    with _conn() as con:
        con.execute("DELETE FROM qa_suite_items WHERE suite_id = ?", (suite_id,))
        cur = con.execute("DELETE FROM qa_suites WHERE id = ?", (suite_id,))
    return cur.rowcount > 0


# --- Explorations ---


def create_exploration(
    project_id: str,
    base_url: str,
    intent: str,
    environment: str = "test",
    job_id: str | None = None,
) -> dict[str, Any]:
    init_db()
    proj = get_project(project_id)
    if not proj:
        raise ValueError("project not found")
    url = validate_qa_url(base_url, proj.get("allowed_hosts"))
    eid = str(uuid.uuid4())
    ts = _now()
    with _conn() as con:
        con.execute(
            """
            INSERT INTO qa_explorations
            (id, project_id, job_id, base_url, environment, intent, state, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)
            """,
            (eid, project_id, job_id, url, environment, intent, ts, ts),
        )
    return get_exploration(eid)  # type: ignore[return-value]


def get_exploration(exploration_id: str) -> dict[str, Any] | None:
    init_db()
    with _conn() as con:
        row = con.execute("SELECT * FROM qa_explorations WHERE id = ?", (exploration_id,)).fetchone()
    return _row_exploration(row) if row else None


def list_explorations(
    project_id: str | None = None,
    *,
    limit: int = 10,
    active_only: bool = False,
) -> list[dict[str, Any]]:
    """Recent explorations, newest first."""
    init_db()
    limit = max(1, min(limit, 50))
    clauses = ["1=1"]
    params: list[Any] = []
    if project_id:
        clauses.append("project_id = ?")
        params.append(project_id)
    if active_only:
        clauses.append("state IN ('pending', 'exploring')")
    where = " AND ".join(clauses)
    params.append(limit)
    with _conn() as con:
        rows = con.execute(
            f"SELECT * FROM qa_explorations WHERE {where} ORDER BY updated_at DESC LIMIT ?",
            params,
        ).fetchall()
    return [_row_exploration(r) for r in rows]


def update_exploration(exploration_id: str, **fields: Any) -> dict[str, Any] | None:
    init_db()
    mapping = {
        "state": "state",
        "auth_state": "auth_state",
        "error_message": "error_message",
        "job_id": "job_id",
    }
    sets: list[str] = []
    vals: list[Any] = []
    for key, col in mapping.items():
        if key in fields and fields[key] is not None:
            sets.append(f"{col} = ?")
            vals.append(fields[key])
    for key, col in [
        ("pages_visited", "pages_visited_json"),
        ("elements", "elements_json"),
        ("screenshots", "screenshots_json"),
        ("exploration_log", "exploration_log_json"),
    ]:
        if key in fields and fields[key] is not None:
            sets.append(f"{col} = ?")
            vals.append(_json_dump(fields[key]))
    if not sets:
        return get_exploration(exploration_id)
    sets.append("updated_at = ?")
    vals.append(_now())
    vals.append(exploration_id)
    with _conn() as con:
        con.execute(f"UPDATE qa_explorations SET {', '.join(sets)} WHERE id = ?", vals)
    return get_exploration(exploration_id)


def append_exploration_log(exploration_id: str, entry: dict[str, Any]) -> dict[str, Any] | None:
    """Append one log row and bump updated_at (for live progress in UI polling)."""
    exp = get_exploration(exploration_id)
    if not exp:
        return None
    log_entries = list(exp.get("exploration_log") or [])
    log_entries.append(entry)
    return update_exploration(exploration_id, exploration_log=log_entries)


def cancel_active_explorations(
    project_id: str,
    *,
    except_id: str | None = None,
    reason: str = "Cancelled: new exploration started",
) -> int:
    """Mark pending/exploring runs as failed so workers do not pile up."""
    init_db()
    cancelled = 0
    for row in list_explorations(project_id, limit=20, active_only=True):
        eid = row["id"]
        if except_id and eid == except_id:
            continue
        update_exploration(eid, state="failed", error_message=reason)
        cancelled += 1
    return cancelled


# --- Runs ---


def create_run(
    project_id: str,
    base_url: str,
    environment: str = "test",
    suite_id: str | None = None,
    case_id: str | None = None,
    triggered_by: str = "ui",
) -> dict[str, Any]:
    init_db()
    rid = str(uuid.uuid4())
    ts = _now()
    with _conn() as con:
        con.execute(
            """
            INSERT INTO qa_runs
            (id, project_id, suite_id, case_id, environment, base_url, state, triggered_by, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)
            """,
            (rid, project_id, suite_id, case_id, environment, base_url, triggered_by, ts, ts),
        )
    return get_run(rid)  # type: ignore[return-value]


def get_run(run_id: str) -> dict[str, Any] | None:
    init_db()
    with _conn() as con:
        row = con.execute("SELECT * FROM qa_runs WHERE id = ?", (run_id,)).fetchone()
    if not row:
        return None
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "suite_id": row["suite_id"],
        "case_id": row["case_id"],
        "environment": row["environment"],
        "base_url": row["base_url"],
        "state": row["state"],
        "triggered_by": row["triggered_by"],
        "summary": _json_load(row["summary_json"], {}),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "finished_at": row["finished_at"],
        "items": list_run_items(run_id),
    }


def update_run(run_id: str, **fields: Any) -> dict[str, Any] | None:
    init_db()
    sets: list[str] = []
    vals: list[Any] = []
    if "state" in fields:
        sets.append("state = ?")
        vals.append(fields["state"])
    if "summary" in fields:
        sets.append("summary_json = ?")
        vals.append(_json_dump(fields["summary"]))
    if fields.get("finished"):
        sets.append("finished_at = ?")
        vals.append(_now())
    if not sets:
        return get_run(run_id)
    sets.append("updated_at = ?")
    vals.append(_now())
    vals.append(run_id)
    with _conn() as con:
        con.execute(f"UPDATE qa_runs SET {', '.join(sets)} WHERE id = ?", vals)
    return get_run(run_id)


def create_run_item(run_id: str, case_id: str, order_index: int = 0) -> dict[str, Any]:
    init_db()
    iid = str(uuid.uuid4())
    ts = _now()
    with _conn() as con:
        con.execute(
            """
            INSERT INTO qa_run_items
            (id, run_id, case_id, order_index, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'pending', ?, ?)
            """,
            (iid, run_id, case_id, order_index, ts, ts),
        )
    return get_run_item(iid)  # type: ignore[return-value]


def get_run_item(item_id: str) -> dict[str, Any] | None:
    init_db()
    with _conn() as con:
        row = con.execute("SELECT * FROM qa_run_items WHERE id = ?", (item_id,)).fetchone()
    if not row:
        return None
    return _row_run_item(row)


def _row_run_item(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "run_id": row["run_id"],
        "case_id": row["case_id"],
        "order_index": row["order_index"],
        "status": row["status"],
        "mechanical_verdict": row["mechanical_verdict"],
        "llm_verdict": row["llm_verdict"],
        "llm_confidence": row["llm_confidence"],
        "duration_ms": row["duration_ms"],
        "error_message": row["error_message"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "finished_at": row["finished_at"],
    }


def list_run_items(run_id: str) -> list[dict[str, Any]]:
    init_db()
    with _conn() as con:
        rows = con.execute(
            "SELECT * FROM qa_run_items WHERE run_id = ? ORDER BY order_index",
            (run_id,),
        ).fetchall()
    return [_row_run_item(r) for r in rows]


def update_run_item(item_id: str, **fields: Any) -> dict[str, Any] | None:
    init_db()
    mapping = {
        "status": "status",
        "mechanical_verdict": "mechanical_verdict",
        "llm_verdict": "llm_verdict",
        "llm_confidence": "llm_confidence",
        "duration_ms": "duration_ms",
        "error_message": "error_message",
    }
    sets: list[str] = []
    vals: list[Any] = []
    for key, col in mapping.items():
        if key in fields and fields[key] is not None:
            sets.append(f"{col} = ?")
            vals.append(fields[key])
    if fields.get("finished"):
        sets.append("finished_at = ?")
        vals.append(_now())
    if not sets:
        return get_run_item(item_id)
    sets.append("updated_at = ?")
    vals.append(_now())
    vals.append(item_id)
    with _conn() as con:
        con.execute(f"UPDATE qa_run_items SET {', '.join(sets)} WHERE id = ?", vals)
    return get_run_item(item_id)


def create_step_result(
    run_item_id: str,
    step_index: int,
    action: str,
    expected: str,
    actual: str,
    status: str,
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    init_db()
    sid = str(uuid.uuid4())
    with _conn() as con:
        con.execute(
            """
            INSERT INTO qa_step_results
            (id, run_item_id, step_index, action, expected, actual, status, evidence_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sid,
                run_item_id,
                step_index,
                action,
                expected,
                actual,
                status,
                _json_dump(evidence or {}),
            ),
        )
    return {"id": sid, "run_item_id": run_item_id, "step_index": step_index, "status": status}


def list_step_results(run_item_id: str) -> list[dict[str, Any]]:
    init_db()
    with _conn() as con:
        rows = con.execute(
            "SELECT * FROM qa_step_results WHERE run_item_id = ? ORDER BY step_index",
            (run_item_id,),
        ).fetchall()
    return [
        {
            "id": r["id"],
            "step_index": r["step_index"],
            "action": r["action"],
            "expected": r["expected"],
            "actual": r["actual"],
            "status": r["status"],
            "evidence": _json_load(r["evidence_json"], {}),
        }
        for r in rows
    ]


def get_run_history(
    limit: int = 50,
    project_id: str | None = None,
    status: str | None = None,
    environment: str | None = None,
) -> list[dict[str, Any]]:
    init_db()
    sql = """
        SELECT ri.*, c.title AS case_title, c.priority, p.name AS project_name,
               r.environment, r.base_url
        FROM qa_run_items ri
        JOIN qa_test_cases c ON c.id = ri.case_id
        JOIN qa_runs r ON r.id = ri.run_id
        JOIN qa_projects p ON p.id = r.project_id
        WHERE ri.status != 'pending'
    """
    params: list[Any] = []
    if project_id:
        sql += " AND r.project_id = ?"
        params.append(project_id)
    if status:
        sql += " AND ri.status = ?"
        params.append(status)
    if environment:
        sql += " AND r.environment = ?"
        params.append(environment)
    sql += " ORDER BY ri.updated_at DESC LIMIT ?"
    params.append(limit)
    with _conn() as con:
        rows = con.execute(sql, params).fetchall()
    return [
        {
            "run_item_id": r["id"],
            "run_id": r["run_id"],
            "case_id": r["case_id"],
            "case_title": r["case_title"],
            "priority": r["priority"],
            "project_name": r["project_name"],
            "environment": r["environment"],
            "status": r["status"],
            "duration_ms": r["duration_ms"],
            "llm_verdict": r["llm_verdict"],
            "llm_confidence": r["llm_confidence"],
            "finished_at": r["finished_at"] or r["updated_at"],
            "error_message": r["error_message"],
        }
        for r in rows
    ]


def get_activity_feed(limit: int = 20, project_id: str | None = None) -> list[dict[str, Any]]:
    """Unified activity feed from runs, explorations, cases."""
    init_db()
    events: list[dict[str, Any]] = []
    pid_filter = " AND project_id = ?" if project_id else ""
    params: list[Any] = [project_id] if project_id else []

    with _conn() as con:
        for row in con.execute(
            f"SELECT id, project_id, state, environment, created_at, updated_at FROM qa_runs WHERE 1=1{pid_filter} ORDER BY updated_at DESC LIMIT ?",
            (*params, limit),
        ):
            events.append(
                {
                    "type": "run_finished" if row["state"] in ("passed", "failed") else "run_started",
                    "timestamp": row["updated_at"],
                    "summary": f"Run {row['state']} ({row['environment']})",
                    "ref_type": "run",
                    "ref_id": row["id"],
                    "project_id": row["project_id"],
                }
            )
        for row in con.execute(
            f"SELECT id, project_id, state, intent, updated_at FROM qa_explorations WHERE 1=1{pid_filter} ORDER BY updated_at DESC LIMIT ?",
            (*params, limit),
        ):
            if row["state"] in ("exploring", "pending"):
                etype = "exploration_running"
            elif row["state"] == "failed":
                etype = "exploration_failed"
            elif row["state"] == "needs_credentials":
                etype = "needs_credentials"
            elif row["state"] == "completed":
                etype = "exploration_done"
            else:
                etype = "exploration_started"
            events.append(
                {
                    "type": etype,
                    "timestamp": row["updated_at"],
                    "summary": row["intent"] or f"Explore {row['state']}",
                    "ref_type": "exploration",
                    "ref_id": row["id"],
                    "project_id": row["project_id"],
                }
            )
        for row in con.execute(
            f"SELECT id, project_id, title, source, updated_at FROM qa_test_cases WHERE 1=1{pid_filter} ORDER BY updated_at DESC LIMIT ?",
            (*params, limit),
        ):
            events.append(
                {
                    "type": "case_generated" if row["source"] == "ai" else "case_edited",
                    "timestamp": row["updated_at"],
                    "summary": row["title"],
                    "ref_type": "case",
                    "ref_id": row["id"],
                    "project_id": row["project_id"],
                }
            )
    events.sort(key=lambda e: e["timestamp"], reverse=True)
    return events[:limit]


def create_generation_job(
    project_id: str,
    prompt: str,
    exploration_id: str | None = None,
) -> dict[str, Any]:
    init_db()
    jid = str(uuid.uuid4())
    ts = _now()
    with _conn() as con:
        con.execute(
            """
            INSERT INTO qa_generation_jobs
            (job_id, project_id, exploration_id, prompt, state, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'pending', ?, ?)
            """,
            (jid, project_id, exploration_id, prompt, ts, ts),
        )
    return get_generation_job(jid)  # type: ignore[return-value]


def get_generation_job(job_id: str) -> dict[str, Any] | None:
    init_db()
    with _conn() as con:
        row = con.execute("SELECT * FROM qa_generation_jobs WHERE job_id = ?", (job_id,)).fetchone()
    if not row:
        return None
    return {
        "job_id": row["job_id"],
        "project_id": row["project_id"],
        "exploration_id": row["exploration_id"],
        "prompt": row["prompt"],
        "state": row["state"],
        "result_case_ids": _json_load(row["result_case_ids_json"], []),
        "error_message": row["error_message"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def update_generation_job(job_id: str, **fields: Any) -> dict[str, Any] | None:
    init_db()
    sets: list[str] = []
    vals: list[Any] = []
    if "state" in fields:
        sets.append("state = ?")
        vals.append(fields["state"])
    if "exploration_id" in fields:
        sets.append("exploration_id = ?")
        vals.append(fields["exploration_id"])
    if "result_case_ids" in fields:
        sets.append("result_case_ids_json = ?")
        vals.append(_json_dump(fields["result_case_ids"]))
    if "error_message" in fields:
        sets.append("error_message = ?")
        vals.append(fields["error_message"])
    if not sets:
        return get_generation_job(job_id)
    sets.append("updated_at = ?")
    vals.append(_now())
    vals.append(job_id)
    with _conn() as con:
        con.execute(f"UPDATE qa_generation_jobs SET {', '.join(sets)} WHERE job_id = ?", vals)
    return get_generation_job(job_id)
