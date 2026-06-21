"""Мінімальна admin-авторизація: один пароль, без логіна."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from typing import TYPE_CHECKING

from starlette.responses import Response

from app.config import settings

if TYPE_CHECKING:
    from fastapi import Request, WebSocket

COOKIE_NAME = "hiveade_auth"
SESSION_SALT = b"hiveade-session-v1"


def auth_enabled() -> bool:
    return bool(settings.admin_password)


def session_token() -> str:
    password = settings.admin_password or ""
    return hmac.new(password.encode("utf-8"), SESSION_SALT, hashlib.sha256).hexdigest()


def verify_token(token: str | None) -> bool:
    if not auth_enabled():
        return True
    if not token:
        return False
    expected = session_token()
    if len(token) != len(expected):
        return False
    return secrets.compare_digest(token, expected)


def verify_request(request: Request) -> bool:
    return verify_token(request.cookies.get(COOKIE_NAME))


def verify_websocket(ws: WebSocket) -> bool:
    return verify_token(ws.cookies.get(COOKIE_NAME))


def cookie_secure() -> bool:
    if os.getenv("ADMIN_COOKIE_SECURE", "").lower() in {"1", "true", "yes"}:
        return True
    return os.getenv("RAILWAY_ENVIRONMENT") is not None


def set_auth_cookie(response: Response) -> None:
    response.set_cookie(
        key=COOKIE_NAME,
        value=session_token(),
        httponly=True,
        secure=cookie_secure(),
        samesite="lax",
        max_age=60 * 60 * 24 * 30,
        path="/",
    )


def clear_auth_cookie(response: Response) -> None:
    response.delete_cookie(key=COOKIE_NAME, path="/")


def is_public_path(path: str) -> bool:
    if path in ("/health", "/api/ping"):
        return True
    if path.startswith("/api/auth/"):
        return True
    # HTML artifact iframe — без cookies (sandbox), має віддавати HTML напряму
    if path.startswith("/api/sandbox/artifact/"):
        return True
    return False
