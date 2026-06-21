"""Per-session token budget and circuit breaker (LLM04)."""
from __future__ import annotations

from dataclasses import dataclass, field
from threading import Lock


@dataclass
class SessionBudget:
    tokens_used: int = 0
    failed_llm_calls: int = 0


class TokenBudgetManager:
    def __init__(self, max_tokens_per_session: int = 200_000, max_failures: int = 5) -> None:
        self.max_tokens = max_tokens_per_session
        self.max_failures = max_failures
        self._sessions: dict[str, SessionBudget] = {}
        self._lock = Lock()

    def _get(self, session_id: str) -> SessionBudget:
        with self._lock:
            if session_id not in self._sessions:
                self._sessions[session_id] = SessionBudget()
            return self._sessions[session_id]

    def allow(self, session_id: str, estimated_tokens: int = 0) -> tuple[bool, str]:
        budget = self._get(session_id)
        if budget.failed_llm_calls >= self.max_failures:
            return False, "circuit breaker: too many LLM failures"
        # max_tokens <= 0 — ліміт вимкнено (локальні LLM, вартість токенів не важлива)
        if self.max_tokens > 0 and budget.tokens_used + estimated_tokens > self.max_tokens:
            return False, "session token budget exceeded"
        return True, "ok"

    def record_usage(self, session_id: str, tokens: int) -> None:
        budget = self._get(session_id)
        budget.tokens_used += max(0, tokens)

    def record_failure(self, session_id: str) -> None:
        budget = self._get(session_id)
        budget.failed_llm_calls += 1

    def record_success(self, session_id: str) -> None:
        budget = self._get(session_id)
        budget.failed_llm_calls = 0

    def reset(self, session_id: str) -> None:
        with self._lock:
            self._sessions.pop(session_id, None)


from app.config import settings

token_budget = TokenBudgetManager(max_tokens_per_session=settings.max_tokens_per_session)
