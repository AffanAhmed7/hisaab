"""Money is Decimal, rounded half-up to the paisa. Never float (see ADR 0001).

`Money` validates anything numeric into a quantised Decimal and serialises to a JSON number,
so API consumers get numbers while all arithmetic stays exact.
"""

from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated

from pydantic import AfterValidator, PlainSerializer

PAISA = Decimal("0.01")
ZERO = Decimal("0.00")


def to_money(value: Decimal | float | int | str) -> Decimal:
    d = value if isinstance(value, Decimal) else Decimal(str(value))
    return d.quantize(PAISA, rounding=ROUND_HALF_UP)


Money = Annotated[
    Decimal,
    AfterValidator(to_money),
    PlainSerializer(float, return_type=float, when_used="json"),
]
