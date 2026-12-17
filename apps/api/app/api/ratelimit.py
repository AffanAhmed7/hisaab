"""Sliding-window rate limit per client, protecting LLM spend on the upload endpoint.

Adapters: `InMemoryRateLimiter` (single process) and `RedisRateLimiter` (`app/infra/redis.py`),
which shares one window across every API instance. Client keys come from the socket address;
uvicorn's `--proxy-headers` rewrites it from X-Forwarded-For only for trusted proxies.
"""

from __future__ import annotations

import time
from collections import deque
from typing import Protocol

from app.core.errors import RateLimited


class RateLimiter(Protocol):
    async def check(self, key: str) -> None:
        """Record a hit for `key`; raise RateLimited if it is over the limit."""
        ...


def too_many(retry_after_s: float) -> RateLimited:
    return RateLimited(f"Too many audits. Try again in {int(retry_after_s) + 1} s.")


class InMemoryRateLimiter:
    def __init__(self, per_minute: int, window_s: float = 60.0) -> None:
        self.limit = per_minute
        self.window_s = window_s
        self._hits: dict[str, deque[float]] = {}

    async def check(self, key: str) -> None:
        now = time.monotonic()
        q = self._hits.setdefault(key, deque())
        while q and q[0] <= now - self.window_s:
            q.popleft()
        if len(q) >= self.limit:
            raise too_many(q[0] + self.window_s - now)
        q.append(now)
        if len(self._hits) > 10_000:  # bound memory: drop idle clients
            for k in [k for k, v in self._hits.items() if not v]:
                del self._hits[k]
