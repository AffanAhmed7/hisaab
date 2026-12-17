"""Deterministic bill checks. Pure functions: Bill + RuleContext -> Findings with evidence.

Also exposed to tool-calling LLMs as read-only tools (app/agents/tools.py).
"""

from __future__ import annotations

from itertools import pairwise

from app.core.money import to_money
from app.rules.registry import RuleContext, rule
from app.schemas.audit import Citation, Finding, Severity
from app.schemas.bill import Bill, ChargeCode

CSM = "NEPRA Consumer Service Manual"
CSM_URL = "https://iesco.com.pk/storage/CSM.pdf"
CSM_READING = Citation(source=CSM, ref="Meter reading (clause 6.1)", url=CSM_URL)
INQUIRY = Citation(
    source="NEPRA Excessive Billing Inquiry Report (2023)",
    ref="Findings on billing cycles > 30 days",
    url="https://nepra.org.pk/publications/NEPRA%20Excessive%20Billing%20Inquiry%20Report.pdf",
)


def validate_bill(bill: Bill, min_confidence: float = 70.0) -> list[str]:
    """Internal-consistency problems a human should confirm before the audit runs."""
    issues: list[str] = []
    if bill.metered_units != bill.units_billed:
        issues.append(
            f"Units billed ({bill.units_billed}) don't match the readings: "
            f"{bill.present_reading} − {bill.previous_reading} = {bill.metered_units}"
        )
    if bill.billing_days <= 0:
        issues.append("The present reading date isn't after the previous reading date")
    issues.extend(
        f"We read {name.replace('_', ' ')} with only {conf:.0f}% confidence"
        for name, conf in bill.field_confidence.items()
        if conf < min_confidence
    )
    return issues


@rule("READING_ARITHMETIC", "Units billed match (present − previous) × multiplier")
def check_reading_arithmetic(bill: Bill, ctx: RuleContext) -> list[Finding]:
    expected = bill.metered_units
    if expected == bill.units_billed:
        return []
    return [
        Finding(
            code="READING_ARITHMETIC",
            severity=Severity.HIGH if bill.units_billed > expected else Severity.INFO,
            title="Billed units don't match the meter readings",
            detail=f"Readings imply {expected} units but {bill.units_billed} were billed.",
            evidence={"expected_units": expected, "billed_units": bill.units_billed},
            citations=[CSM_READING],
        )
    ]


@rule("LINE_ITEM_TOTAL", "Current charges add up to the printed total")
def check_line_item_total(bill: Bill, ctx: RuleContext) -> list[Finding]:
    if bill.total_current is None or not bill.charges:
        return []
    s = bill.current_charges_total()
    if abs(s - bill.total_current) <= ctx.money_tolerance_pkr:
        return []
    return [
        Finding(
            code="LINE_ITEM_TOTAL",
            severity=Severity.WARNING,
            title="Charges don't add up to the printed total",
            detail=f"Line items sum to Rs {s:,.2f}; bill prints Rs {bill.total_current:,.2f}.",
            evidence={"sum_of_items": float(s), "printed_total": float(bill.total_current)},
        )
    ]


@rule("BILLING_CYCLE_LONG", "Reading interval longer than the allowed cycle (and slab push)")
def check_billing_cycle(bill: Bill, ctx: RuleContext) -> list[Finding]:
    days = bill.billing_days
    if days <= ctx.max_billing_days:
        return []
    prorated = round(bill.units_billed * ctx.max_billing_days / days)
    findings = [
        Finding(
            code="BILLING_CYCLE_LONG",
            severity=Severity.WARNING,
            title=f"Billing period was {days} days",
            detail=(
                f"The reading interval was {days} days instead of {ctx.max_billing_days}. "
                f"Pro-rated to {ctx.max_billing_days} days you used about {prorated} units."
            ),
            evidence={"billing_days": days, "units": bill.units_billed, "prorated_units": prorated},
            citations=[INQUIRY, Citation(source=CSM, ref="Meter reading schedule", url=CSM_URL)],
        )
    ]
    t = ctx.protected_threshold_units
    if prorated <= t < bill.units_billed:
        findings.append(
            Finding(
                code="SLAB_PUSH",
                severity=Severity.HIGH,
                title=f"The long cycle pushed you over {t} units",
                detail=(
                    f"At a normal {ctx.max_billing_days}-day cycle you would have stayed at or "
                    f"under {t} units (about {prorated}), keeping protected rates."
                ),
                evidence={
                    "threshold": t,
                    "billed_units": bill.units_billed,
                    "prorated_units": prorated,
                },
                citations=[INQUIRY],
            )
        )
    return findings


