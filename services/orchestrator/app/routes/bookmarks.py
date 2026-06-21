"""Bookmarks REST API — catalog with search, categories, tags, import."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app.bookmarks import store
from app.bookmarks.url_guard import UrlValidationError

router = APIRouter()

MAX_IMPORT_BYTES = 5 * 1024 * 1024


class BookmarkCreate(BaseModel):
    url: str
    title: str = ""
    description: str = ""
    category: str = store.DEFAULT_CATEGORY
    tags: list[str] = Field(default_factory=list)
    pin_position: int | None = None


class BookmarkUpdate(BaseModel):
    url: str | None = None
    title: str | None = None
    description: str | None = None
    category: str | None = None
    tags: list[str] | None = None
    pin_position: int | None = None


@router.get("")
async def list_bookmarks(
    q: str | None = None,
    category: str | None = None,
    tag: str | None = None,
    limit: int = 500,
    offset: int = 0,
):
    return {
        "bookmarks": store.list_bookmarks(
            q=q, category=category, tag=tag, limit=limit, offset=offset
        )
    }


@router.get("/popular")
async def popular_bookmarks(limit: int = 12):
    return {"bookmarks": store.get_popular(limit=limit)}


@router.get("/categories")
async def bookmark_categories():
    return {"categories": store.list_categories()}


@router.get("/tags")
async def bookmark_tags():
    return {"tags": store.list_tags()}


@router.post("/import")
async def import_bookmarks(file: UploadFile = File(...)):
    raw = await file.read()
    if len(raw) > MAX_IMPORT_BYTES:
        raise HTTPException(413, f"file exceeds {MAX_IMPORT_BYTES // (1024 * 1024)} MB limit")
    try:
        html = raw.decode("utf-8")
    except UnicodeDecodeError:
        html = raw.decode("latin-1", errors="replace")
    result: dict[str, Any] = store.import_html_content(html)
    return result


@router.get("/{bookmark_id}")
async def get_bookmark(bookmark_id: int):
    b = store.get_bookmark(bookmark_id=bookmark_id)
    if not b:
        raise HTTPException(404, f"bookmark #{bookmark_id} not found")
    return b


@router.post("")
async def create_bookmark(body: BookmarkCreate):
    try:
        b = store.create_bookmark(
            body.url,
            title=body.title,
            description=body.description,
            category=body.category,
            tags=body.tags,
            source="manual",
            pin_position=body.pin_position,
        )
    except UrlValidationError as exc:
        raise HTTPException(400, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return b


@router.put("/{bookmark_id}")
async def update_bookmark(bookmark_id: int, body: BookmarkUpdate):
    try:
        kwargs: dict[str, Any] = {
            "url": body.url,
            "title": body.title,
            "description": body.description,
            "category": body.category,
            "tags": body.tags,
        }
        if "pin_position" in body.model_fields_set:
            kwargs["pin_position"] = body.pin_position
            kwargs["pin_position_set"] = True
        return store.update_bookmark(bookmark_id, **kwargs)
    except UrlValidationError as exc:
        raise HTTPException(400, str(exc)) from exc
    except ValueError as exc:
        msg = str(exc)
        code = 404 if "not found" in msg else 409
        raise HTTPException(code, msg) from exc


@router.delete("/{bookmark_id}")
async def delete_bookmark(bookmark_id: int):
    if not store.delete_bookmark(bookmark_id):
        raise HTTPException(404, f"bookmark #{bookmark_id} not found")
    return {"result": f"deleted bookmark #{bookmark_id}"}


@router.post("/{bookmark_id}/open")
async def open_bookmark(bookmark_id: int):
    b = store.record_open(bookmark_id)
    if not b:
        raise HTTPException(404, f"bookmark #{bookmark_id} not found")
    return b
