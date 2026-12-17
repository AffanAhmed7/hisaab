"""Output guardrails for generated text.

`unsupported_numbers` flags any figure in the explanation that does not appear in the
findings, enforcing ADR 0001 ("the LLM never invents numbers") after generation.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation

from app.schemas.audit import Finding

_NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
# Urdu (Extended Arabic-Indic) and Arabic-Indic digits → ASCII
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
SMALL_NUMBER_MAX = Decimal(12)  # counts like "3 months" / "2 steps" are always allowed


def _norm(token: str) -> Decimal | None:
    try:
        return Decimal(token.replace(",", "")).normalize()
    except InvalidOperation:
        return None


def numbers_in(text: str) -> list[str]:
    return _NUMBER.findall(text.translate(_DIGITS))


def unsupported_numbers(text: str, findings: list[Finding]) -> list[str]:
    source = json.dumps([f.model_dump(mode="json") for f in findings], ensure_ascii=False)
    allowed = {n for tok in numbers_in(source) if (n := _norm(tok)) is not None}
    out: list[str] = []
    for tok in numbers_in(text):
        n = _norm(tok)
        if n is not None and n > SMALL_NUMBER_MAX and n not in allowed and tok not in out:
            out.append(tok)
    return out
