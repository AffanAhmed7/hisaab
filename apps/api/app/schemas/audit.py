from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.core.money import Money

_WIRE = ConfigDict(json_schema_serialization_defaults_required=True)


class Severity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    HIGH = "high"


class Citation(BaseModel):
    model_config = _WIRE

    source: str = Field(description="e.g. 'NEPRA Consumer Service Manual'")
    ref: str = Field(description="Clause, notification or decision id")
    url: str | None = None


class Finding(BaseModel):
    model_config = _WIRE

    code: str
    severity: Severity
    title: str
    detail: str
    evidence: dict[str, Any] = Field(default_factory=dict)
    estimated_overcharge_pkr: Money | None = None
    citations: list[Citation] = Field(default_factory=list)
    confidence: float = Field(default=1.0, ge=0, le=1)

    @property
    def actionable(self) -> bool:
        return self.severity != Severity.INFO
