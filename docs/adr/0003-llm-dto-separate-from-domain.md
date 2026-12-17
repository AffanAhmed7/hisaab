# ADR 0003: The LLM fills a DTO, not the domain model

- Status: Accepted
- Date: 2026-12-17

## Context
The first version generated the `submit_bill` tool schema straight from the domain `Bill` model.
That coupled three things that change for different reasons:

- **Provider compatibility.** Several function-calling APIs reject or mishandle JSON Schema
  features Pydantic emits (`$ref`/`$defs`, `title`, `anyOf` on nested models, `Decimal` patterns).
- **Privacy.** `Bill` has a `reference_number` (the consumer's account id). It must never be
  something the model is asked to produce, because the OCR text sent to it is already redacted.
- **Exactness.** The domain uses `Decimal` money with paisa rounding; models emit JSON numbers.

## Decision
- The model fills `BillExtraction` (`app/llm/schema.py`): flat, float amounts, no PII fields, and a
  `doubts` list where the model reports fields it is unsure of with a confidence.
- `provider_safe_schema()` inlines every `$ref` and drops titles, so one schema works on Gemini,
  OpenAI, Anthropic and Groq.
- `BillExtraction.to_bill()` converts to the domain `Bill`, quantising money to `Decimal` paisa,
  sorting history and attaching the reference number extracted locally by regex.
- Validation errors are fed back to the model as a `tool` message for a bounded number of repair
  attempts; then the audit fails with a user-safe `extraction_failed` error.

## Consequences
- The domain model can evolve (new fields, stricter validators) without breaking prompts, and the
  prompt can evolve without touching rule code.
- There are two models to keep aligned; `to_bill()` is the single, tested mapping point, and the
  extraction eval catches regressions end to end.
- Model "doubts" flow into `field_confidence`, so low-confidence fields trigger human review the
  same way low OCR confidence does.
