from datetime import date, timedelta
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.tariffs import TariffRegistry, TariffVersion, energy_charge


def test_single_slab_charges_all_units_at_containing_slab(registry):
    r = energy_charge(registry.for_date(date(2025, 3, 1)), "domestic_protected", 150)
    assert r.amount == Decimal("2250.00")
    assert not r.unverified


def test_telescopic_charges_progressively(registry):
    r = energy_charge(registry.for_date(date(2025, 3, 1)), "domestic_unprotected", 250)
    assert r.amount == Decimal(100 * 20 + 100 * 30 + 50 * 40)
    assert [b.units for b in r.breakdown] == [100, 100, 50]


def test_unverified_rate_is_never_guessed(registry):
    r = energy_charge(registry.for_date(date(2025, 8, 1)), "domestic_unprotected", 150)
    assert r.unverified and r.amount is None


def test_for_date_picks_version_in_force(registry):
    assert registry.for_date(date(2025, 6, 30)).name == "test-a"
    assert registry.for_date(date(2025, 7, 1)).name == "test-b"
    with pytest.raises(LookupError):
        registry.for_date(date(2024, 12, 31))


def test_period_spanning_two_versions_is_prorated_by_days(registry):
    # (2025-06-20, 2025-07-10]: 10 days under test-a + 10 days under test-b
    parts = registry.charge_for_period(
        "domestic_protected", 150, date(2025, 6, 20), date(2025, 7, 10)
    )
    assert [(p.tariff, p.amount) for p in parts] == [
        ("test-a", Decimal("1125.00")),
        ("test-b", Decimal("1350.00")),
    ]


def test_overlapping_versions_are_rejected_at_load(registry):
    a, b = registry.versions
    overlapping = b.model_copy(update={"effective_from": date(2025, 6, 1)})
    with pytest.raises(ValueError, match="overlap"):
        TariffRegistry([a, overlapping])


def test_period_outside_coverage_is_an_error(registry):
    with pytest.raises(LookupError, match="cover"):
        registry.split_period(date(2024, 12, 1), date(2025, 1, 10))


def test_bundled_tariff_data_loads():
    reg = TariffRegistry.from_dir()
    v = reg.for_date(date(2025, 9, 1))
    assert v.name == "nepra-uniform-fy2025-26"
    assert energy_charge(v, "domestic_protected", 150).amount is not None
    assert energy_charge(v, "domestic_unprotected", 250).unverified  # must not guess


# ------------------------------------------------------------- property-based tests
def _version() -> TariffVersion:
    return TariffVersion.model_validate(
        {
            "name": "prop",
            "effective_from": "2025-01-01",
            "source_url": "https://example.test",
            "categories": {
                "tele": {
                    "method": "telescopic",
                    "slabs": [
                        {"upto": 100, "rate": "7.11"},
                        {"upto": 300, "rate": "13.37"},
                        {"upto": None, "rate": "29.99"},
                    ],
                },
                "single": {
                    "method": "single_slab",
                    "slabs": [
                        {"upto": 100, "rate": "7.11"},
                        {"upto": 300, "rate": "13.37"},
                        {"upto": None, "rate": "29.99"},
                    ],
                },
            },
        }
    )


PROP = _version()
units = st.integers(min_value=0, max_value=5000)


@given(units, units)
def test_telescopic_is_monotonic(a, b):
    lo, hi = sorted((a, b))
    assert energy_charge(PROP, "tele", lo).amount <= energy_charge(PROP, "tele", hi).amount


@given(units)
def test_telescopic_breakdown_covers_every_unit(u):
    r = energy_charge(PROP, "tele", u)
    assert sum(b.units for b in r.breakdown) == u
    assert r.amount == sum((b.amount for b in r.breakdown), Decimal(0))


@given(units)
def test_single_slab_never_cheaper_than_telescopic(u):
    # all units at the highest reached rate ≥ progressive pricing
    assert energy_charge(PROP, "single", u).amount >= energy_charge(PROP, "tele", u).amount


@given(
    st.dates(min_value=date(2025, 1, 2), max_value=date(2026, 12, 1)),
    st.integers(min_value=1, max_value=60),
)
def test_split_period_days_sum_to_period(start, length):
    reg = TariffRegistry(
        [
            PROP.model_copy(update={"name": "p1", "effective_to": date(2025, 12, 31)}),
            PROP.model_copy(update={"name": "p2", "effective_from": date(2026, 1, 1)}),
        ]
    )
    end = start + timedelta(days=length)
    assert sum(days for _, days in reg.split_period(start, end)) == length
