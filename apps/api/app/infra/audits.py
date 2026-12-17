"""Audit records (status + metadata). In-memory now; a Postgres repository implements the same
protocol in Phase 2 (see docs/DESIGN.md §12)."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol


class AuditStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING = "waiting_for_user"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AuditRecord:
    id: str
    language: str
    disco_hint: str | None
    image_key: str | None
    status: AuditStatus = AuditStatus.QUEUED
    created: float = field(default_factory=time.time)
    updated: float = field(default_factory=time.time)


class AuditRepository(Protocol):
    def create(
        self,
        *,
        language: str,
        disco_hint: str | None,
        image_key: str | None,
        audit_id: str | None = None,
    ) -> AuditRecord: ...
    def get(self, audit_id: str) -> AuditRecord | None: ...
    def set_status(self, audit_id: str, status: AuditStatus) -> None: ...
    def expired(self, ttl_s: float) -> list[AuditRecord]: ...
    def delete(self, audit_id: str) -> None: ...


def new_audit_id() -> str:
    return uuid.uuid4().hex  # 122 bits of randomness: unguessable capability URL until auth lands


class InMemoryAuditRepository:
    def __init__(self) -> None:
        self._items: dict[str, AuditRecord] = {}

    def create(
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

    def get(self, audit_id: str) -> AuditRecord | None:
        return self._items.get(audit_id)

    def set_status(self, audit_id: str, status: AuditStatus) -> None:
        rec = self._items[audit_id]
        rec.status, rec.updated = status, time.time()

    def expired(self, ttl_s: float) -> list[AuditRecord]:
        cutoff = time.time() - ttl_s
        return [r for r in self._items.values() if r.updated < cutoff]

    def delete(self, audit_id: str) -> None:
        self._items.pop(audit_id, None)
