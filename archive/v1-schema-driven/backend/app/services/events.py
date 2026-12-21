"""Session event fan-out for SSE.

Each event is written to `session_events` first, then pushed to in-process subscribers. Streams also poll
the table, so a client connected to a different backend instance still receives events, and a client that
reconnects with Last-Event-ID replays exactly what it missed.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections import defaultdict
from typing import Any

from app.persistence.store import Store

log = logging.getLogger(__name__)

EVENT_TYPES = (
    "status",
    "assistant_message",
    "clarification",
    "patch_ready",
    "patch_applied",
    "patch_superseded",
    "review",
    "submitted",
    "error",
    "done",
)


class EventBroker:
    def __init__(self, store: Store) -> None:
        self._store = store
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(set)

    def subscribe(self, session_id: str) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        self._subscribers[session_id].add(queue)
        return queue

    def unsubscribe(self, session_id: str, queue: asyncio.Queue[dict[str, Any]]) -> None:
        subscribers = self._subscribers.get(session_id)
        if subscribers is not None:
            subscribers.discard(queue)
            if not subscribers:
                self._subscribers.pop(session_id, None)

    async def publish(self, session_id: uuid.UUID | str, event_type: str, data: dict[str, Any]) -> dict[str, Any]:
        assert event_type in EVENT_TYPES, event_type
        sid = uuid.UUID(str(session_id))
        event_id = await self._store.insert_event(sid, event_type, data)
        event = {"id": event_id, "type": event_type, "data": data}
        for queue in list(self._subscribers.get(str(sid), ())):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                log.warning("sse subscriber queue full; client will catch up from the database")
        return event
