from datetime import date
from decimal import Decimal

from app.rules import RULES, RuleContext, run_all_checks, validate_bill
from app.rules.checks import (
    check_billing_cycle,
    check_energy_charge,
    check_estimated_readings,
    check_line_item_total,
    check_protected_status,
    check_reading_arithmetic,
)
from app.rules.registry import rule
from app.schemas.bill import Bill

CTX = RuleContext()


def with_(bill: Bill, **changes) -> Bill:
    """Copy with changes *and* validation (model_copy skips validation)."""
    return Bill.model_validate({**bill.model_dump(), **changes})


def codes(findings):
    return {f.code for f in findings}


def test_sample_bill_triggers_expected_findings(sample_bill):
    found = codes(run_all_checks(sample_bill, CTX))
    assert {"BILLING_CYCLE_LONG", "SLAB_PUSH", "ESTIMATED_READING"} <= found
    assert not {"READING_ARITHMETIC", "LINE_ITEM_TOTAL"} & found


def test_slab_push_math(sample_bill):
    # 243 units over 38 days → 192 units at 30 days → would have stayed ≤ 200
    f = {x.code: x for x in check_billing_cycle(sample_bill, CTX)}
    assert f["BILLING_CYCLE_LONG"].evidence["prorated_units"] == 192
    assert f["SLAB_PUSH"].severity == "high"


def test_normal_cycle_has_no_cycle_findings(sample_bill):
    assert (
        check_billing_cycle(with_(sample_bill, reading_date_previous=date(2025, 8, 11)), CTX) == []
    )


def test_reading_arithmetic_mismatch(sample_bill):
    [f] = check_reading_arithmetic(with_(sample_bill, units_billed=300), CTX)
    assert f.evidence == {"expected_units": 243, "billed_units": 300}


def test_meter_multiplier_is_applied(sample_bill):
    bill = with_(sample_bill, meter_multiplier="2", units_billed=486)
    assert check_reading_arithmetic(bill, CTX) == []


def test_line_items_not_summing(sample_bill):
    assert codes(check_line_item_total(with_(sample_bill, total_current="12000"), CTX)) == {
        "LINE_ITEM_TOTAL"
    }


def test_arrears_excluded_from_current_total(sample_bill):
    charges = [
        *sample_bill.model_dump()["charges"],
        {"code": "arrears", "label": "ARREARS", "amount": "5000"},
    ]
    assert check_line_item_total(with_(sample_bill, charges=charges), CTX) == []


def test_money_is_exact(sample_bill):
    # 0.1 + 0.2 style float drift must not create a false "doesn't add up" finding
    charges = [
        {"code": "energy", "label": "E", "amount": "0.10"},
        {"code": "gst", "label": "G", "amount": "0.20"},
    ]
    bill = with_(sample_bill, charges=charges, total_current="0.30")
    assert bill.current_charges_total() == Decimal("0.30")
    assert check_line_item_total(bill, RuleContext(money_tolerance_pkr=Decimal(0))) == []


def test_protected_status_violation(sample_bill):
    hist = [{"month": f"2025-0{i}", "units": 150} for i in range(1, 9)]
    bill = with_(sample_bill, history=hist, units_billed=180, present_reading=10630)
    assert codes(check_protected_status(bill, CTX)) == {"PROTECTED_STATUS"}


def test_protected_status_ok_when_recent_month_exceeded(sample_bill):
    hist = [{"month": f"2025-0{i}", "units": 150} for i in range(1, 8)]
    hist.append({"month": "2025-08", "units": 230})
    assert check_protected_status(with_(sample_bill, history=hist, units_billed=180), CTX) == []


def test_history_is_sorted_on_validation(sample_bill):
    hist = [{"month": "2025-03", "units": 1}, {"month": "2025-01", "units": 2}]
    assert [m.month for m in with_(sample_bill, history=hist).history] == ["2025-01", "2025-03"]


def test_estimated_readings_needs_a_run(sample_bill):
    hist = [{"month": f"2025-0{i}", "units": 100 + i} for i in range(1, 9)]
    assert check_estimated_readings(with_(sample_bill, history=hist), CTX) == []


def test_energy_charge_mismatch_and_overcharge(sample_bill, registry):
    bill = with_(
        sample_bill,
        is_protected=True,
        reading_date_previous=date(2025, 3, 1),
        reading_date_present=date(2025, 3, 31),
        previous_reading=1000,
        present_reading=1150,
        units_billed=150,
        charges=[{"code": "energy", "label": "COST", "amount": "2500"}],
        total_current="2500",
    )
    [f] = check_energy_charge(bill, RuleContext(tariffs=registry))
    assert f.code == "ENERGY_CHARGE_MISMATCH"
    assert f.estimated_overcharge_pkr == Decimal("250.00")  # 2500 − 150 × 15


def test_validate_flags_low_confidence(sample_bill):
    assert any("units billed" in i for i in validate_bill(sample_bill, min_confidence=70))


def test_registry_lists_rules_and_isolates_failures(sample_bill):
    assert {"READING_ARITHMETIC", "ENERGY_CHARGE", "BILLING_CYCLE_LONG"} <= set(RULES)

    @rule("TEST_BROKEN", "always raises")
    def broken(bill, ctx):
        raise RuntimeError("boom")

    try:
        assert "BILLING_CYCLE_LONG" in codes(run_all_checks(sample_bill, CTX))
    finally:
        del RULES["TEST_BROKEN"]
