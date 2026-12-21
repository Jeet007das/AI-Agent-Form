"""In-process sliding-window rate limiter. Per instance only; production should use a shared store."""

from __future__ import annotations

import math
import time
from collections import deque

from app.core.errors import AppError, ErrorCode


class SlidingWindowLimiter:
    def __init__(self, limit: int, window_seconds: float = 60.0) -> None:
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = {}

    def check(self, key: str) -> None:
        now = time.monotonic()
        hits = self._hits.setdefault(key, deque())
        while hits and now - hits[0] >= self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            retry_after = max(1, math.ceil(self.window - (now - hits[0])))
            raise AppError(
                ErrorCode.RATE_LIMITED,
                "Too many requests. Wait a moment and try again.",
                status_code=429,
                retryable=True,
                details={"retry_after_seconds": retry_after},
            )
        hits.append(now)
