"""Domain model of a Pakistani electricity bill.

This is NOT the LLM's output schema: see app/llm/schema.py (BillExtraction), which is a
flat, provider-friendly DTO converted into this model. Money fields are exact Decimals.
"""

from datetime import date
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, Field, model_validator

from app.core.money import ZERO, Money


class Disco(StrEnum):
    LESCO = "LESCO"
    MEPCO = "MEPCO"
    IESCO = "IESCO"
    FESCO = "FESCO"
    GEPCO = "GEPCO"
    PESCO = "PESCO"
    HESCO = "HESCO"
    SEPCO = "SEPCO"
    QESCO = "QESCO"
    TESCO = "TESCO"
    KE = "KE"


class ChargeCode(StrEnum):
    ENERGY = "energy"
    FIXED = "fixed"
    FPA = "fpa"  # fuel price adjustment
    QTA = "qta"  # quarterly tariff adjustment
    ELECTRICITY_DUTY = "electricity_duty"
    GST = "gst"
    INCOME_TAX = "income_tax"
    EXTRA_TAX = "extra_tax"
    FURTHER_TAX = "further_tax"
    TV_FEE = "tv_fee"
    DETECTION = "detection"
    ARREARS = "arrears"
    DEFERRED = "deferred"
    OTHER = "other"


NON_CURRENT_CHARGES = frozenset({ChargeCode.ARREARS, ChargeCode.DEFERRED})

# Fields a user may correct during human review (the interrupt step).
CORRECTABLE_FIELDS = frozenset(
    {
        "previous_reading",
        "present_reading",
        "units_billed",
        "total_payable",
        "tariff_code",
        "reading_date_previous",
        "reading_date_present",
        "is_protected",
    }
)


class LineItem(BaseModel):
    code: ChargeCode
    label: str
    amount: Money


class MonthlyUsage(BaseModel):
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="YYYY-MM")
    units: int = Field(ge=0)


class Bill(BaseModel):
    disco: Disco
    reference_number: str | None = Field(default=None, description="Extracted locally; PII")
    tariff_code: str
    is_protected: bool | None = None
    sanctioned_load_kw: float | None = Field(default=None, ge=0)
    meter_multiplier: Decimal = Field(default=Decimal(1), gt=0)

    reading_date_previous: date
    reading_date_present: date
    issue_date: date | None = None
    due_date: date | None = None

    previous_reading: int = Field(ge=0)
    present_reading: int = Field(ge=0)
    units_billed: int = Field(ge=0)

    charges: list[LineItem] = Field(default_factory=list)
    total_current: Money | None = None
    total_payable: Money

    history: list[MonthlyUsage] = Field(default_factory=list, description="Oldest first")
    field_confidence: dict[str, float] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _history_sorted(self) -> "Bill":
        months = [m.month for m in self.history]
        if months != sorted(months):
            self.history.sort(key=lambda m: m.month)
        return self

    @property
    def billing_days(self) -> int:
        return (self.reading_date_present - self.reading_date_previous).days

    @property
    def metered_units(self) -> int:
        delta = (self.present_reading - self.previous_reading) * self.meter_multiplier
        return int(delta.to_integral_value())

    def charge(self, code: ChargeCode) -> Decimal:
        return sum((c.amount for c in self.charges if c.code == code), ZERO)

    def current_charges_total(self) -> Decimal:
        return sum((c.amount for c in self.charges if c.code not in NON_CURRENT_CHARGES), ZERO)
