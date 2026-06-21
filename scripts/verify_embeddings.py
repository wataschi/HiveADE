#!/usr/bin/env python3
"""Перевірка embeddings API (BGE-M3 / LM Studio) та vector index."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "orchestrator"))

_local_db = ROOT / "data" / "hiveade" / "hiveade.db"
_local_mem = ROOT / "data" / "memory"
if _local_db.parent.is_dir():
    os.environ.setdefault("HIVEADE_DB", str(_local_db))
if _local_mem.is_dir():
    os.environ.setdefault("MEMORY_DIR", str(_local_mem))


def main() -> int:
    from app.config import settings
    from app.memory import embeddings as emb_mod
    from app.memory.embeddings import embedding_service
    from app.memory.vector_store import vector_store

    print(f"LLM_BASE_URL={settings.llm_base_url}")
    print(f"EMBEDDING_MODEL={settings.embedding_model}")
    print(f"EMBEDDING_DIMS={settings.embedding_dims}")
    print(f"EMBEDDING_OFFLINE={settings.embedding_offline}")

    if settings.embedding_offline:
        print("SKIP: EMBEDDING_OFFLINE=true (hash-only mode)")
        return 0

    sample = "HiveADE vector memory semantic search test"
    t0 = time.monotonic()
    vecs = embedding_service.embed([sample])
    elapsed = time.monotonic() - t0
    if not vecs:
        print("FAIL: empty embedding response")
        return 1

    dims = len(vecs[0])
    expected = settings.embedding_dims
    if emb_mod._api_embeddings_available is True:
        backend = "api"
    elif emb_mod._api_embeddings_available is False:
        backend = "hash-fallback (API/fastembed unavailable)"
    else:
        backend = "unknown"
    if dims != expected:
        backend += f", dims mismatch (expected {expected})"
    print(f"OK  {dims} dims in {elapsed:.2f}s ({backend})")

    stats = vector_store.index_stats()
    print(
        f"Index: {stats['indexed_notes']}/{stats.get('md_notes', '?')} notes, "
        f"{stats['chunks']} chunks, variants={stats['variants']}"
    )
    if vector_store.index_needs_rebuild():
        print("WARN: index stale — orchestrator auto-reindex on startup (Railway) or POST /api/memory/reindex")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
