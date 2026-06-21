"""Синхронні LLM-виклики для фонових потоків (Guardian, dedup, QA designer)."""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

import httpx
from openai import OpenAI

from app.config import settings
from app.llm.client import create_llm_sync_http_client, extract_text_content, normalize_base_url

log = logging.getLogger("hiveade.llm.sync")

_JSON_RE = re.compile(r"\{[\s\S]*\}")

_TRANSIENT_ERROR_MARKERS = (
    "connection error",
    "connection refused",
    "connection reset",
    "connection aborted",
    "timed out",
    "timeout",
    "temporarily unavailable",
    "502",
    "503",
    "504",
)


def _is_transient_llm_error(exc: BaseException) -> bool:
    if isinstance(
        exc,
        (
            httpx.ConnectError,
            httpx.TimeoutException,
            httpx.RemoteProtocolError,
            httpx.ReadError,
            httpx.WriteError,
            httpx.PoolTimeout,
            httpx.NetworkError,
        ),
    ):
        return True
    type_name = type(exc).__name__
    if type_name in {"APIConnectionError", "APITimeoutError", "InternalServerError"}:
        return True
    msg = str(exc).lower()
    return any(marker in msg for marker in _TRANSIENT_ERROR_MARKERS)


def create_openai_sync_client() -> OpenAI:
    return OpenAI(
        base_url=normalize_base_url(settings.llm_base_url),
        api_key=settings.llm_api_key or "local",
        http_client=create_llm_sync_http_client(timeout=httpx.Timeout(600.0, connect=30.0)),
    )


def guardian_llm_model() -> str:
    return settings.memory_guardian_ai_model or settings.llm_model_fast or settings.llm_model


def qa_llm_model() -> str:
    """Та сама модель, що й у чаті / qa-explorer (не Guardian)."""
    from app.agents.router import model_for_role

    return model_for_role("qa-designer", settings)


def sync_chat_text(
    *,
    system: str,
    user: str,
    max_tokens: int = 2048,
    temperature: float = 0.1,
    model: str | None = None,
) -> str:
    return sync_chat_text_with_retry(
        system=system,
        user=user,
        max_tokens=max_tokens,
        temperature=temperature,
        model=model or guardian_llm_model(),
    )


def sync_chat_text_with_retry(
    *,
    system: str,
    user: str,
    max_tokens: int = 2048,
    temperature: float = 0.1,
    model: str | None = None,
) -> str:
    """Sync LLM call with retries — same policy as run_agent_loop."""
    resolved_model = model or guardian_llm_model()
    attempts = max(1, settings.llm_retry_max_attempts)
    delay = max(0.0, settings.llm_retry_base_delay_seconds)
    max_delay = max(delay, settings.llm_retry_max_delay_seconds)
    last_exc: Exception | None = None

    for attempt in range(1, attempts + 1):
        client = create_openai_sync_client()
        try:
            completion = client.chat.completions.create(
                model=resolved_model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                max_tokens=max_tokens,
                temperature=temperature,
            )
            message = completion.choices[0].message if completion.choices else None
            if not message:
                return ""
            return extract_text_content(message)
        except Exception as exc:
            last_exc = exc
            if not _is_transient_llm_error(exc) or attempt >= attempts:
                raise
            log.warning(
                "sync LLM retry %s/%s model=%s: %s",
                attempt,
                attempts,
                resolved_model,
                exc,
            )
            if delay > 0:
                time.sleep(delay)
                delay = min(delay * 2, max_delay)

    if last_exc:
        raise last_exc
    return ""


def sync_chat_json(
    *,
    system: str,
    user: str,
    max_tokens: int = 2048,
) -> dict[str, Any] | None:
    raw = sync_chat_text(system=system, user=user, max_tokens=max_tokens)
    if not raw.strip():
        return None
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end <= start:
        m = _JSON_RE.search(raw)
        if not m:
            return None
        blob = m.group(0)
    else:
        blob = raw[start : end + 1]
    try:
        data = json.loads(blob)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None
