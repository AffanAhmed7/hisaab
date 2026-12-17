"""Read-only tools for tool-calling LLMs (the 'Ask about my bill' agent, Phase 1.1).

They wrap the deterministic engine so the model can *ask* for numbers but never invent them.
"""

from __future__ import annotations

from datetime import date
from functools import cache
from typing import Any

from langchain_core.tools import tool

from app.rules import RuleContext, run_all_checks
from app.schemas.bill import Bill
from app.tariffs import TariffRegistry


@cache
def _registry() -> TariffRegistry:
    return TariffRegistry.from_dir()


@tool
def compute_energy_charge(
    category: str, units: int, period_start: str, period_end: str
) -> dict[str, Any]:
    """Compute the energy charge (PKR) for a domestic category over a reading period.

    category: 'domestic_protected' or 'domestic_unprotected'. Dates: YYYY-MM-DD.
    Returns per-tariff parts; `unverified=true` means the rate is not yet verified.
    """
    parts = _registry().charge_for_period(
        category, units, date.fromisoformat(period_start), date.fromisoformat(period_end)
    )
    return {
        "parts": [
            {
                "tariff": p.tariff,
                "units": p.units,
                "amount": None if p.amount is None else float(p.amount),
                "unverified": p.unverified,
            }
            for p in parts
        ]
    }


@tool
def audit_bill(bill_json: dict[str, Any]) -> list[dict[str, Any]]:
    """Run every deterministic bill check on a structured bill and return the findings."""
    bill = Bill.model_validate(bill_json)
    findings = run_all_checks(bill, RuleContext(tariffs=_registry()))
    return [f.model_dump(mode="json") for f in findings]


TOOLS = [compute_energy_charge, audit_bill]
