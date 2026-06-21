"""Shared LLM client helpers."""
from __future__ import annotations

from typing import Any

import httpx
from openai import AsyncOpenAI

from app.config import settings


def create_llm_http_client(**kwargs: Any) -> httpx.AsyncClient:
    """HTTP-клієнт для LLM; опційно через Tailscale SOCKS5 proxy."""
    proxy = settings.llm_http_proxy or None
    return httpx.AsyncClient(proxy=proxy, **kwargs)


def create_llm_sync_http_client(**kwargs: Any) -> httpx.Client:
    """Sync HTTP-клієнт (OpenAI sync SDK, embeddings)."""
    proxy = settings.llm_http_proxy or None
    return httpx.Client(proxy=proxy, **kwargs)


def normalize_base_url(url: str) -> str:
    """Ensure OpenAI SDK hits /v1/chat/completions on LM Studio, Ollama, vLLM."""
    base = url.rstrip("/")
    if not base.endswith("/v1"):
        return f"{base}/v1"
    return base


def create_openai_client() -> AsyncOpenAI:
    return AsyncOpenAI(
        base_url=normalize_base_url(settings.llm_base_url),
        api_key=settings.llm_api_key or "local",
        http_client=create_llm_http_client(timeout=httpx.Timeout(600.0, connect=30.0)),
    )


def extract_message(completion: Any) -> tuple[Any | None, str | None]:
    """Parse chat completion; return (message, error)."""
    if completion is None:
        return None, "empty completion response"

    choices = getattr(completion, "choices", None)
    if choices is None:
        err = getattr(completion, "error", None)
        if err:
            return None, f"LLM error: {err}"
        return None, "LLM returned choices=null (check LLM_BASE_URL)"

    if len(choices) == 0:
        return None, "LLM returned empty choices list"

    message = choices[0].message
    if message is None:
        return None, "LLM returned empty message"

    return message, None


def get_finish_reason(completion: Any) -> str | None:
    choices = getattr(completion, "choices", None)
    if not choices:
        return None
    return getattr(choices[0], "finish_reason", None)


def extract_text_content(message: Any) -> str:
    """Extract visible assistant text from OpenAI/LM Studio message objects."""
    raw = getattr(message, "content", None)

    if isinstance(raw, str):
        text = raw.strip()
        if text:
            return text

    if isinstance(raw, list):
        parts: list[str] = []
        for block in raw:
            if isinstance(block, dict):
                if block.get("type") == "text":
                    parts.append(str(block.get("text", "")))
            else:
                part_text = getattr(block, "text", None)
                if part_text:
                    parts.append(str(part_text))
        joined = "".join(parts).strip()
        if joined:
            return joined

    if hasattr(message, "model_dump"):
        data = message.model_dump()
        for key in ("content", "text", "refusal"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()

    return ""


def empty_content_hint(completion: Any) -> str:
    reason = get_finish_reason(completion)
    if reason == "length":
        return (
            "Модель вичерпала ліміт токенів на reasoning перед відповіддю. "
            "Зменште промпт, вимкніть thinking у LM Studio або збільште MAX_TOKENS_PER_TURN."
        )
    return "Модель повернула порожню відповідь. Спробуйте ще раз або вимкніть tool-calling."
