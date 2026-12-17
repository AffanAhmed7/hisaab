import operator
from typing import Annotated, Any, TypedDict


class AuditState(TypedDict, total=False):
    """LangGraph state. Holds blob *keys*, never image bytes, so every checkpoint stays a few KB.
    Pydantic objects are stored as JSON-mode dicts so any checkpointer can serialise them."""

    audit_id: str
    language: str
    disco_hint: str | None

    image_key: str | None
    processed_key: str | None
    page_found: bool

    ocr_text: str | None
    ocr_confidence: dict[str, float]
    pii_terms: list[str]

    bill: dict[str, Any]
    issues: list[str]
    human_confirmed: bool

    findings: list[dict[str, Any]]
    explanation: str
    unsupported_numbers: list[str]

    llm_cost_usd: Annotated[float, operator.add]  # reducer: each node adds its own spend
