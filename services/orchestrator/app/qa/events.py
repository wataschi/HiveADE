"""SSE event bus for QA panel live updates."""
from __future__ import annotations

import asyncio
import json
import logging
import threading
from typing import Any

log = logging.getLogger("hiveade.qa.events")


class QAEventBus:
    def __init__(self) -> None:
        self._subscribers: list[asyncio.Queue[dict[str, Any]]] = []
        self._main_loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()

    def set_main_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        with self._lock:
            self._main_loop = loop

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=200)
        self._subscribers.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        if q in self._subscribers:
            self._subscribers.remove(q)

    async def publish(self, event: dict[str, Any]) -> None:
        dead: list[asyncio.Queue[dict[str, Any]]] = []
        for q in self._subscribers:
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            self.unsubscribe(q)

    def _schedule_publish(self, event: dict[str, Any]) -> None:
        asyncio.create_task(self.publish(event))

    def publish_sync(self, event: dict[str, Any]) -> None:
        """Publish from sync code or worker threads into the FastAPI event loop."""
        with self._lock:
            main_loop = self._main_loop
        if main_loop is not None and main_loop.is_running():
            try:
                main_loop.call_soon_threadsafe(self._schedule_publish, event)
                return
            except RuntimeError as exc:
                log.warning("qa_events main loop schedule failed: %s", exc)
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self.publish(event))
        except RuntimeError:
            log.debug("qa_events publish_sync dropped (no event loop): %s", event.get("type"))


qa_events = QAEventBus()


def sse_format(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
