#!/usr/bin/env python3
"""Діагностика щільності графа Memory (wikilinks).

Запуск:
    python scripts/analyze_memory_graph.py
    python scripts/analyze_memory_graph.py --memory-dir /data/memory
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "orchestrator"))

from app.config import settings  # noqa: E402
from app.memory import parser as mp  # noqa: E402
from app.memory.linking import analyze_graph, suggest_related  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="Analyze Memory wikilink graph density")
    ap.add_argument("--memory-dir", default=os.environ.get("MEMORY_DIR", settings.memory_dir))
    ap.add_argument("--sample", type=int, default=5, help="Show suggest_related for N random dense notes")
    args = ap.parse_args()

    mem = Path(args.memory_dir)
    if not mem.is_dir():
        print(f"ERROR: memory dir not found: {mem}", file=sys.stderr)
        return 1

    notes = [mp.parse_note(p) for p in sorted(mem.glob("*.md"))]
    health = analyze_graph(notes)
    report = health.to_dict()

    print("=== Memory Graph Health ===")
    print(json.dumps(report, ensure_ascii=False, indent=2))

    if not report.get("healthy"):
        print("\n⚠ Граф занадто щільний — типова причина: спільний тег «skill» + старий overlap-алгоритм.")
        print("  Норма: 3–10 осмислених outlinks на нотатку; hub (skills-index) — виняток.")

    dense = health.dense_notes[: args.sample]
    if dense:
        print(f"\n=== Приклад over-linked нотаток (top {len(dense)}) ===")
        by_id = {n.path.stem: n for n in notes}
        for stem, deg in dense:
            n = by_id.get(stem)
            if not n:
                continue
            print(f"\n{stem} ({deg} outlinks, tags={n.tags})")
            print(f"  links: {sorted(n.links)[:12]}{'…' if len(n.links) > 12 else ''}")
            new = suggest_related(n, notes, limit=3)
            print(f"  NEW algorithm would suggest: {new or '(none)'}")

    return 0 if report.get("healthy") else 2


if __name__ == "__main__":
    raise SystemExit(main())
