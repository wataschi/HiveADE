"""LLM connectivity probe."""
from __future__ import annotations

import time
from typing import Any

import httpx

from app.config import settings
from app.llm.client import create_llm_http_client, normalize_base_url


def _models_url() -> str:
    return f"{normalize_base_url(settings.llm_base_url)}/models"


def _headers() -> dict[str, str]:
    if settings.llm_api_key:
        return {"Authorization": f"Bearer {settings.llm_api_key}"}
    return {}


async def probe_llm() -> dict[str, Any]:
    """Check reachability of the configured OpenAI-compatible endpoint."""
    url = _models_url()
    configured = settings.llm_model
    t0 = time.perf_counter()

    try:
        async with create_llm_http_client(timeout=8.0) as client:
            response = await client.get(url, headers=_headers())
        latency_ms = round((time.perf_counter() - t0) * 1000)

        if response.status_code >= 400:
            return {
                "status": "error",
                "connected": False,
                "model": configured,
                "endpoint": normalize_base_url(settings.llm_base_url),
                "latency_ms": latency_ms,
                "error": f"HTTP {response.status_code}: {response.text[:200]}",
            }

        payload = response.json()
        ids = [m.get("id", "") for m in payload.get("data", []) if isinstance(m, dict)]
        model_available = configured in ids if ids else True

        return {
            "status": "ok" if model_available else "degraded",
            "connected": True,
            "model": configured,
            "model_available": model_available,
            "endpoint": normalize_base_url(settings.llm_base_url),
            "latency_ms": latency_ms,
            "models_count": len(ids),
            "error": None if model_available else f"Model '{configured}' not in endpoint list",
        }
    except httpx.TimeoutException:
        return {
            "status": "error",
            "connected": False,
            "model": configured,
            "endpoint": normalize_base_url(settings.llm_base_url),
            "latency_ms": None,
            "error": "Timeout connecting to LLM endpoint",
        }
    except httpx.ConnectError as exc:
        return {
            "status": "error",
            "connected": False,
            "model": configured,
            "endpoint": normalize_base_url(settings.llm_base_url),
            "latency_ms": None,
            "error": f"Connection refused: {exc}",
        }
    except Exception as exc:
        return {
            "status": "error",
            "connected": False,
            "model": configured,
            "endpoint": normalize_base_url(settings.llm_base_url),
            "latency_ms": None,
            "error": str(exc),
        }
