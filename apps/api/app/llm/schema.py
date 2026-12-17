"""The LLM's output contract, deliberately separate from the domain model (ADR 0003).

Why a separate DTO:
- Providers' function-calling schema parsers (notably Gemini) handle a subset of JSON Schema:
  no `$ref`, limited `anyOf`, poor support for free-form maps. This model is flat and simple.
- The model must never output PII (reference number) or derived values (billing days).
- Floats are fine at the LLM boundary; conversion to exact Decimals happens in `to_bill`.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from pydantic import BaseModel, Field

from app.schemas.bill import Bill, ChargeCode, Disco, LineItem, MonthlyUsage


class ExtractedCharge(BaseModel):
    code: ChargeCode
    label: str = Field(description="Label exactly as printed")
    amount: float = Field(description="PKR, negative for credits")


class ExtractedUsage(BaseModel):
    month: str = Field(description="YYYY-MM")
    units: int


class FieldDoubt(BaseModel):
    field: str = Field(description="Name of a field you are unsure about")
    confidence: float = Field(ge=0, le=100)


class BillExtraction(BaseModel):
    disco: Disco
    tariff_code: str = Field(description="Tariff category as printed, e.g. 'A-1a(01)'")
    is_protected: bool | None = Field(default=None, description="Bill shows protected rates")
    sanctioned_load_kw: float | None = None
    meter_multiplier: float = 1.0
    reading_date_previous: date
    reading_date_present: date
    issue_date: date | None = None
    due_date: date | None = None
    previous_reading: int
    present_reading: int
    units_billed: int
    charges: list[ExtractedCharge] = Field(default_factory=list)
    total_current: float | None = Field(default=None, description="Excluding arrears")
    total_payable: float
    history: list[ExtractedUsage] = Field(default_factory=list, description="Oldest first")
    doubts: list[FieldDoubt] = Field(default_factory=list)

    def to_bill(self, *, reference_number: str | None = None) -> Bill:
        data = self.model_dump(exclude={"charges", "history", "doubts"})
        return Bill(
            **data,
            reference_number=reference_number,
            charges=[LineItem(code=c.code, label=c.label, amount=c.amount) for c in self.charges],
            history=[MonthlyUsage(month=h.month, units=h.units) for h in self.history],
            field_confidence={d.field: d.confidence for d in self.doubts},
        )


def provider_safe_schema(model: type[BaseModel]) -> dict[str, Any]:
    """JSON Schema with `$ref`s inlined and titles dropped, for strict tool-schema parsers."""
    schema = model.model_json_schema()
    defs = schema.pop("$defs", {})

    def resolve(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return resolve(defs[node["$ref"].rsplit("/", 1)[-1]])
            return {k: resolve(v) for k, v in node.items() if k != "title"}
        if isinstance(node, list):
            return [resolve(v) for v in node]
        return node

    return resolve(schema)