@rule("PROTECTED_STATUS", "Non-protected rates charged despite qualifying usage history")
def check_protected_status(bill: Bill, ctx: RuleContext) -> list[Finding]:
    if bill.is_protected is not False:
        return []
    t, n = ctx.protected_threshold_units, ctx.protected_lookback_months
    window = bill.history[-n:]
    if len(window) < n or bill.units_billed > t or any(m.units > t for m in window):
        return []
    return [
        Finding(
            code="PROTECTED_STATUS",
            severity=Severity.HIGH,
            title="Charged non-protected rates despite low usage",
            detail=(
                f"This month ({bill.units_billed} units) and the previous {n} months were all "
                f"≤ {t} units, yet the bill is not on protected rates."
            ),
            evidence={"window": [m.model_dump() for m in window], "threshold": t},
            confidence=0.8,  # the eligibility rule changes often; see config
        )
    ]


@rule("ESTIMATED_READING", "Identical consumption for several consecutive months")
def check_estimated_readings(bill: Bill, ctx: RuleContext) -> list[Finding]:
    series = [m.units for m in bill.history] + [bill.units_billed]
    run = best = 1
    for prev, cur in pairwise(series):
        run = run + 1 if prev == cur and cur > 0 else 1
        best = max(best, run)
    if best < ctx.estimated_reading_run:
        return []
    return [
        Finding(
            code="ESTIMATED_READING",
            severity=Severity.WARNING,
            title=f"Identical consumption for {best} months in a row",
            detail="Repeated identical units usually mean the meter was not actually read.",
            evidence={"run_length": best, "series": series},
            citations=[CSM_READING],
            confidence=0.7,
        )
    ]


@rule("ENERGY_CHARGE", "Energy charge matches the tariff in force for the reading period")
def check_energy_charge(bill: Bill, ctx: RuleContext) -> list[Finding]:
    billed = bill.charge(ChargeCode.ENERGY)
    if ctx.tariffs is None or bill.is_protected is None or not billed:
        return []
    category = "domestic_protected" if bill.is_protected else "domestic_unprotected"
    try:
        parts = ctx.tariffs.charge_for_period(
            category, bill.units_billed, bill.reading_date_previous, bill.reading_date_present
        )
    except (LookupError, KeyError, ValueError):
        return []
    tariffs = [p.tariff for p in parts]
    if any(p.unverified for p in parts):
        return [
            Finding(
                code="ENERGY_CHARGE_UNVERIFIED",
                severity=Severity.INFO,
                title="Energy charge not checked",
                detail="The tariff rate for this slab hasn't been verified yet, so Hisaab won't guess.",
                evidence={"tariffs": tariffs, "units": bill.units_billed},
            )
        ]
    expected = to_money(sum(p.amount for p in parts if p.amount is not None))
    diff = billed - expected
    if abs(diff) <= ctx.money_tolerance_pkr:
        return []
    return [
        Finding(
            code="ENERGY_CHARGE_MISMATCH",
            severity=Severity.HIGH if diff > 0 else Severity.INFO,
            title="Energy charge differs from the tariff",
            detail=f"Tariff gives Rs {expected:,.2f}; bill charges Rs {billed:,.2f}.",
            evidence={"expected": float(expected), "billed": float(billed), "tariffs": tariffs},
            estimated_overcharge_pkr=diff if diff > 0 else None,
        )
    ]
