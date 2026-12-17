from app.privacy import extract_reference_number, redact


def test_redacts_cnic_phone_email_and_refno():
    text = (
        "Name: Ali Raza CNIC 35202-1234567-1 cell 0300-1234567 "
        "mail ali@example.com REF 07 11223 1234567"
    )
    out = redact(text, extra_terms=["Ali Raza"])
    assert "35202" not in out and "0300" not in out and "example.com" not in out
    assert "1234567" not in out
    assert "[CNIC]" in out and "[PHONE]" in out and "[EMAIL]" in out and "[REFNO]" in out
    assert "[NAME]" in out


def test_extracts_reference_number_locally():
    assert extract_reference_number("REF NO 07 11223 1234567 U") == "07112231234567"
    assert extract_reference_number("no number here") is None
