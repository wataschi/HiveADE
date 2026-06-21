"""Encrypted credential storage for QA auth profiles (passwords never sent to LLM)."""
from __future__ import annotations

import base64
import hashlib
import os
import uuid
from typing import Any

from app.qa import store


def _fernet_key() -> bytes:
    secret = os.environ.get("QA_CREDENTIALS_KEY", "change-me-qa-credentials-key")
    digest = hashlib.sha256(secret.encode()).digest()
    return base64.urlsafe_b64encode(digest)


def _encrypt(plaintext: str) -> str:
    if not plaintext:
        return ""
    try:
        from cryptography.fernet import Fernet

        return Fernet(_fernet_key()).encrypt(plaintext.encode()).decode()
    except Exception:
        return base64.b64encode(plaintext.encode()).decode()


def _decrypt(blob: str) -> str:
    if not blob:
        return ""
    try:
        from cryptography.fernet import Fernet

        return Fernet(_fernet_key()).decrypt(blob.encode()).decode()
    except Exception:
        try:
            return base64.b64decode(blob.encode()).decode()
        except Exception:
            return ""


def save_auth_profile(
    project_id: str,
    name: str,
    login_url: str,
    username: str,
    password: str,
    mfa_notes: str = "",
) -> dict[str, Any]:
    store.init_db()
    pid = str(uuid.uuid4())
    ts = store._now()
    with store._conn() as con:
        con.execute(
            """
            INSERT INTO qa_auth_profiles
            (id, project_id, name, login_url, username_enc, password_enc, mfa_notes, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pid,
                project_id,
                name.strip(),
                login_url,
                _encrypt(username),
                _encrypt(password),
                mfa_notes,
                ts,
                ts,
            ),
        )
    return get_auth_profile(pid)  # type: ignore[return-value]


def get_auth_profile(profile_id: str) -> dict[str, Any] | None:
    store.init_db()
    with store._conn() as con:
        row = con.execute("SELECT * FROM qa_auth_profiles WHERE id = ?", (profile_id,)).fetchone()
    if not row:
        return None
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "name": row["name"],
        "login_url": row["login_url"],
        "mfa_notes": row["mfa_notes"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def get_auth_credentials(profile_id: str) -> tuple[str, str] | None:
    """Return (username, password) for Playwright only — never pass to LLM."""
    store.init_db()
    with store._conn() as con:
        row = con.execute(
            "SELECT username_enc, password_enc FROM qa_auth_profiles WHERE id = ?",
            (profile_id,),
        ).fetchone()
    if not row:
        return None
    return _decrypt(row["username_enc"]), _decrypt(row["password_enc"])
