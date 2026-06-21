"""Офлайн-тест перевірки синтаксису Python перед run_script."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "sandbox"))

from runner import run_script, validate_script_syntax  # noqa: E402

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
    broken = "import urllib.request import json\nprint('x')"
    err = validate_script_syntax("python", broken)
    check("validate: broken imports", err is not None and "[syntax-error]" in err, repr(err))

    ok = validate_script_syntax("python", "import json\nprint(1)\n")
    check("validate: valid script", ok is None)

    with tempfile.TemporaryDirectory() as tmp:
        result = run_script("python", broken, tmp)
        check("run_script: rejects syntax", result.exit_code != 0, result.stderr)
        check("run_script: marker in stderr", "[syntax-error]" in result.stderr)

        good = run_script("python", "print('ok')", tmp)
        check("run_script: runs valid code", good.exit_code == 0, good.stderr)

    print(f"\n{PASSED} passed, {FAILED} failed")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
