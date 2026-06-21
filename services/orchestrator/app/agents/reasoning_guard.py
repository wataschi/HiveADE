"""Detect runaway reasoning loops (common with local thinking models)."""
from __future__ import annotations

import re
from collections import Counter

_LOOP_PHRASE_RE = re.compile(
    r"(?i)(step\s*1:|let's execute|one detail:|ready\.\s*$|i'll read|спочатку прочитаю)"
)


def detect_reasoning_loop(text: str, *, min_line_repeats: int = 4) -> bool:
    """True if assistant text looks stuck repeating the same planning lines."""
    src = (text or "").strip()
    if src.count("Step 1:") >= 3 or src.count("Let's execute") >= 3:
        return True

    if len(src) < 400:
        return False

    lines = [ln.strip() for ln in src.splitlines() if ln.strip()]
    if len(lines) >= min_line_repeats:
        top_count = Counter(lines).most_common(1)[0][1]
        if top_count >= min_line_repeats:
            return True

    hits = len(_LOOP_PHRASE_RE.findall(src))
    if hits >= 6:
        return True

    if len(src) > 6000 and "tool" not in src.lower() and "##" not in src:
        return True

    return False


REASONING_LOOP_NUDGE = (
    "[system: reasoning зациклився або занадто довгий. "
    "ЗАБОРОНЕНО повторювати ті самі кроки. "
    "Дай один короткий блок (≤12 рядків) АБО одразу виклич tool (patch_file, read_file, run_script). "
    "Не пиши «Step 1» знову.]"
)
