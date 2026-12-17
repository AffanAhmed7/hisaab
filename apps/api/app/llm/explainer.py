"""Streams a plain-language explanation of the findings."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any, Protocol

from app.llm.prompts import EXPLANATION_SYSTEM
from app.llm.usage import UsageMeter, estimate_cost
from app.schemas.audit import Finding


class Explainer(Protocol):
    def stream(
        self, findings: list[Finding], language: str, usage: UsageMeter
    ) -> AsyncIterator[str]: ...


class LiteLLMExplainer:
    def __init__(
        self,
        model: str,
        *,
        fallbacks: list[str] | None = None,
        timeout_s: float = 45,
        max_retries: int = 2,
    ) -> None:
        self.model = model
        self.fallbacks = fallbacks or []
        self.timeout_s = timeout_s
        self.max_retries = max_retries

    async def stream(
        self, findings: list[Finding], language: str, usage: UsageMeter
    ) -> AsyncIterator[str]:
        import litellm

        payload = json.dumps([f.model_dump(mode="json") for f in findings], ensure_ascii=False)
        messages = [
            {"role": "system", "content": EXPLANATION_SYSTEM.format(language=language)},
            {"role": "user", "content": f"<findings>{payload}</findings>"},
        ]
        resp = await litellm.acompletion(
            model=self.model,
            messages=messages,
            stream=True,
            temperature=0.3,
            timeout=self.timeout_s,
            num_retries=self.max_retries,
            fallbacks=self.fallbacks or None,
            stream_options={"include_usage": True},
        )
        chunks: list[Any] = []
        async for chunk in resp:
            chunks.append(chunk)
            if chunk.choices and (delta := chunk.choices[0].delta.content):
                yield delta
        try:
            full = litellm.stream_chunk_builder(chunks, messages=messages)
            usage.record(model=self.model, purpose="explanation", cost_usd=estimate_cost(full))
        except Exception:
            usage.record(model=self.model, purpose="explanation", cost_usd=None)


class TemplateExplainer:
    """No-LLM explainer for demo mode and tests: deterministic text from findings."""

    def __init__(self, delay_s: float = 0.015) -> None:
        self.delay_s = delay_s

    async def stream(
        self, findings: list[Finding], language: str, usage: UsageMeter
    ) -> AsyncIterator[str]:
        actionable = [f for f in findings if f.actionable]
        if not actionable:
            text = "No problems found on this bill. Keep a photo of your meter on reading day."
        else:
            lines = [f"Hisaab found {len(actionable)} possible issue(s) on this bill.\n"]
            lines += [f"\n• {f.title}: {f.detail}" for f in actionable]
            lines.append(
                "\n\nNext steps: ask your SDO for the meter-reading photo for this cycle, and "
                "use the complaint pack to request a corrected bill."
            )
            text = "".join(lines)
        for word in text.split(" "):
            yield word + " "
            if self.delay_s:
                await asyncio.sleep(self.delay_s)
