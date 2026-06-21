#!/usr/bin/env python3
"""Тест retrieval engine (offline hash embeddings)."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp(prefix="hiveade-retrieval-"))
os.environ["HIVEADE_DB"] = str(_tmp / "test.db")
os.environ["MEMORY_DIR"] = str(_tmp / "memory")
os.environ["EMBEDDING_OFFLINE"] = "true"
os.environ["VECTOR_MEMORY_ENABLED"] = "true"

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "orchestrator"))

from app.memory.retrieval import (  # noqa: E402
    RetrievalOptions,
    RetrievalPolicy,
    is_domain_brand_query,
    resolve_search_mode,
    retrieve,
)
from app.memory.vector_store import vector_store  # noqa: E402

mem = Path(os.environ["MEMORY_DIR"])
mem.mkdir(parents=True, exist_ok=True)
(mem / "db-optimization.md").write_text(
    """---
title: PostgreSQL optimization
tags: research, database
created: 2026-03-01T00:00:00+00:00
---
# PostgreSQL optimization

## Findings
Analyze slow queries with EXPLAIN. Add indexes on foreign keys.

## Actions
Vacuum and reindex weekly.
""",
    encoding="utf-8",
)
(mem / "unrelated-ui.md").write_text(
    """---
title: UI colors
tags: design
created: 2025-01-01T00:00:00+00:00
---
# UI palette
Use dark theme tokens.
""",
    encoding="utf-8",
)

vector_store.reindex_all()

hits = retrieve(
    "оптимізація бази даних postgres",
    RetrievalOptions(policy=RetrievalPolicy.AUTO, exclude_tag="skill"),
)
assert hits, "expected hits"
assert any("db-optimization" in h.note_id for h in hits), hits
assert hits[0].citation.startswith("[["), hits[0].citation
assert hits[0].snippet, "snippet required"
print("OK retrieval test:", [(h.note_id, h.score, h.citation) for h in hits])

# Domain query → keyword mode; no note about syvi → empty after agent threshold
assert is_domain_brand_query("syvi.com.ua brand analysis")
assert resolve_search_mode("syvi.com.ua brand analysis", "hybrid") == "keyword"
syvi_hits = retrieve(
    "syvi.com.ua brand analysis",
    RetrievalOptions(policy=RetrievalPolicy.RESEARCH, min_score=0.45),
)
assert not syvi_hits, f"expected no relevant syvi hits, got {syvi_hits}"

# Low-score semantic noise filtered by agent threshold
noisy = retrieve(
    "syvi.com.ua brand analysis",
    RetrievalOptions(policy=RetrievalPolicy.RESEARCH, min_score=None),
)
if noisy:
    filtered = retrieve(
        "syvi.com.ua brand analysis",
        RetrievalOptions(policy=RetrievalPolicy.RESEARCH, min_score=0.45),
    )
    assert not filtered or all(h.score >= 0.45 for h in filtered)

print("OK domain + threshold tests")
