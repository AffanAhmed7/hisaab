"""Deterministic tariff engine (ADR 0001, ADR 0002).

- Exact Decimal arithmetic, rounded half-up to the paisa.
- Never guesses: a missing rate yields `unverified=True` and `amount=None`.
- The registry is validated at load time (no overlapping versions), and lookups are O(log n).
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import yaml

from app.core.money import ZERO, to_money
from app.tariffs.models import Category, TariffVersion

DATA_DIR = Path(__file__).parent / "data"
_ONE_DAY = timedelta(days=1)


@dataclass(frozen=True, slots=True)
class SlabCharge:
    units: int
    rate: Decimal | None
    amount: Decimal | None


@dataclass(frozen=True, slots=True)
class EnergyCharge:
    tariff: str
    category: str
    units: int
    amount: Decimal | None
    unverified: bool
    breakdown: tuple[SlabCharge, ...] = field(default_factory=tuple)


def _slab_index(cat: Category, units: int) -> int:
    for i, s in enumerate(cat.slabs):
        if s.upto is None or units <= s.upto:
            return i
    raise ValueError(f"{units} units exceed every slab and no open slab is defined")


def _charge(units: int, rate: Decimal | None) -> SlabCharge:
    return SlabCharge(units, rate, None if rate is None else to_money(units * rate))


def energy_charge(version: TariffVersion, category: str, units: int) -> EnergyCharge:
    if units < 0:
        raise ValueError("units must be non-negative")
    try:
        cat = version.categories[category]
    except KeyError:
        raise KeyError(f"category '{category}' not in tariff '{version.name}'") from None

    breakdown: tuple[SlabCharge, ...]
    if cat.method == "single_slab":
        breakdown = (_charge(units, cat.slabs[_slab_index(cat, units)].rate),)
    else:  # telescopic: each slab charges only the units that fall inside it
        parts, lower = [], 0
        for slab in cat.slabs:
            if units <= lower:
                break
            upper = units if slab.upto is None else min(units, slab.upto)
            parts.append(_charge(upper - lower, slab.rate))
            lower = upper
        breakdown = tuple(parts)

    unverified = any(b.amount is None for b in breakdown)
    total = None if unverified else sum((b.amount for b in breakdown if b.amount), ZERO)
    return EnergyCharge(version.name, category, units, total, unverified, breakdown)


class TariffRegistry:
    def __init__(self, versions: list[TariffVersion]) -> None:
        self.versions = sorted(versions, key=lambda v: v.effective_from)
        self._starts = [v.effective_from for v in self.versions]
        for prev, nxt in zip(self.versions, self.versions[1:], strict=False):
            if prev.effective_to is None or prev.effective_to >= nxt.effective_from:
                raise ValueError(
                    f"tariff versions overlap: '{prev.name}' must end before '{nxt.name}' starts"
                )

    @classmethod
    def from_dir(cls, path: Path = DATA_DIR) -> TariffRegistry:
        return cls(
            [
                TariffVersion.model_validate(yaml.safe_load(p.read_text(encoding="utf-8")))
                for p in sorted(path.glob("*.yaml"))
            ]
        )

    def for_date(self, d: date) -> TariffVersion:
        i = bisect.bisect_right(self._starts, d) - 1
        if i < 0 or not self.versions[i].covers(d):
            raise LookupError(f"no tariff version covers {d.isoformat()}")
        return self.versions[i]

    def split_period(self, start: date, end: date) -> list[tuple[TariffVersion, int]]:
        """Days of the reading period (start, end] falling under each version (interval math)."""
        if end <= start:
            raise ValueError("period end must be after start")
        first, out, covered = start + _ONE_DAY, [], 0
        for v in self.versions:
            lo = max(first, v.effective_from)
            hi = min(end, v.effective_to or end)
            if hi >= lo:
                days = (hi - lo).days + 1
                out.append((v, days))
                covered += days
        if covered != (end - start).days:
            raise LookupError(f"tariff data does not cover the whole period {start}..{end}")
        return out

    def charge_for_period(
        self, category: str, units: int, start: date, end: date
    ) -> list[EnergyCharge]:
        """Price a reading period, apportioning money by the share of days under each version.

        Slab placement uses the *total* units (bills are slabbed on the period's consumption).
        Shares are exact fractions so the parts always sum to the whole.
        """
        parts = self.split_period(start, end)
        total_days = sum(days for _, days in parts)
        results: list[EnergyCharge] = []
        for version, days in parts:
            full = energy_charge(version, category, units)
            share = Fraction(days, total_days)
            amount = None
            if full.amount is not None:
                amount = to_money(full.amount * share.numerator / share.denominator)
            results.append(
                EnergyCharge(
                    version.name,
                    category,
                    round(units * share),
                    amount,
                    full.unverified,
                    full.breakdown,
                )
            )
        return results
