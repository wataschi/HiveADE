"""Human-in-the-loop gate for critical actions."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import Enum
from typing import Any

from app.sessions.store import session_store


class ApprovalState(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


@dataclass
class PendingAction:
    action_id: str
    action_type: str
    payload: dict[str, Any]
    state: ApprovalState = ApprovalState.PENDING
    resume: dict[str, Any] | None = None
    session_id: str | None = None


CRITICAL_PREFIXES = ("delete_", "rm_", "spend_", "send_", "deploy_")

CRITICAL_TOOLS = frozenset(
    {
        "write_file",
        "delete_file",
        "run_command",
        "git_push",
        "git_merge",
        "run_tests",
        "start_dev_pipeline",
    }
)


def needs_hitl(tool_name: str, args: dict[str, Any] | None = None) -> bool:
    # HITL тимчасово вимкнено — критичні дії виконуються без «Схвалити».
    # Увімкнути знову: повернути логіку нижче і HITL_ENABLED=true у .env
    return False
    # if any(tool_name.startswith(p) for p in CRITICAL_PREFIXES):
    #     return True
    # if tool_name in CRITICAL_TOOLS:
    #     return True
    # if tool_name == "update_task_status":
    #     column = (args or {}).get("column", "")
    #     return column == "done"
    # return False


class HITLRegistry:
    def __init__(self) -> None:
        self._pending: dict[str, PendingAction] = {}

    def request(
        self,
        action_type: str,
        payload: dict[str, Any],
        *,
        resume: dict[str, Any] | None = None,
        session_id: str | None = None,
    ) -> PendingAction:
        aid = str(uuid.uuid4())
        item = PendingAction(
            action_id=aid,
            action_type=action_type,
            payload=payload,
            resume=resume,
            session_id=session_id,
        )
        self._pending[aid] = item
        session_store.save_hitl(aid, action_type, payload, resume, session_id)
        return item

    def resolve(self, action_id: str, approved: bool) -> PendingAction | None:
        stored = session_store.resolve_hitl(action_id, approved)
        item = self._pending.get(action_id)
        if item:
            item.state = ApprovalState.APPROVED if approved else ApprovalState.REJECTED
            return item
        if stored:
            return PendingAction(
                action_id=action_id,
                action_type=stored["action_type"],
                payload=stored["payload"],
                state=ApprovalState(stored["state"]),
                resume=stored.get("resume"),
                session_id=stored.get("session_id"),
            )
        return None

    def is_allowed(self, action_id: str) -> bool:
        item = self._pending.get(action_id)
        if item and item.state == ApprovalState.APPROVED:
            return True
        stored = session_store.get_hitl(action_id)
        return bool(stored and stored["state"] == "approved")

    def get(self, action_id: str) -> PendingAction | None:
        item = self._pending.get(action_id)
        if item:
            return item
        stored = session_store.get_hitl(action_id)
        if not stored:
            return None
        return PendingAction(
            action_id=action_id,
            action_type=stored["action_type"],
            payload=stored["payload"],
            state=ApprovalState(stored["state"]),
            resume=stored.get("resume"),
            session_id=stored.get("session_id"),
        )


hitl_registry = HITLRegistry()
