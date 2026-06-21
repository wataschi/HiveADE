"""Hybrid context compression: keep last N steps, summarize older."""
from __future__ import annotations

_KEEP_STEPS = 3


def compress_step_summaries(summaries: list[str], *, keep: int = _KEEP_STEPS) -> str:
    if not summaries:
        return ""
    if len(summaries) <= keep:
        return "\n".join(f"- {s}" for s in summaries)
    older = summaries[:-keep]
    recent = summaries[-keep:]
    compressed_older = " | ".join(s[:200] for s in older)
    lines = [f"[compressed earlier steps: {compressed_older}]"]
    lines.extend(f"- {s}" for s in recent)
    return "\n".join(lines)
