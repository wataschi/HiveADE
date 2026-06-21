#!/usr/bin/env python3
"""Bulk reindex all markdown notes into the vector memory store."""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "orchestrator"))

# Локальний dev (Windows/host) — docker-шляхи з .env не існують на диску
_local_db = ROOT / "data" / "hiveade" / "hiveade.db"
_local_mem = ROOT / "data" / "memory"
if _local_db.parent.is_dir():
    os.environ.setdefault("HIVEADE_DB", str(_local_db))
if _local_mem.is_dir():
    os.environ.setdefault("MEMORY_DIR", str(_local_mem))

from app.config import settings
from app.memory.vector_store import vector_store

def main() -> int:
    print(f"Reindexing notes in {settings.memory_dir} -> {settings.hiveade_db}")
    result = vector_store.reindex_all()
    print(f"Indexed {result.get('indexed', 0)}/{result.get('total', 0)} notes")
    errors = result.get("errors") or []
    for err in errors[:10]:
        print(f"  ERROR: {err}")
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
