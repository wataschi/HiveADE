"""Split note text into overlapping chunks for vector indexing."""
from __future__ import annotations

import re
from dataclasses import dataclass

_SECTION_RE = re.compile(r"^##\s+(.+)$", re.MULTILINE)


@dataclass
class TextChunk:
    index: int
    text: str
    char_start: int
    char_end: int
    section: str = ""


def _section_name(block: str) -> str:
    first = (block or "").lstrip().split("\n", 1)[0].strip()
    m = re.match(r"^##\s+(.+)$", first)
    return m.group(1).strip() if m else ""


def _sliding_chunks(
    src: str,
    *,
    chunk_size: int,
    overlap: int,
    start_offset: int = 0,
    start_index: int = 0,
    section: str = "",
) -> list[TextChunk]:
    chunks: list[TextChunk] = []
    start = 0
    idx = start_index
    while start < len(src):
        end = min(len(src), start + chunk_size)
        if end < len(src):
            break_at = src.rfind("\n\n", start + chunk_size // 3, end)
            if break_at > start:
                end = break_at
            else:
                break_at = src.rfind("\n", start + chunk_size // 3, end)
                if break_at > start:
                    end = break_at
        piece = src[start:end].strip()
        if piece:
            chunks.append(
                TextChunk(idx, piece, start_offset + start, start_offset + end, section=section)
            )
            idx += 1
        if end >= len(src):
            break
        start = max(start + 1, end - overlap)
    return chunks


def chunk_text(
    text: str,
    *,
    chunk_size: int = 600,
    overlap: int = 80,
) -> list[TextChunk]:
    """Розбиття за ## секціями; великі секції — sliding window."""
    src = (text or "").strip()
    if not src:
        return []
    if len(src) <= chunk_size:
        return [TextChunk(0, src, 0, len(src), section=_section_name(src) or "body")]

    parts = re.split(r"(?=^##\s+)", src, flags=re.MULTILINE)
    if len(parts) <= 1:
        return _sliding_chunks(
            src,
            chunk_size=chunk_size,
            overlap=overlap,
            section="body",
        )

    out: list[TextChunk] = []
    idx = 0
    cursor = 0
    for part in parts:
        part = part.strip()
        if not part:
            continue
        at = src.find(part, cursor)
        if at < 0:
            at = cursor
        sec = _section_name(part) or "body"
        if len(part) <= chunk_size:
            out.append(TextChunk(idx, part, at, at + len(part), section=sec))
            idx += 1
        else:
            subs = _sliding_chunks(
                part,
                chunk_size=chunk_size,
                overlap=overlap,
                start_offset=at,
                start_index=idx,
                section=sec,
            )
            out.extend(subs)
            if subs:
                idx = subs[-1].index + 1
        cursor = at + len(part)
    return out if out else _sliding_chunks(src, chunk_size=chunk_size, overlap=overlap, section="body")
