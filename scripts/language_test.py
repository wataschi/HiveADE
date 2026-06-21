"""Тест евристики визначення мови запиту (app/agents/language.py)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, "/app")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "orchestrator"))

from app.agents.language import (  # noqa: E402
    FALLBACK_LANGUAGE,
    detect_language,
    final_language_directive,
    resolve_response_language,
    working_language_directive,
)

CASES = [
    ("Parse the DOM tree of this site and give it to me", "англійська"),
    ("Fix this bug please", "англійська"),
    ("Зпарси DOM дерево сайту і надай мені", "українська"),
    ("Распарси DOM дерево сайта, пожалуйста, выведи всё", "російська"),
    ("```python\nimport os\nprint(os.getcwd())\n``` поясни цей код", "українська"),
    ("ok", None),
    ("", None),
    ("Надай в читабельному вигляді", "українська"),
]

failed = 0
for text, expected in CASES:
    got = detect_language(text)
    status = "OK " if got == expected else "FAIL"
    if got != expected:
        failed += 1
    print(f"{status} {expected!r:14} <- {text[:50]!r} (got {got!r})")

directive = final_language_directive("Please list all files")
assert "українська" in directive, directive
assert "КРИТИЧНО" in directive, directive
print("OK  final directive (always UK):", directive.splitlines()[0])

directive_uk_default = final_language_directive("ok")
assert FALLBACK_LANGUAGE in directive_uk_default, directive_uk_default
assert "незалежно від мови запиту" in directive_uk_default, directive_uk_default
print("OK  final directive (fallback UK):", directive_uk_default.splitlines()[1])

resolved = resolve_response_language("ok", fallback="Please continue in English")
assert resolved == "українська", resolved
print("OK  resolve always Ukrainian:", resolved)

working = working_language_directive()
assert "англійською" in working, working
print("OK  working directive:", working)

print(f"\n{'PASS' if not failed else 'FAIL'}")
sys.exit(1 if failed else 0)
