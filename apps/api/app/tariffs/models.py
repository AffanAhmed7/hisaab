from datetime import date
from decimal import Decimal
from itertools import pairwise
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class Slab(BaseModel):
    upto: int | None = Field(description="Inclusive upper bound in units; null = open-ended")
    rate: Decimal | None = Field(description="PKR per unit; null = not yet verified")
    verified: bool = False
    source: str | None = None


class Category(BaseModel):
    method: Literal["telescopic", "single_slab"]
    slabs: list[Slab] = Field(min_length=1)
    fixed_charge_pkr: Decimal | None = None
    method_verified: bool = False

    @model_validator(mode="after")
    def _ordered(self) -> "Category":
        bounds = [s.upto for s in self.slabs]
        if any(b is None for b in bounds[:-1]):
            raise ValueError("only the last slab may be open-ended")
        finite = [b for b in bounds if b is not None]
        if any(a >= b for a, b in pairwise(finite)):
            raise ValueError("slab bounds must be strictly increasing")
        return self


class TariffVersion(BaseModel):
    name: str
    effective_from: date
    effective_to: date | None = None
    source_url: str
    verified: Literal["full", "partial", "none"] = "none"
    notes: str | None = None
    categories: dict[str, Category]

    @model_validator(mode="after")
    def _range(self) -> "TariffVersion":
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValueError(f"{self.name}: effective_to is before effective_from")
        return self

    def covers(self, d: date) -> bool:
        return self.effective_from <= d and (self.effective_to is None or d <= self.effective_to)
