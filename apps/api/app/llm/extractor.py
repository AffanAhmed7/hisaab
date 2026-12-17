"""Bill extraction via LLM function calling, with a validation-repair loop and caching."""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Protocol

from pydantic import ValidationError

from app.llm.prompts import EXTRACTION_SYSTEM, REPAIR_MESSAGE
from app.llm.schema import BillExtraction, provider_safe_schema
from app.llm.usage import UsageMeter, estimate_cost
from app.privacy import extract_reference_number, redact
from app.schemas.bill import Bill

log = logging.getLogger(__name__)
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


class ExtractionFailed(RuntimeError):
    pass


class Extractor(Protocol):
    @property
    def cache_namespace(self) -> str | None: ...  # None → never cache results

    async def extract(
        self, *, ocr_text: str | None, image: bytes | None, pii_terms: list[str], usage: UsageMeter
    ) -> Bill: ...


def submit_bill_tool() -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "submit_bill",
            "description": "Submit the structured electricity bill extracted from the OCR text.",
            "parameters": provider_safe_schema(BillExtraction),
        },
    }


def _compact_errors(e: ValidationError, limit: int = 8) -> str:
    return "\n".join(
        f"- {'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors()[:limit]
    )


class LiteLLMExtractor:
    def __init__(
        self,
        model: str,
        *,
        fallbacks: list[str] | None = None,
        timeout_s: float = 45,
        max_retries: int = 2,
        repair_attempts: int = 1,
    ) -> None:
        self.model = model
        self.fallbacks = fallbacks or []
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.repair_attempts = repair_attempts
        self.cache_namespace = f"extract:v1:{model}"

    async def extract(
        self, *, ocr_text: str | None, image: bytes | None, pii_terms: list[str], usage: UsageMeter
    ) -> Bill:
        import litellm

        reference = extract_reference_number(ocr_text) if ocr_text else None
        content: list[dict[str, Any]] = [
            {
                "type": "text",
                "text": f"<ocr>\n{redact(ocr_text or '(no OCR text)', pii_terms)}\n</ocr>",
            }
        ]
        if image is not None and not ocr_text:
            import base64

            url = f"data:image/png;base64,{base64.b64encode(image).decode()}"
            content.append({"type": "image_url", "image_url": {"url": url}})

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": EXTRACTION_SYSTEM},
            {"role": "user", "content": content},
        ]
        last_error = "no attempt made"
        for attempt in range(self.repair_attempts + 1):
            resp = await litellm.acompletion(
                model=self.model,
                messages=messages,
                tools=[submit_bill_tool()],
                tool_choice={"type": "function", "function": {"name": "submit_bill"}},
                temperature=0,
                timeout=self.timeout_s,
                num_retries=self.max_retries,
                fallbacks=self.fallbacks or None,
            )
            usage.record(model=self.model, purpose="extraction", cost_usd=estimate_cost(resp))
            msg = resp.choices[0].message
            calls = msg.tool_calls or []
            if not calls:
                last_error = "model did not call submit_bill"
                messages.append({"role": "user", "content": "Call the submit_bill tool now."})
                continue
            call = calls[0]
            try:
                extraction = BillExtraction.model_validate_json(call.function.arguments)
                return extraction.to_bill(reference_number=reference)
            except ValidationError as e:  # feed the errors back once instead of failing
                last_error = _compact_errors(e)
                log.warning("extraction failed validation", extra={"attempt": attempt})
                messages.append(
                    {
                        "role": "assistant",
                        "content": msg.content,
                        "tool_calls": [
                            {
                                "id": call.id,
                                "type": "function",
                                "function": {
                                    "name": "submit_bill",
                                    "arguments": call.function.arguments,
                                },
                            }
                        ],
                    }
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": REPAIR_MESSAGE.format(errors=last_error),
                    }
                )
        raise ExtractionFailed(f"could not extract a valid bill: {last_error}")


class CachedExtractor:
    """Decorator: identical inputs (same OCR text / image bytes, same model) cost nothing twice."""

    def __init__(self, inner: Extractor, cache: Any) -> None:
        self.inner = inner
        self.cache = cache
        self.cache_namespace = inner.cache_namespace

    async def extract(
        self, *, ocr_text: str | None, image: bytes | None, pii_terms: list[str], usage: UsageMeter
    ) -> Bill:
        if self.cache_namespace is None:
            return await self.inner.extract(
                ocr_text=ocr_text, image=image, pii_terms=pii_terms, usage=usage
            )
        h = hashlib.sha256(self.cache_namespace.encode())
        h.update(ocr_text.encode() if ocr_text else (image or b""))
        key = h.hexdigest()
        if (hit := await self.cache.get(key)) is not None:
            usage.record(
                model=self.cache_namespace, purpose="extraction", cost_usd=0.0, cached=True
            )
            return Bill.model_validate_json(hit)
        bill = await self.inner.extract(
            ocr_text=ocr_text, image=image, pii_terms=pii_terms, usage=usage
        )
        await self.cache.set(key, bill.model_dump_json())
        return bill


class FixtureExtractor:
    """Demo mode / tests: returns the synthetic sample bill."""

    cache_namespace = None

    def __init__(self, name: str = "sample_bill_lesco.json") -> None:
        self._json = (FIXTURES / name).read_text(encoding="utf-8")

    async def extract(
        self, *, ocr_text: str | None, image: bytes | None, pii_terms: list[str], usage: UsageMeter
    ) -> Bill:
        return Bill.model_validate(json.loads(self._json))
