"""Typed SSE event contract. These models are exported into the OpenAPI document so the
frontend's TypeScript types are generated from them (no hand-maintained duplicates)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from app.schemas.audit import Finding


class WireModel(BaseModel):
    """Fields with defaults are always present on the wire, so mark them required in the
    serialization schema: generated TS gets `type: "progress"`, not `type?: ...`."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


StepId = Literal["preprocess", "ocr", "extract", "validate", "audit", "explain"]


class ProgressEvent(WireModel):
    type: Literal["progress"] = "progress"
    node: StepId
    message: str


class FindingEvent(WireModel):
    type: Literal["finding"] = "finding"
    finding: Finding


class TokenEvent(WireModel):
    type: Literal["token"] = "token"
    text: str


class InterruptEvent(WireModel):
    type: Literal["interrupt"] = "interrupt"
    issues: list[str]
    fields: dict[str, Any]


class AuditSummary(WireModel):
    findings: int
    issues: int
    estimated_overcharge_pkr: float | None
    explanation_verified: bool = True
    unsupported_numbers: list[str] = Field(default_factory=list)
    llm_cost_usd: float | None = None


class DoneEvent(WireModel):
    type: Literal["done"] = "done"
    summary: AuditSummary


class ErrorEvent(WireModel):
    type: Literal["error"] = "error"
    code: str
    message: str


AuditEvent = Annotated[
    ProgressEvent | FindingEvent | TokenEvent | InterruptEvent | DoneEvent | ErrorEvent,
    Field(discriminator="type"),
]
AuditEventAdapter: TypeAdapter[AuditEvent] = TypeAdapter(AuditEvent)

TERMINAL_EVENTS = frozenset({"done", "error"})
