"""Smoke test for bridge-search crawler (httpx fallback path)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "bridge-search"))

from common import validate_public_url  # noqa: E402
from crawler import fetch_url_js_sync  # noqa: E402

PASSED = 0
FAILED = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"  OK  {name}")
    else:
        FAILED += 1
        print(f"FAIL  {name} {detail}")


def main() -> int:
    ok, err, _ = validate_public_url("http://127.0.0.1/")
    check("ssrf: localhost blocked", not ok and "blocked" in err)

    ok2, err2, _ = validate_public_url("ftp://example.com")
    check("ssrf: ftp blocked", not ok2)

    # Public URL — may use playwright or httpx fallback depending on environment
    result = fetch_url_js_sync("https://example.com", max_chars=500)
    check("fetch: returns content", len(result) > 20, result[:80])
    check("fetch: not hard error", not result.startswith("ERROR:"), result[:80])

    print(f"\n{PASSED} passed, {FAILED} failed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    raise SystemExit(main())
