"""Sandbox command execution (re-export shared runner)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

_shared = Path(os.environ.get("SANDBOX_SHARED", "/app/sandbox-shared"))
if _shared.is_dir() and str(_shared) not in sys.path:
    sys.path.insert(0, str(_shared))

from sandbox.runner import (  # noqa: E402
    SandboxResult,
    is_command_allowed,
    is_critical_command,
    normalize_script_language,
    parse_command,
    run_command,
    run_script,
    run_tests,
)

__all__ = [
    "SandboxResult",
    "is_command_allowed",
    "is_critical_command",
    "normalize_script_language",
    "parse_command",
    "run_command",
    "run_script",
    "run_tests",
]
