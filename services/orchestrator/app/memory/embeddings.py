"""Embedding service: OpenAI-compatible API primary, fastembed fallback."""
from __future__ import annotations

import hashlib
import logging
import math
import re
import struct
from typing import Sequence

from app.config import settings

log = logging.getLogger("hiveade.memory.embeddings")

_WORD_RE = re.compile(r"[\w\u0400-\u04FF]{2,}")
_fastembed_model = None
_dims_cache: int | None = None
_api_embeddings_available: bool | None = None
_fastembed_available: bool | None = None
_last_embed_backend: str = "hash"


def last_embed_backend() -> str:
    return _last_embed_backend


def expected_stored_model_name() -> str:
    """Як має називатися model_name у SQLite для поточного режиму."""
    if settings.embedding_offline or not settings.vector_memory_enabled:
        return "hash-fallback"
    return settings.embedding_model or "text-embedding-bge-m3"


def stored_model_name_for_backend(backend: str) -> str:
    if backend == "api":
        return settings.embedding_model or "text-embedding-bge-m3"
    if backend == "fastembed":
        fb = settings.embedding_model_fastembed or "default"
        return f"fastembed:{fb}"
    return "hash-fallback"


def api_embeddings_ready() -> bool:
    return _api_embeddings_available is True


def reset_api_availability() -> None:
    global _api_embeddings_available
    _api_embeddings_available = None


def embedding_dims() -> int:
    global _dims_cache
    if _dims_cache is not None:
        return _dims_cache
    _dims_cache = max(64, int(settings.embedding_dims))
    return _dims_cache


def _hash_embedding(text: str, dims: int) -> list[float]:
    """Deterministic bag-of-words fallback when no embedding API is available."""
    vec = [0.0] * dims
    for word in _WORD_RE.findall(text.lower()):
        h = int(hashlib.md5(word.encode("utf-8")).hexdigest(), 16)
        idx = h % dims
        vec[idx] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _pack_embedding(vec: Sequence[float]) -> bytes:
    return struct.pack(f"{len(vec)}f", *vec)


def unpack_embedding(blob: bytes) -> list[float]:
    n = len(blob) // 4
    return list(struct.unpack(f"{n}f", blob))


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def _get_fastembed():
    global _fastembed_model, _fastembed_available
    if _fastembed_available is False:
        return None
    if _fastembed_model is not None:
        return _fastembed_model
    try:
        from fastembed import TextEmbedding

        model_name = settings.embedding_model_fastembed or "BAAI/bge-small-en-v1.5"
        _fastembed_model = TextEmbedding(model_name=model_name)
        _fastembed_available = True
        return _fastembed_model
    except Exception as exc:
        _fastembed_available = False
        log.warning("fastembed unavailable: %s", exc)
        return None


def _embed_openai(texts: list[str]) -> list[list[float]] | None:
    global _api_embeddings_available
    if settings.embedding_offline or _api_embeddings_available is False:
        return None
    try:
        import httpx
        from openai import OpenAI

        from app.llm.client import create_llm_sync_http_client, normalize_base_url

        timeout = httpx.Timeout(
            max(10.0, float(settings.embedding_timeout_seconds)),
            connect=5.0,
        )
        client = OpenAI(
            base_url=normalize_base_url(settings.llm_base_url),
            api_key=settings.llm_api_key or "local",
            http_client=create_llm_sync_http_client(timeout=timeout),
            max_retries=0,
        )
        model = settings.embedding_model or "text-embedding-bge-m3"
        resp = client.embeddings.create(model=model, input=texts)
        out: list[list[float]] = []
        for item in sorted(resp.data, key=lambda x: x.index):
            out.append(list(item.embedding))
        if out:
            log.info(
                "Embeddings via %s (%d dims, %d texts)",
                model,
                len(out[0]),
                len(out),
            )
            _api_embeddings_available = True
        return out if len(out) == len(texts) else None
    except Exception as exc:
        _api_embeddings_available = False
        log.warning("Embeddings API failed (%s): %s", settings.embedding_model, exc)
        return None


def _embed_fastembed(texts: list[str]) -> list[list[float]] | None:
    if settings.embedding_offline:
        return None
    model = _get_fastembed()
    if model is None:
        return None
    try:
        vectors = list(model.embed(texts))
        return [list(v) for v in vectors]
    except Exception as exc:
        log.warning("fastembed embed failed: %s", exc)
        return None


class EmbeddingService:
    """Sync embedding batch (called from asyncio.to_thread)."""

    def embed(self, texts: list[str]) -> list[list[float]]:
        global _dims_cache, _last_embed_backend
        cleaned = [(t or "").strip() for t in texts]
        if not cleaned:
            return []
        if not settings.vector_memory_enabled or settings.embedding_offline:
            _last_embed_backend = "hash"
            dims = embedding_dims()
            return [_hash_embedding(t, dims) for t in cleaned]

        result = _embed_openai(cleaned)
        if result is not None:
            _last_embed_backend = "api"
        elif (result := _embed_fastembed(cleaned)) is not None:
            _last_embed_backend = "fastembed"
        else:
            _last_embed_backend = "hash"
            dims = embedding_dims()
            log.info("Using hash embedding fallback for %d texts", len(cleaned))
            return [_hash_embedding(t, dims) for t in cleaned]

        if result and _dims_cache is None:
            _dims_cache = len(result[0])
        return result

    def embed_query(self, query: str) -> list[float]:
        vecs = self.embed([query])
        return vecs[0] if vecs else _hash_embedding(query, embedding_dims())

    @staticmethod
    def pack(vec: Sequence[float]) -> bytes:
        return _pack_embedding(vec)


embedding_service = EmbeddingService()
