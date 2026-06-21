from __future__ import annotations

import secrets

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.responses import JSONResponse

from app.config import settings
from app.security.admin_auth import (
    auth_enabled,
    clear_auth_cookie,
    set_auth_cookie,
    verify_request,
)

router = APIRouter()


class LoginBody(BaseModel):
    password: str = Field(min_length=1, max_length=256)


@router.get("/status")
async def auth_status(request: Request):
    if not auth_enabled():
        return {"required": False, "authenticated": True}
    return {
        "required": True,
        "authenticated": verify_request(request),
    }


@router.post("/login")
async def login(body: LoginBody):
    if not auth_enabled():
        return {"ok": True}

    if not secrets.compare_digest(body.password, settings.admin_password or ""):
        raise HTTPException(status_code=401, detail="Невірний пароль")

    response = JSONResponse({"ok": True})
    set_auth_cookie(response)
    return response


@router.post("/logout")
async def logout():
    response = JSONResponse({"ok": True})
    clear_auth_cookie(response)
    return response
