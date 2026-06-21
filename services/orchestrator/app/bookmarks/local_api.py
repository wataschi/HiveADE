"""Local bookmark tools for agents (fallback when MCP bridge unavailable)."""
from __future__ import annotations

import json
from typing import Any

from app.bookmarks import store
from app.bookmarks.url_guard import UrlValidationError

BOOKMARK_TOOL_NAMES = frozenset(
    {
        "list_bookmarks",
        "search_bookmarks",
        "get_bookmark",
        "create_bookmark",
        "update_bookmark",
        "delete_bookmark",
        "list_bookmark_categories",
        "list_bookmark_tags",
        "record_bookmark_open",
    }
)


def call_tool(tool_name: str, arguments: dict) -> str:
    args = arguments or {}
    try:
        if tool_name == "list_bookmarks":
            items = store.list_bookmarks(
                category=str(args.get("category") or "").strip() or None,
                tag=str(args.get("tag") or "").strip() or None,
                limit=int(args.get("limit") or 50),
            )
            return store.format_bookmark_list(items)

        if tool_name == "search_bookmarks":
            q = str(args.get("query") or "").strip()
            if not q:
                return "ERROR: query required"
            items = store.search_bookmarks(q, limit=int(args.get("limit") or 50))
            return store.format_bookmark_list(items)

        if tool_name == "get_bookmark":
            bid = args.get("id")
            url = str(args.get("url") or "").strip() or None
            if bid is not None:
                b = store.get_bookmark(bookmark_id=int(bid))
            elif url:
                b = store.get_bookmark(url=url)
            else:
                return "ERROR: provide id or url"
            if not b:
                return "ERROR: bookmark not found"
            return json.dumps(b, ensure_ascii=False, indent=2)

        if tool_name == "create_bookmark":
            url = str(args.get("url") or "").strip()
            if not url:
                return "ERROR: url required"
            tags = args.get("tags")
            if isinstance(tags, str):
                tags = [t.strip() for t in tags.split(",") if t.strip()]
            b = store.create_bookmark(
                url,
                title=str(args.get("title") or ""),
                description=str(args.get("description") or ""),
                category=str(args.get("category") or store.DEFAULT_CATEGORY),
                tags=tags if isinstance(tags, list) else None,
                source="agent",
                pin_position=args.get("pin_position"),
            )
            return store.format_bookmark_summary(b)

        if tool_name == "update_bookmark":
            bid = args.get("id")
            if bid is None:
                return "ERROR: id required"
            tags = args.get("tags")
            if isinstance(tags, str):
                tags = [t.strip() for t in tags.split(",") if t.strip()]
            kwargs: dict[str, Any] = {
                "url": str(args["url"]).strip() if args.get("url") else None,
                "title": str(args["title"]) if args.get("title") is not None else None,
                "description": str(args["description"]) if args.get("description") is not None else None,
                "category": str(args["category"]) if args.get("category") is not None else None,
                "tags": tags if tags is not None else (args.get("tags") if "tags" in args else None),
            }
            if "pin_position" in args:
                raw_pin = args.get("pin_position")
                kwargs["pin_position"] = None if raw_pin in (None, "", 0) else int(raw_pin)
                kwargs["pin_position_set"] = True
            b = store.update_bookmark(int(bid), **kwargs)
            return store.format_bookmark_summary(b)

        if tool_name == "delete_bookmark":
            bid = args.get("id")
            if bid is None:
                return "ERROR: id required"
            if store.delete_bookmark(int(bid)):
                return f"deleted bookmark #{bid}"
            return f"ERROR: bookmark #{bid} not found"

        if tool_name == "list_bookmark_categories":
            cats = store.list_categories()
            if not cats:
                return "(empty)"
            return "\n".join(f"{c['category']} ({c['count']})" for c in cats)

        if tool_name == "list_bookmark_tags":
            tags = store.list_tags()
            if not tags:
                return "(empty)"
            return "\n".join(f"{t['tag']} ({t['count']})" for t in tags)

        if tool_name == "record_bookmark_open":
            bid = args.get("id")
            if bid is None:
                return "ERROR: id required"
            b = store.record_open(int(bid))
            if not b:
                return f"ERROR: bookmark #{bid} not found"
            return f"opened #{b['id']} visits={b['visit_count']}"

        return f"ERROR: unknown bookmark tool: {tool_name}"
    except UrlValidationError as exc:
        return f"ERROR: {exc}"
    except ValueError as exc:
        return f"ERROR: {exc}"
    except Exception as exc:
        return f"ERROR: {exc}"


LOCAL_TOOL_SPECS: dict[str, dict[str, Any]] = {
    "list_bookmarks": {
        "description": "List bookmarks, optionally filtered by category or tag.",
        "input_schema": {
            "type": "object",
            "properties": {
                "category": {"type": "string"},
                "tag": {"type": "string"},
                "limit": {"type": "integer"},
            },
        },
    },
    "search_bookmarks": {
        "description": "Full-text search bookmarks by title, URL, description, or tags.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer"},
            },
            "required": ["query"],
        },
    },
    "get_bookmark": {
        "description": "Get one bookmark by id or url.",
        "input_schema": {
            "type": "object",
            "properties": {
                "id": {"type": "integer"},
                "url": {"type": "string"},
            },
        },
    },
    "create_bookmark": {
        "description": "Create a bookmark (http/https only). Returns id, title, url.",
        "input_schema": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "title": {"type": "string"},
                "description": {"type": "string"},
                "category": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "pin_position": {
                    "type": "integer",
                    "description": "Tile slot 1-99; omit if not pinned",
                },
            },
            "required": ["url"],
        },
    },
    "update_bookmark": {
        "description": "Update bookmark fields by id. Returns id, title, url.",
        "input_schema": {
            "type": "object",
            "properties": {
                "id": {"type": "integer"},
                "url": {"type": "string"},
                "title": {"type": "string"},
                "description": {"type": "string"},
                "category": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "pin_position": {
                    "type": "integer",
                    "description": "Tile slot 1-99; 0 or null to unpin",
                },
            },
            "required": ["id"],
        },
    },
    "delete_bookmark": {
        "description": "Delete a bookmark by id.",
        "input_schema": {
            "type": "object",
            "properties": {"id": {"type": "integer"}},
            "required": ["id"],
        },
    },
    "list_bookmark_categories": {
        "description": "List bookmark categories with counts.",
        "input_schema": {"type": "object", "properties": {}},
    },
    "list_bookmark_tags": {
        "description": "List bookmark tags with counts.",
        "input_schema": {"type": "object", "properties": {}},
    },
    "record_bookmark_open": {
        "description": "Increment visit count when user opens a bookmark.",
        "input_schema": {
            "type": "object",
            "properties": {"id": {"type": "integer"}},
            "required": ["id"],
        },
    },
}
