# ADR 0001: The LLM never computes money

- Status: Accepted
- Date: 2026-12-17

## Context
Hisaab tells people that their bill may be wrong, and by how many rupees. An arithmetic or tariff mistake made by a language model would undermine the whole product, and could lead someone to file a false complaint.

## Decision
- Every number in a finding comes from a deterministic, unit-tested function: the tariff engine (`app/tariffs`) or the rule checks (`app/rules`).
- The LLM is used for three things only:
  1. turning OCR text into a typed `Bill`, via a forced function call validated by Pydantic;
  2. choosing which findings to explain, and how;
  3. writing the explanation in natural language.
- Numbers in generated text are filled in from tool results and checked against them after generation.

## Consequences
- The tariff engine and rules need their own tests, and versioned data with a source for every value.
- If a tariff value hasn't been verified, the engine returns `unverified` instead of guessing, and the UI must show this.
- Explanations are a little less flexible, but every number in them can be audited.
