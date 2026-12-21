"""Bounded in-memory session store with TTL (single-instance POC). Holds conversation facts only; never a form
schema, never form values beyond what the user said."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from typing import Any

from app.contracts import Snapshot, TurnResponse
from app.errors import AppError, ErrorCode
from app.planner import Fact, PendingQuestion, RowRequest


@dataclass
class Session:
    id: str
    tenant_id: str
    user_id: str
    touched: float = field(default_factory=time.monotonic)
    facts: list[Fact] = field(default_factory=list)
    rows: list[RowRequest] = field(default_factory=list)
    pending: PendingQuestion | None = None
    history: deque[tuple[str, str]] = field(default_factory=lambda: deque(maxlen=8))
    turn_id: str | None = None
    step: int = 0
    replans: int = 0
    last_message: str = ""
    note: str = ""  # a remark for the final reply of this turn
    snapshot: Snapshot | None = None
    action_index: dict[str, tuple[str, str]] = field(default_factory=dict)
    replies: OrderedDict[tuple[str, int], TurnResponse] = field(default_factory=OrderedDict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def remember(self, key: tuple[str, int], response: TurnResponse) -> None:
        self.replies[key] = response
        while len(self.replies) > 20:
            self.replies.popitem(last=False)


class SessionStore:
    def __init__(self, ttl_seconds: float, max_sessions: int) -> None:
        self.ttl = ttl_seconds
        self.max_sessions = max_sessions
        self._sessions: OrderedDict[str, Session] = OrderedDict()

    def _evict(self) -> None:
        now = time.monotonic()
        for sid in [sid for sid, s in self._sessions.items() if now - s.touched > self.ttl]:
            del self._sessions[sid]
        while len(self._sessions) > self.max_sessions:
            self._sessions.popitem(last=False)

    def open(self, session_id: str | None, tenant_id: str, user_id: str) -> Session:
        """Returns the caller's session or a new one. Another user's session id behaves like an unknown one."""
        self._evict()
        if session_id:
            session = self._sessions.get(session_id)
            if session and session.tenant_id == tenant_id and session.user_id == user_id:
                session.touched = time.monotonic()
                self._sessions.move_to_end(session_id)
                return session
        session = Session(id=f"s_{uuid.uuid4().hex}", tenant_id=tenant_id, user_id=user_id)
        self._sessions[session.id] = session
        return session

    def get(self, session_id: str, tenant_id: str, user_id: str) -> Session:
        self._evict()
        session = self._sessions.get(session_id)
        if session is None or session.tenant_id != tenant_id or session.user_id != user_id:
            raise AppError(
                ErrorCode.SESSION_NOT_FOUND,
                "That assistant session has ended. Send your message again.",
                status_code=404,
            )
        session.touched = time.monotonic()
        return session

    def delete(self, session_id: str, tenant_id: str, user_id: str) -> None:
        session = self._sessions.get(session_id)
        if session and session.tenant_id == tenant_id and session.user_id == user_id:
            del self._sessions[session_id]

    def stats(self) -> dict[str, Any]:
        return {"sessions": len(self._sessions)}
