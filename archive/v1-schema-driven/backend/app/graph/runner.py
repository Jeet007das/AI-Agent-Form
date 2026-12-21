"""Drives the graph for a session: one run at a time per session, resumed from Postgres checkpoints.

Turns run in the background (LLM calls are slow) and report through SSE. Patch acknowledgements and
confirmations run inline because they make no LLM calls. Per-session locks are per process; running
several replicas would need a database advisory lock instead.
"""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.types import Command

from app.core.errors import AppError, ErrorCode
from app.core.logging import session_id_var
from app.graph.builder import AssistantGraph
from app.graph.state import GraphDeps

log = logging.getLogger(__name__)


def _config(session_id: str) -> RunnableConfig:
    return {"configurable": {"thread_id": session_id}}


class GraphRunner:
    def __init__(self, graph: AssistantGraph, deps: GraphDeps) -> None:
        self.graph = graph
        self.deps = deps
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._busy: set[str] = set()
        self._tasks: set[asyncio.Task[None]] = set()
        self._session_tasks: dict[str, asyncio.Task[None]] = {}

    def is_busy(self, session_id: str) -> bool:
        return session_id in self._busy

    async def waiting_for(self, session_id: str) -> dict[str, Any] | None:
        snapshot = await self.graph.aget_state(_config(session_id))
        return snapshot.interrupts[0].value if snapshot.interrupts else None

    async def _drive(self, session_id: str, event: dict[str, Any]) -> None:
        config = _config(session_id)
        snapshot = await self.graph.aget_state(config)
        if snapshot.next and not snapshot.interrupts:
            log.warning("finishing a run interrupted by a restart")
            await self.graph.ainvoke(None, config, context=self.deps)
            snapshot = await self.graph.aget_state(config)
        if snapshot.interrupts:
            payload: Any = Command(resume=event)
        elif snapshot.values.get("phase") == "submitted":
            raise AppError(ErrorCode.SESSION_SUBMITTED, "This form was already submitted.", status_code=409)
        else:
            payload = {
                "session_id": session_id,
                "event": event,
                "phase": "processing",
                "issues": [],
                "reevaluations": 0,
            }
        await asyncio.wait_for(
            self.graph.ainvoke(payload, config, context=self.deps),
            timeout=self.deps.settings.graph_turn_timeout_seconds,
        )

    def try_reserve(self, session_id: str) -> bool:
        """Claims the session for a turn. Synchronous, so two requests cannot both win."""
        if session_id in self._busy:
            return False
        self._busy.add(session_id)
        return True

    def release(self, session_id: str) -> None:
        self._busy.discard(session_id)

    def start_turn(self, session_id: str, event: dict[str, Any]) -> None:
        """Runs a turn in the background. The caller must hold a reservation from `try_reserve`."""

        async def run() -> None:
            token = session_id_var.set(session_id)
            try:
                async with self._locks[session_id]:
                    await self._drive(session_id, event)
            except Exception as exc:  # report every failure to the client; never show false success
                await self._report_failure(session_id, exc)
            finally:
                self._busy.discard(session_id)
                session_id_var.reset(token)

        def forget(done: asyncio.Task[None]) -> None:
            self._tasks.discard(done)
            if self._session_tasks.get(session_id) is done:
                del self._session_tasks[session_id]

        task = asyncio.create_task(run())
        self._tasks.add(task)
        self._session_tasks[session_id] = task
        task.add_done_callback(forget)

    def lock(self, session_id: str) -> asyncio.Lock:
        return self._locks[session_id]

    async def resume_locked(self, session_id: str, event: dict[str, Any]) -> None:
        """Resumes the graph; the caller holds `lock(session_id)`."""
        await self._drive(session_id, event)

    async def _report_failure(self, session_id: str, exc: Exception) -> None:
        if isinstance(exc, AppError):
            code, message, retryable = exc.code, exc.message, exc.retryable
        elif isinstance(exc, TimeoutError):
            code, message, retryable = (
                "TURN_TIMEOUT",
                "That took too long, so I stopped. Please try again.",
                True,
            )
        else:
            log.exception("turn failed")
            code, message, retryable = (
                ErrorCode.INTERNAL_ERROR,
                "Something went wrong while handling your message. Please try again.",
                True,
            )
        try:
            await self.deps.events.publish(
                session_id, "error", {"code": code, "message": message, "retryable": retryable}
            )
            await self.deps.events.publish(session_id, "status", {"state": "idle"})
            await self.deps.events.publish(session_id, "done", {})
        except Exception:
            log.exception("could not report turn failure (database unavailable?)")

    async def wait_idle(self, session_id: str, seconds: float = 30) -> None:
        """Waits for the session's background turn, if any, to finish."""
        task = self._session_tasks.get(session_id)
        if task is not None and not task.done():
            await asyncio.wait([task], timeout=seconds)

    async def shutdown(self, seconds: float = 10) -> None:
        if self._tasks:
            await asyncio.wait(list(self._tasks), timeout=seconds)
