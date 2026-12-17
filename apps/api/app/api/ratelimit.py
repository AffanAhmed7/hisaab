"""Sliding-window rate limit per client, protecting LLM spend on the upload endpoint.

In-process (single node). Behind a load balancer, swap for a Redis-backed limiter and derive
the client key from a trusted X-Forwarded-For hop instead of the socket address.
"""

from __future__ import annotations

import time
from collections import deque

from app.core.errors import RateLimited


class RateLimiter:
    def __init__(self, per_minute: int, window_s: float = 60.0) -> None:
        self.limit = per_minute
        self.window_s = window_s
        self._hits: dict[str, deque[float]] = {}

    def check(self, key: str) -> None:
        now = time.monotonic()
        q = self._hits.setdefault(key, deque())
        while q and q[0] <= now - self.window_s:
            q.popleft()
        if len(q) >= self.limit:
            retry = int(q[0] + self.window_s - now) + 1
            raise RateLimited(f"Too many audits. Try again in {retry} s.")
        q.append(now)
        if len(self._hits) > 10_000:  # bound memory: drop idle clients
            for k in [k for k, v in self._hits.items() if not v]:
                del self._hits[k]
