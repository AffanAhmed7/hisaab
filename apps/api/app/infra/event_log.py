"""Replayable, per-audit event log.

Every event gets a monotonically increasing id. SSE clients subscribe "after" an id, so a
dropped connection resumes via the standard `Last-Event-ID` header with nothing lost or
duplicated, and any number of tabs can watch the same audit. The pipeline never depends on
a client being connected.

Adapters: `InMemoryEventLog` (single process) and `RedisEventLog` (`app/infra/redis.py`,
Redis Streams) for multi-instance deployments.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from functools import partial
from typing import Protocol

from pydantic import BaseModel

from app.schemas.events import TERMINAL_EVENTS


class EventLog(Protocol):
    async def publish(self, audit_id: str, event: BaseModel) -> int: ...
    def subscribe(self, audit_id: str, after: int = 0) -> AsyncIterator[tuple[int, BaseModel]]: ...
    async def forget(self, audit_id: str) -> None: ...


@dataclass
class _Stream:
    events: list[BaseModel] = field(default_factory=list)
    cond: asyncio.Condition = field(default_factory=asyncio.Condition)
    finished: bool = False
    touched: float = field(default_factory=time.monotonic)


def _has_more(s: _Stream, idx: int) -> bool:
    return len(s.events) > idx or s.finished


class InMemoryEventLog:
    def __init__(self, max_events_per_audit: int = 5000) -> None:
        self._streams: dict[str, _Stream] = {}
        self.max_events = max_events_per_audit

    def _stream(self, audit_id: str) -> _Stream:
        return self._streams.setdefault(audit_id, _Stream())

    async def publish(self, audit_id: str, event: BaseModel) -> int:
        s = self._stream(audit_id)
        async with s.cond:
            if len(s.events) >= self.max_events:
                raise OverflowError(f"event log full for audit {audit_id}")
            s.events.append(event)
            s.touched = time.monotonic()
            if getattr(event, "type", None) in TERMINAL_EVENTS:
                s.finished = True
            s.cond.notify_all()
            return len(s.events)  # 1-based id

    async def subscribe(
        self, audit_id: str, after: int = 0
    ) -> AsyncIterator[tuple[int, BaseModel]]:
        s = self._stream(audit_id)
        idx = max(0, after)
        while True:
            async with s.cond:
                await s.cond.wait_for(partial(_has_more, s, idx))
                batch = s.events[idx:]
                finished = s.finished
            for offset, ev in enumerate(batch, start=idx + 1):
                yield offset, ev
            idx += len(batch)
            if finished and idx >= len(s.events):
                return

    async def forget(self, audit_id: str) -> None:
        self._streams.pop(audit_id, None)
