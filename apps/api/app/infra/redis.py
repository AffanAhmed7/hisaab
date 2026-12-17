"""Redis adapters: the event log (Redis Streams), the extraction cache and the rate limiter.
Together they let any number of API instances share audit streams and limits.

Requires the `redis` extra (`uv sync --extra redis`) and Redis ≥ 7.
"""

from __future__ import annotations

import math
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import cast

from pydantic import BaseModel
from redis.asyncio import Redis

from app.api.ratelimit import too_many
from app.schemas.events import TERMINAL_EVENTS, AuditEventAdapter

# XREAD reply with decode_responses=True: [(stream, [(entry_id, {field: value})])]
_XReadReply = list[tuple[str, list[tuple[str, dict[str, str]]]]]


@asynccontextmanager
async def open_redis(url: str) -> AsyncIterator[Redis]:
    # No socket_timeout: XREAD BLOCK legitimately waits longer than any sane read timeout.
    client = Redis.from_url(
        url, decode_responses=True, socket_connect_timeout=5, health_check_interval=30
    )
    try:
        await client.ping()  # fail fast at startup, not on the first request
        yield client
    finally:
        await client.aclose()


class RedisEventLog:
    """One stream per audit, `hisaab:events:{audit_id}`.

    Entries are added with the id `0-*`: Redis keeps the millisecond part at 0 and auto-increments
    the sequence, so entry ids are exactly 0-1, 0-2, 0-3… That sequence *is* the SSE event id —
    atomic and gapless without Lua or a separate counter — and `Last-Event-ID: n` maps directly to
    `XREAD … STREAMS key 0-n`. Streams expire with the audit TTL.
    """

    def __init__(
        self,
        redis: Redis,
        *,
        ttl_s: int,
        max_events_per_audit: int = 5000,
        block_ms: int = 15_000,
        prefix: str = "hisaab:events:",
    ) -> None:
        self.r = redis
        self.ttl_s = ttl_s
        self.max_events = max_events_per_audit
        self.block_ms = block_ms
        self.prefix = prefix

    def _key(self, audit_id: str) -> str:
        return f"{self.prefix}{audit_id}"

    async def publish(self, audit_id: str, event: BaseModel) -> int:
        key = self._key(audit_id)
        async with self.r.pipeline(transaction=True) as pipe:
            pipe.xadd(key, {"e": event.model_dump_json()}, id="0-*", maxlen=self.max_events)
            pipe.expire(key, self.ttl_s)
            entry_id, _ = await pipe.execute()
        return int(str(entry_id).rpartition("-")[2])

    async def subscribe(
        self, audit_id: str, after: int = 0
    ) -> AsyncIterator[tuple[int, BaseModel]]:
        key, last = self._key(audit_id), f"0-{max(0, after)}"
        while True:
            # BLOCK returns as soon as anything newer than `last` exists; on timeout we loop, so a
            # disconnected SSE client cancels us within one block period at most.
            resp = cast(
                _XReadReply | None,
                await self.r.xread({key: last}, count=100, block=self.block_ms),
            )
            for _stream, entries in resp or ():
                for entry_id, fields in entries:
                    last = entry_id
                    event = AuditEventAdapter.validate_json(fields["e"])
                    yield int(entry_id.rpartition("-")[2]), event
                    if event.type in TERMINAL_EVENTS:
                        return

    async def forget(self, audit_id: str) -> None:
        await self.r.delete(self._key(audit_id))


class RedisCache:
    def __init__(self, redis: Redis, *, ttl_s: int, prefix: str = "hisaab:cache:") -> None:
        self.r = redis
        self.ttl_s = ttl_s
        self.prefix = prefix

    async def get(self, key: str) -> str | None:
        return cast(str | None, await self.r.get(self.prefix + key))

    async def set(self, key: str, value: str) -> None:
        await self.r.set(self.prefix + key, value, ex=self.ttl_s)


class RedisRateLimiter:
    """Sliding-window log in a sorted set per client (score = timestamp), shared by all instances.
    One MULTI/EXEC round trip per check: trim the window, add this hit, count, read the oldest."""

    def __init__(
        self,
        redis: Redis,
        per_minute: int,
        *,
        window_s: float = 60.0,
        prefix: str = "hisaab:rate:",
    ) -> None:
        self.r = redis
        self.limit = per_minute
        self.window_s = window_s
        self.prefix = prefix

    async def check(self, key: str) -> None:
        k, now = self.prefix + key, time.time()
        member = f"{now:.6f}:{uuid.uuid4().hex[:8]}"
        async with self.r.pipeline(transaction=True) as pipe:
            pipe.zremrangebyscore(k, 0, now - self.window_s)
            pipe.zadd(k, {member: now})
            pipe.zcard(k)
            pipe.zrange(k, 0, 0, withscores=True)
            pipe.expire(k, math.ceil(self.window_s))
            _, _, count, oldest, _ = await pipe.execute()
        if count > self.limit:
            await self.r.zrem(k, member)  # a rejected attempt doesn't consume the window
            raise too_many(oldest[0][1] + self.window_s - now)


async def ping(redis: Redis) -> None:
    await redis.ping()
