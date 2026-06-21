"""Serve built Svelte UI from FastAPI (Railway all-in-one, без окремого nginx)."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException


class SpaStaticFiles(StaticFiles):
    """Static files with SPA fallback to index.html."""

    async def get_response(self, path: str, scope):
        try:
            return await super().get_response(path, scope)
        except HTTPException as exc:
            if exc.status_code == 404:
                return await super().get_response("index.html", scope)
            raise


def mount_ui(app: FastAPI, dist_dir: str | None) -> None:
    dist = Path(dist_dir or "")
    if not dist.is_dir():
        return
    app.mount(
        "/",
        SpaStaticFiles(directory=str(dist), html=True),
        name="ui",
    )
