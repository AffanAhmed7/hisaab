"""Audit records: status + metadata. The status column is the single source of truth for what may
happen next, so every change goes through `transition`, an atomic compare-and-set. That keeps two
resume requests from double-running an audit even when they reach different API instances.

Adapters: `InMemoryAuditRepository` (single process) and `PostgresAuditRepository`
(`app/infra/postgres.py`).
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Collection
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Protocol


class AuditStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING = "waiting_for_user"
    DONE = "done"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class AuditRecord:
    id: str
    language: str
    disco_hint: str | None
    image_key: str | None
    status: AuditStatus = AuditStatus.QUEUED
    created: float = field(default_factory=time.time)
    updated: float = field(default_factory=time.time)


class AuditRepository(Protocol):
    async def create(
        self,
        *,
        language: str,
        disco_hint: str | None,
        image_key: str | None,
        audit_id: str | None = None,
    ) -> AuditRecord: ...

    async def get(self, audit_id: str) -> AuditRecord | None: ...

    async def transition(
        self, audit_id: str, to: AuditStatus, *, expect: Collection[AuditStatus] | None = None
    ) -> bool:
        """Set `to` only if the current status is in `expect` (any status when None).
        Returns False if the audit doesn't exist or is in another status."""
        ...

    async def expired(self, ttl_s: float, *, limit: int = 500) -> list[str]:
        """Ids of audits not updated for `ttl_s` seconds, oldest first."""
        ...

    async def delete(self, audit_id: str) -> None: ...


def new_audit_id() -> str:
    return uuid.uuid4().hex  # 122 bits of randomness: unguessable capability URL until auth lands


class InMemoryAuditRepository:
    """Single-process adapter. Methods never await internally, so each call is atomic on the
    event loop: the compare-and-set in `transition` can't interleave with another."""

    def __init__(self) -> None:
        self._items: dict[str, AuditRecord] = {}

    async def create(
        self,
        *,
        language: str,
        disco_hint: str | None,
        image_key: str | None,
        audit_id: str | None = None,
    ) -> AuditRecord:
        rec = AuditRecord(
            id=audit_id or new_audit_id(),
            language=language,
            disco_hint=disco_hint,
            image_key=image_key,
        )
        self._items[rec.id] = rec
        return rec

    async def get(self, audit_id: str) -> AuditRecord | None:
        return self._items.get(audit_id)

    async def transition(
        self, audit_id: str, to: AuditStatus, *, expect: Collection[AuditStatus] | None = None
    ) -> bool:
        rec = self._items.get(audit_id)
        if rec is None or (expect is not None and rec.status not in expect):
            return False
        self._items[audit_id] = replace(rec, status=to, updated=time.time())
        return True

    async def expired(self, ttl_s: float, *, limit: int = 500) -> list[str]:
        cutoff = time.time() - ttl_s
        old = sorted(
            (r for r in self._items.values() if r.updated < cutoff), key=lambda r: r.updated
        )
        return [r.id for r in old[:limit]]

    async def delete(self, audit_id: str) -> None:
        self._items.pop(audit_id, None)
