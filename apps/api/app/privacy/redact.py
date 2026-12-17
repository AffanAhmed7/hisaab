"""Local PII redaction, run before any text leaves the server for an LLM."""

import re

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("CNIC", re.compile(r"\b\d{5}-?\d{7}-?\d\b")),
    ("PHONE", re.compile(r"(?:\+92|0092|\b0)3\d{2}[-\s]?\d{7}\b")),
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b")),
    # DISCO reference numbers: 14 digits, often printed with spaces ("07 11223 1234567")
    ("REFNO", re.compile(r"\b\d{2}\s?\d{5}\s?\d{7}\b")),
]

_REF = re.compile(r"\b(\d{2})\s?(\d{5})\s?(\d{7})\b")


def redact(text: str, extra_terms: list[str] | None = None) -> str:
    """Replace PII with typed placeholders. `extra_terms` = names/addresses from OCR zones."""
    out = text
    for term in extra_terms or []:
        if term and len(term.strip()) > 2:
            out = re.sub(re.escape(term.strip()), "[NAME]", out, flags=re.IGNORECASE)
    for label, pat in _PATTERNS:
        out = pat.sub(f"[{label}]", out)
    return out


def extract_reference_number(text: str) -> str | None:
    m = _REF.search(text)
    return "".join(m.groups()) if m else None
