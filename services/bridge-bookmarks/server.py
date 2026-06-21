#!/usr/bin/env python3
"""Bridge Bookmarks FastMCP server — agent tools for bookmark catalog."""
from __future__ import annotations

import os
import sys
from pathlib import Path

# Orchestrator app package (Docker: /app)
_APP_ROOT = Path(os.environ.get("HIVEADE_APP_ROOT", "/app"))
if _APP_ROOT.is_dir() and str(_APP_ROOT) not in sys.path:
    sys.path.insert(0, str(_APP_ROOT))

from mcp.server.fastmcp import FastMCP

from app.bookmarks import store

mcp = FastMCP("bridge-bookmarks")

store.init_db()


@mcp.tool()
def list_bookmarks(category: str | None = None, tag: str | None = None, limit: int = 50) -> str:
    """List bookmarks, optionally filtered by category or tag."""
    items = store.list_bookmarks(
        category=category.strip() if category else None,
        tag=tag.strip() if tag else None,
        limit=limit,
    )
    return store.format_bookmark_list(items)


@mcp.tool()
def search_bookmarks(query: str, limit: int = 50) -> str:
    """Full-text search bookmarks by title, URL, description, or tags."""
    if not query.strip():
        return "ERROR: query required"
    items = store.search_bookmarks(query.strip(), limit=limit)
    return store.format_bookmark_list(items)


@mcp.tool()
def get_bookmark(id: int | None = None, url: str | None = None) -> str:
    """Get one bookmark by id or url."""
    import json

    if id is not None:
        b = store.get_bookmark(bookmark_id=id)
    elif url:
        b = store.get_bookmark(url=url.strip())
    else:
        return "ERROR: provide id or url"
    if not b:
        return "ERROR: bookmark not found"
    return json.dumps(b, ensure_ascii=False, indent=2)


@mcp.tool()
def create_bookmark(
    url: str,
    title: str = "",
    description: str = "",
    category: str = store.DEFAULT_CATEGORY,
    tags: str = "",
    pin_position: int | None = None,
) -> str:
    """Create a bookmark (http/https only). tags: comma-separated. pin_position: 1-99 for tile slot, 0 to skip."""
    try:
        tag_list = [t.strip() for t in tags.split(",") if t.strip()] if tags else None
        b = store.create_bookmark(
            url,
            title=title,
            description=description,
            category=category,
            tags=tag_list,
            source="agent",
            pin_position=pin_position,
        )
        return store.format_bookmark_summary(b)
    except Exception as exc:
        return f"ERROR: {exc}"


@mcp.tool()
def update_bookmark(
    id: int,
    url: str | None = None,
    title: str | None = None,
    description: str | None = None,
    category: str | None = None,
    tags: str | None = None,
    pin_position: int | None = None,
) -> str:
    """Update bookmark by id. tags: comma-separated. pin_position: 1-99 to pin on tile, 0 to unpin."""
    try:
        tag_list = None
        if tags is not None:
            tag_list = [t.strip() for t in tags.split(",") if t.strip()]
        kwargs: dict = {
            "url": url,
            "title": title,
            "description": description,
            "category": category,
            "tags": tag_list,
        }
        if pin_position is not None:
            kwargs["pin_position"] = None if pin_position == 0 else pin_position
            kwargs["pin_position_set"] = True
        b = store.update_bookmark(id, **kwargs)
        return store.format_bookmark_summary(b)
    except Exception as exc:
        return f"ERROR: {exc}"


@mcp.tool()
def delete_bookmark(id: int) -> str:
    """Delete a bookmark by id."""
    if store.delete_bookmark(id):
        return f"deleted bookmark #{id}"
    return f"ERROR: bookmark #{id} not found"


@mcp.tool()
def list_bookmark_categories() -> str:
    """List bookmark categories with counts."""
    cats = store.list_categories()
    if not cats:
        return "(empty)"
    return "\n".join(f"{c['category']} ({c['count']})" for c in cats)


@mcp.tool()
def list_bookmark_tags() -> str:
    """List bookmark tags with counts."""
    tags = store.list_tags()
    if not tags:
        return "(empty)"
    return "\n".join(f"{t['tag']} ({t['count']})" for t in tags)


@mcp.tool()
def record_bookmark_open(id: int) -> str:
    """Increment visit count when user opens a bookmark."""
    b = store.record_open(id)
    if not b:
        return f"ERROR: bookmark #{id} not found"
    return f"opened #{b['id']} visits={b['visit_count']}"


if __name__ == "__main__":
    mcp.run()
