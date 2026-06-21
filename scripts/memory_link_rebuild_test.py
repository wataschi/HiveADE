#!/usr/bin/env python3
"""Тест перебудови wikilinks (prune + cap)."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp(prefix="hiveade-link-rebuild-"))
os.environ["HIVEADE_DB"] = str(_tmp / "test.db")
os.environ["MEMORY_DIR"] = str(_tmp / "memory")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "orchestrator"))

from app.memory import parser as mp  # noqa: E402
from app.memory.linking import analyze_graph, rebuild_all_note_links  # noqa: E402

mem = Path(os.environ["MEMORY_DIR"])
mem.mkdir(parents=True, exist_ok=True)

# Hub note з 20 звʼязками (hairball) — лише 5 цілей існують
targets = [f"target-{i}" for i in range(20)]
for t in targets[:5]:
    (mem / f"{t}.md").write_text(
        f"---\ntags: research\n---\n# {t}\n\nUnique domain {t} content xyz123.\n",
        encoding="utf-8",
    )
link_lines = "\n".join(f"- [[{t}]]" for t in targets)
(mem / "hub.md").write_text(
    f"---\ntags: research\n---\n# Hub\n\nCentral hub note.\n\n## Звʼязки\n\n{link_lines}\n",
    encoding="utf-8",
)

notes = [mp.parse_note(p) for p in sorted(mem.glob("*.md"))]
before = len(mp.parse_links_section(notes[0].body if notes[0].path.name == "hub.md" else mp.parse_note(mem / "hub.md").body))
hub = mp.parse_note(mem / "hub.md")
before = len(mp.parse_links_section(hub.body))

result = rebuild_all_note_links(notes)
hub2 = mp.parse_note(mem / "hub.md")
after = len(mp.parse_links_section(hub2.body))

print("hub links before:", before, "after:", after, "removed:", result.links_removed)
assert before == 20
assert after <= 12
assert result.links_removed >= 8
print("OK link rebuild test")
