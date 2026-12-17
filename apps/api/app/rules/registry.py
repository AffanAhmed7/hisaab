"""Rule registry: each check registers itself with metadata, so the catalogue (API, docs, UI)
is generated from code and a failing rule can't take the whole audit down."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from app.schemas.audit import Finding
from app.schemas.bill import Bill
from app.tariffs.engine import TariffRegistry

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RuleContext:
    tariffs: TariffRegistry | None = None
    protected_threshold_units: int = 200
    protected_lookback_months: int = 6
    max_billing_days: int = 30
    estimated_reading_run: int = 3
    money_tolerance_pkr: Decimal = Decimal("1.00")


RuleFn = Callable[[Bill, RuleContext], list[Finding]]


@dataclass(frozen=True, slots=True)
class Rule:
    code: str
    summary: str
    fn: RuleFn


RULES: dict[str, Rule] = {}


def rule(code: str, summary: str) -> Callable[[RuleFn], RuleFn]:
    def register(fn: RuleFn) -> RuleFn:
        if code in RULES:
            raise ValueError(f"duplicate rule code {code}")
        RULES[code] = Rule(code, summary, fn)
        return fn

    return register


def run_all_checks(bill: Bill, ctx: RuleContext) -> list[Finding]:
    findings: list[Finding] = []
    for r in RULES.values():
        try:
            findings.extend(r.fn(bill, ctx))
        except Exception:  # isolate: one buggy rule must not sink the audit
            log.exception("rule failed", extra={"rule": r.code})
    return findings


def catalogue() -> list[dict[str, str]]:
    return [{"code": r.code, "summary": r.summary} for r in RULES.values()]
