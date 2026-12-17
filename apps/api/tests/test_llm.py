"""LLM layer: function-calling repair loop, caching, schema safety, guardrails (no network)."""

import json
from types import SimpleNamespace

import pytest

from app.infra.cache import TTLCache
from app.llm import extractor as ex
from app.llm.guardrails import unsupported_numbers
from app.llm.schema import BillExtraction, provider_safe_schema
from app.llm.usage import UsageMeter
from app.schemas.audit import Finding, Severity

VALID = {
    "disco": "LESCO",
    "tariff_code": "A-1a(01)",
    "is_protected": False,
    "reading_date_previous": "2025-08-03",
    "reading_date_present": "2025-09-10",
    "previous_reading": 10450,
    "present_reading": 10693,
    "units_billed": 243,
    "charges": [{"code": "energy", "label": "COST OF ELECTRICITY", "amount": 8505.0}],
    "total_payable": 10722.58,
    "history": [{"month": "2025-08", "units": 189}],
    "doubts": [{"field": "units_billed", "confidence": 60}],
}


def response(args: dict | None):
    calls = (
        None
        if args is None
        else [
            SimpleNamespace(
                id="call_1",
                function=SimpleNamespace(name="submit_bill", arguments=json.dumps(args)),
            )
        ]
    )
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=calls))]
    )


@pytest.fixture
def fake_llm(monkeypatch):
    import litellm

    script: list = []
    seen: list = []

    async def acompletion(**kwargs):
        seen.append(kwargs)
        return script.pop(0)

    monkeypatch.setattr(litellm, "acompletion", acompletion)
    return script, seen


async def test_repair_loop_feeds_validation_errors_back(fake_llm):
    script, seen = fake_llm
    script += [response({**VALID, "units_billed": "lots"}), response(VALID)]
    bill = await ex.LiteLLMExtractor("m", repair_attempts=1).extract(
        ocr_text="REF NO 07 11223 1234567\nunits 243", image=None, pii_terms=[], usage=UsageMeter()
    )
    assert bill.units_billed == 243
    assert bill.reference_number == "07112231234567"  # extracted locally, never by the LLM
    assert bill.field_confidence == {"units_billed": 60}
    repair = seen[1]["messages"][-1]
    assert repair["role"] == "tool" and "units_billed" in repair["content"]
    assert "1234567" not in json.dumps(seen[0]["messages"])  # PII redacted before sending


async def test_gives_up_after_repair_budget(fake_llm):
    script, _ = fake_llm
    script += [response(None), response(None)]
    with pytest.raises(ex.ExtractionFailed):
        await ex.LiteLLMExtractor("m", repair_attempts=1).extract(
            ocr_text="x", image=None, pii_terms=[], usage=UsageMeter()
        )


async def test_cache_avoids_paying_twice(fake_llm):
    script, seen = fake_llm
    script += [response(VALID)]
    cached = ex.CachedExtractor(ex.LiteLLMExtractor("m"), TTLCache(60))
    usage = UsageMeter()
    for _ in range(2):
        bill = await cached.extract(ocr_text="same", image=None, pii_terms=[], usage=usage)
    assert len(seen) == 1 and bill.units_billed == 243
    assert usage.calls[-1]["cached"] is True


def test_tool_schema_is_provider_safe():
    schema = provider_safe_schema(BillExtraction)
    text = json.dumps(schema)
    assert "$ref" not in text and "$defs" not in text and '"title"' not in text
    assert {"units_billed", "charges", "doubts"} <= set(schema["properties"])
    assert "reference_number" not in schema["properties"]  # PII is never asked of the model


def test_extraction_converts_to_exact_money():
    bill = BillExtraction.model_validate(VALID).to_bill()
    assert str(bill.total_payable) == "10722.58"


# ------------------------------------------------------------------ guardrails
FINDINGS = [
    Finding(
        code="X",
        severity=Severity.HIGH,
        title="Billing period was 38 days",
        detail="Instead of 30 days. Pro-rated you used about 192 units.",
        evidence={"billed_units": 243},
        estimated_overcharge_pkr="3410.50",
    )
]


def test_numbers_from_findings_are_allowed():
    text = "Your bill covered 38 days and 243 units; at 30 days that's 192. Rs 3,410.50 extra."
    assert unsupported_numbers(text, FINDINGS) == []


def test_invented_numbers_are_flagged():
    assert unsupported_numbers("You were overcharged Rs 5,000.", FINDINGS) == ["5,000"]


def test_urdu_digits_are_checked():
    assert unsupported_numbers("آپ کے ۲۴۳ یونٹ", FINDINGS) == []
    assert unsupported_numbers("آپ کے ۹۹۹ یونٹ", FINDINGS) == ["999"]
