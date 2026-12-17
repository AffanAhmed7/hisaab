"""Bill layout templates: page-relative zones per DISCO.

Zones are fractions of the page width and height, so they survive any scan resolution.
The LESCO numbers below are PLACEHOLDERS: calibrate them in Phase 1 against real
bills, using `evals/tools/calibrate_zones.py` (to be written).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

ZoneKind = Literal["int", "date", "money", "text", "table"]


@dataclass(frozen=True)
class Zone:
    name: str
    x: float
    y: float
    w: float
    h: float
    kind: ZoneKind
    psm: int = 7  # tesseract page segmentation: 7 = single line
    whitelist: str | None = None
    pii: bool = False  # never sent to an LLM


@dataclass
class BillTemplate:
    disco: str
    version: str
    calibrated: bool
    zones: list[Zone] = field(default_factory=list)


DIGITS = "0123456789"

LESCO_2025 = BillTemplate(
    disco="LESCO",
    version="2025-placeholder",
    calibrated=False,
    zones=[
        Zone("reference_number", 0.05, 0.10, 0.30, 0.03, "text", whitelist=DIGITS + " "),
        Zone("consumer_name", 0.05, 0.16, 0.40, 0.03, "text", pii=True),
        Zone("address", 0.05, 0.19, 0.40, 0.06, "text", psm=6, pii=True),
        Zone("tariff_code", 0.55, 0.10, 0.15, 0.03, "text"),
        Zone("reading_date_previous", 0.55, 0.16, 0.15, 0.03, "date"),
        Zone("reading_date_present", 0.72, 0.16, 0.15, 0.03, "date"),
        Zone("previous_reading", 0.05, 0.40, 0.15, 0.03, "int", whitelist=DIGITS),
        Zone("present_reading", 0.22, 0.40, 0.15, 0.03, "int", whitelist=DIGITS),
        Zone("units_billed", 0.55, 0.40, 0.12, 0.03, "int", whitelist=DIGITS),
        Zone("charges", 0.50, 0.45, 0.45, 0.30, "table", psm=6),
        Zone("history", 0.05, 0.45, 0.40, 0.30, "table", psm=6),
        Zone("total_payable", 0.70, 0.80, 0.25, 0.04, "money", whitelist=DIGITS + ".,"),
    ],
)

REGISTRY: dict[str, BillTemplate] = {"LESCO": LESCO_2025}


def get_template(disco: str) -> BillTemplate | None:
    return REGISTRY.get(disco.upper())
