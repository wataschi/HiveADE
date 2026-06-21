"""Output guard — validate model/tool output before side effects."""
from __future__ import annotations

import re

UNSAFE_URL = re.compile(r"(?i)(file://|gopher://|dict://)")
SCRIPT_TAG = re.compile(r"(?i)<\s*script\b")
_FENCE_RE = re.compile(r"```[\s\S]*?```", re.MULTILINE)


def _outside_code_fences(text: str) -> str:
    return _FENCE_RE.sub("", text or "")


def validate_text_output(text: str) -> tuple[bool, str]:
    if UNSAFE_URL.search(text):
        return False, "blocked unsafe URL scheme in output"
    if len(text) > 200_000:
        return False, "output too large"
    # <script> у fenced code blocks — OK (UI: DOMPurify / pre).
    # Поза блоками — теж не блокуємо весь reply: Markdown UI санітизує;
    # інтерактивні додатки мають публікуватись через render_web_app (artifact iframe).
    if SCRIPT_TAG.search(_outside_code_fences(text)):
        return True, "ok"
    return True, "ok"


def strip_html(text: str) -> str:
    return SCRIPT_TAG.sub("", text)
