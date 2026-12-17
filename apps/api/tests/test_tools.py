from app.agents.tools import audit_bill, compute_energy_charge


def test_energy_tool_reports_unverified_instead_of_guessing():
    out = compute_energy_charge.invoke(
        {
            "category": "domestic_unprotected",
            "units": 250,
            "period_start": "2025-08-03",
            "period_end": "2025-09-02",
        }
    )
    assert out["parts"][0]["unverified"] is True
    assert out["parts"][0]["amount"] is None


def test_audit_tool_runs_checks(sample_bill):
    findings = audit_bill.invoke({"bill_json": sample_bill.model_dump(mode="json")})
    assert any(f["code"] == "SLAB_PUSH" for f in findings)
