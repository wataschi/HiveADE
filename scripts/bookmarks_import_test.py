#!/usr/bin/env python3
"""Smoke test for bookmarks HTML import and store."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "orchestrator"))

os.environ.setdefault("BOOKMARKS_DB", str(Path(tempfile.gettempdir()) / "hiveade-bookmarks-test.db"))

from app.bookmarks.import_html import parse_bookmarks_html
from app.bookmarks import store

SAMPLE = """
<!DOCTYPE NETSCAPE-Bookmark-file-1>
<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">
<TITLE>Bookmarks</TITLE>
<H1>Bookmarks</H1>
<DL><p>
    <DT><H3>Development</H3>
    <DL><p>
        <DT><A HREF="https://github.com/">GitHub</A>
        <DT><A HREF="https://docs.python.org/3/">Python Docs</A>
    </DL><p>
    <DT><H3>AI</H3>
    <DL><p>
        <DT><A HREF="https://huggingface.co/">Hugging Face</A>
    </DL><p>
</DL><p>
"""


def main() -> None:
    items = parse_bookmarks_html(SAMPLE)
    assert len(items) == 3, items
    assert items[0]["category"] == "Development"
    assert items[0]["url"] == "https://github.com/"

    db = Path(os.environ["BOOKMARKS_DB"])
    if db.exists():
        db.unlink()

    result = store.import_html_content(SAMPLE)
    assert result["imported"] == 3, result
    assert result["skipped"] == 0

    dup = store.import_html_content(SAMPLE)
    assert dup["imported"] == 0 and dup["skipped"] == 3

    hits = store.search_bookmarks("python")
    assert len(hits) == 1

    store.record_open(hits[0]["id"])
    popular = store.get_popular(limit=1)
    assert popular[0]["visit_count"] == 1

    print("bookmarks_import_test: OK")


if __name__ == "__main__":
    main()
