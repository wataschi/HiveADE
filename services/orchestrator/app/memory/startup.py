"""Автоматичний reindex vector memory при деплої (Railway) та відновленні embeddings API."""
from __future__ import annotations

import asyncio
import logging
import os

from app.config import settings

log = logging.getLogger("hiveade.memory.startup")


async def start_vector_memory_tasks() -> None:
    """Фонові задачі: reindex при старті + повтор при появі BGE-M3 API."""
    if not settings.vector_memory_enabled:
        return

    from app.memory.embeddings import embedding_service, reset_api_availability
    from app.memory.vector_store import vector_store

    async def _reindex(reason: str) -> None:
        if vector_store.reindex_status().get("running"):
            return
        log.info("Vector reindex starting (%s)", reason)
        try:
            result = await asyncio.to_thread(vector_store.reindex_all)
            log.info("Vector reindex finished (%s): %s", reason, result)
        except Exception as exc:
            log.warning("Vector reindex failed (%s): %s", reason, exc)

    if settings.vector_reindex_on_start or vector_store.index_needs_rebuild():
        asyncio.create_task(_reindex("startup"))

    if settings.embedding_offline:
        return

    interval = max(30, int(os.getenv("EMBEDDING_RECOVERY_INTERVAL_SECONDS", "120")))

    async def _recovery_loop() -> None:
        while True:
            await asyncio.sleep(interval)
            if not vector_store.index_has_hash_fallback():
                continue
            reset_api_availability()
            await asyncio.to_thread(embedding_service.embed, ["hiveade embedding probe"])
            from app.memory import embeddings as emb

            if not emb.api_embeddings_ready():
                continue
            log.info("Embeddings API recovered — scheduling vector reindex")
            await _reindex("api-recovered")

    asyncio.create_task(_recovery_loop())
