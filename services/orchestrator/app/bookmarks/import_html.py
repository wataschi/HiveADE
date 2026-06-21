"""Parse Netscape Bookmark Format HTML (Chrome/Firefox/Edge export)."""
from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Any

_A_RE = re.compile(
    r'<A\s+[^>]*HREF\s*=\s*["\']?([^"\'>\s]+)["\']?[^>]*>(.*?)</A>',
    re.IGNORECASE | re.DOTALL,
)
_H3_RE = re.compile(r"<H3[^>]*>(.*?)</H3>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")


def _strip_tags(text: str) -> str:
    return _TAG_RE.sub("", text or "").strip()


def _attr_value(tag: str, name: str) -> str | None:
    m = re.search(rf'{name}\s*=\s*["\']?([^"\'>\s]+)', tag, re.IGNORECASE)
    return m.group(1) if m else None


class _BookmarkHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.category_stack: list[str] = []
        self.items: list[dict[str, str]] = []
        self._in_h3 = False
        self._h3_parts: list[str] = []
        self._in_a = False
        self._a_href = ""
        self._a_attrs: dict[str, str] = {}
        self._a_parts: list[str] = []

    @property
    def current_category(self) -> str:
        return " / ".join(self.category_stack) if self.category_stack else "Uncategorized"

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if t == "h3":
            self._in_h3 = True
            self._h3_parts = []
        elif t == "a" and "href" in attr_map:
            self._in_a = True
            self._a_href = attr_map["href"]
            self._a_attrs = attr_map
            self._a_parts = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "h3" and self._in_h3:
            title = "".join(self._h3_parts).strip()
            if title:
                self.category_stack.append(title)
            self._in_h3 = False
            self._h3_parts = []
        elif t == "a" and self._in_a:
            title = "".join(self._a_parts).strip() or self._a_href
            item: dict[str, str] = {
                "url": self._a_href,
                "title": title,
                "category": self.current_category,
            }
            desc = self._a_attrs.get("description") or self._a_attrs.get("tags")
            if desc:
                item["description"] = desc
            self.items.append(item)
            self._in_a = False
            self._a_href = ""
            self._a_attrs = {}
            self._a_parts = []
        elif t == "dl":
            if self.category_stack:
                self.category_stack.pop()

    def handle_data(self, data: str) -> None:
        if self._in_h3:
            self._h3_parts.append(data)
        elif self._in_a:
            self._a_parts.append(data)


def parse_bookmarks_html(html: str) -> list[dict[str, str]]:
    """Return list of {url, title, category, description?} from browser export HTML."""
    if not html or not html.strip():
        return []

    parser = _BookmarkHTMLParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception:
        # Fallback: regex extraction for malformed exports
        return _parse_regex_fallback(html)

    if parser.items:
        return parser.items
    return _parse_regex_fallback(html)


def _parse_regex_fallback(html: str) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    category = "Uncategorized"
    pos = 0
    while pos < len(html):
        h3 = _H3_RE.search(html, pos)
        a = _A_RE.search(html, pos)
        if h3 and (not a or h3.start() < a.start()):
            category = _strip_tags(h3.group(1)) or "Uncategorized"
            pos = h3.end()
            continue
        if not a:
            break
        href = a.group(1).strip()
        title = _strip_tags(a.group(2)) or href
        item: dict[str, str] = {"url": href, "title": title, "category": category}
        tag_open = html.rfind("<A", 0, a.start())
        if tag_open >= 0:
            tag = html[tag_open : a.start()]
            desc = _attr_value(tag, "DESCRIPTION") or _attr_value(tag, "description")
            if desc:
                item["description"] = desc
        items.append(item)
        pos = a.end()
    return items


def import_summary(items: list[dict[str, str]]) -> dict[str, Any]:
    return {"total_parsed": len(items), "categories": len({i.get("category") for i in items})}
