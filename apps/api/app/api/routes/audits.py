"""Audit endpoints.

POST   /api/audits               upload (or sample) → audit starts immediately in the background
GET    /api/audits/{id}/events   SSE: replay + live tail; resumable with Last-Event-ID
POST   /api/audits/{id}/resume   human-in-the-loop corrections
GET    /api/audits/{id}          current state snapshot
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, Header, Query, Request, UploadFile
from pydantic import BaseModel, Field, field_validator
from sse_starlette import EventSourceResponse, ServerSentEvent

from app.agents.runner import build_summary
from app.api.deps import ContainerDep, client_key
from app.core.errors import NotFound, PayloadTooLarge, UnsupportedMedia
from app.infra.audits import AuditStatus, new_audit_id
from app.ocr.images import InvalidImage, normalize_upload
from app.schemas.bill import CORRECTABLE_FIELDS, Disco
from app.schemas.events import AuditSummary

router = APIRouter(prefix="/api/audits", tags=["audits"])

Language = Annotated[str, Field(pattern=r"^(English|Urdu)$")]
CorrectionValue = int | float | str | bool | None


class CreatedAudit(BaseModel):
    audit_id: str
    status: AuditStatus
    events_url: str


class ResumeBody(BaseModel):
    corrections: dict[str, CorrectionValue] = Field(default_factory=dict)

    @field_validator("corrections")
    @classmethod
    def _only_correctable(cls, v: dict[str, CorrectionValue]) -> dict[str, CorrectionValue]:
        if unknown := set(v) - CORRECTABLE_FIELDS:
            raise ValueError(f"fields cannot be corrected: {sorted(unknown)}")
        return v


class AuditSnapshot(BaseModel):
    audit_id: str
    status: AuditStatus
    bill: dict[str, Any] | None = None
    findings: list[dict[str, Any]] = Field(default_factory=list)
    explanation: str | None = None
    summary: AuditSummary | None = None


async def _read_limited(upload: UploadFile, limit: int) -> bytes:
    data = await upload.read(limit + 1)  # never buffer more than limit + 1 bytes
    if len(data) > limit:
        raise PayloadTooLarge(f"file too large (max {limit // (1024 * 1024)} MB)")
    return data


@router.post("", response_model=CreatedAudit, status_code=201)
async def create_audit(
    request: Request,
    c: ContainerDep,
    bill: Annotated[UploadFile | None, File(description="Photo of the bill")] = None,
    language: Annotated[Language, Form()] = "English",
    disco: Annotated[Disco | None, Form()] = None,
) -> CreatedAudit:
    await c.limiter.check(client_key(request))
    audit_id = new_audit_id()
    image_key = None
    if bill is not None:
        raw = await _read_limited(bill, c.settings.max_upload_bytes)
        try:
            clean = await asyncio.to_thread(
                normalize_upload,
                raw,
                max_megapixels=c.settings.max_image_megapixels,
                max_edge=c.settings.stored_image_max_edge,
            )
        except InvalidImage as e:
            raise UnsupportedMedia(str(e)) from e
        image_key = f"{audit_id}/upload.jpg"
        await c.blobs.put(image_key, clean)  # original (with EXIF/GPS) is never stored
    rec = await c.audits.create(
        audit_id=audit_id,
        language=language,
        disco_hint=disco.value if disco else None,
        image_key=image_key,
    )
    await c.runner.start(rec)
    return CreatedAudit(
        audit_id=rec.id, status=AuditStatus.RUNNING, events_url=f"/api/audits/{rec.id}/events"
    )


@router.get(
    "/{audit_id}/events",
    response_class=EventSourceResponse,
    responses={
        200: {
            "description": "SSE stream of AuditEvent (see components.schemas)",
            "content": {"text/event-stream": {}},
        }
    },
)
async def audit_events(
    audit_id: str,
    c: ContainerDep,
    last_event_id: Annotated[int | None, Header(alias="Last-Event-ID")] = None,
    after: Annotated[int | None, Query(ge=0, description="Fallback for Last-Event-ID")] = None,
) -> EventSourceResponse:
    if await c.audits.get(audit_id) is None:
        raise NotFound("audit not found")
    start = last_event_id if last_event_id is not None else (after or 0)

    async def stream() -> AsyncIterator[ServerSentEvent]:
        first = True
        async for seq, event in c.events.subscribe(audit_id, after=start):
            yield ServerSentEvent(
                data=event.model_dump_json(),
                event=event.type,  # type: ignore[attr-defined]
                id=str(seq),
                retry=3000 if first else None,
            )
            first = False

    return EventSourceResponse(
        stream(),
        ping=15,
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},  # no proxy buffering
    )


@router.post("/{audit_id}/resume", status_code=202, response_model=CreatedAudit)
async def resume_audit(audit_id: str, body: ResumeBody, c: ContainerDep) -> CreatedAudit:
    await c.runner.resume(audit_id, body.corrections)
    return CreatedAudit(
        audit_id=audit_id, status=AuditStatus.RUNNING, events_url=f"/api/audits/{audit_id}/events"
    )


@router.get("/{audit_id}", response_model=AuditSnapshot)
async def get_audit(audit_id: str, c: ContainerDep) -> AuditSnapshot:
    rec = await c.audits.get(audit_id)
    if rec is None:
        raise NotFound("audit not found")
    values = (await c.graph.aget_state(c.runner.config(audit_id))).values or {}
    return AuditSnapshot(
        audit_id=audit_id,
        status=rec.status,
        bill=values.get("bill"),
        findings=values.get("findings", []),
        explanation=values.get("explanation"),
        summary=build_summary(values) if rec.status is AuditStatus.DONE else None,
    )
