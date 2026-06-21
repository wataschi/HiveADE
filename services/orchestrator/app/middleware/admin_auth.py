from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.security.admin_auth import auth_enabled, is_public_path, verify_request


class AdminAuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if not auth_enabled():
            return await call_next(request)

        path = request.url.path
        if is_public_path(path):
            return await call_next(request)

        if path.startswith("/api/") and not verify_request(request):
            return JSONResponse({"detail": "Unauthorized"}, status_code=401)

        return await call_next(request)
