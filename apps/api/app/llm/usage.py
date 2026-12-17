from dataclasses import dataclass, field
from typing import Any


@dataclass
class UsageMeter:
    """Per-audit LLM spend. Passed into each call so shared clients stay stateless."""

    cost_usd: float = 0.0
    calls: list[dict[str, object]] = field(default_factory=list)

    def record(
        self, *, model: str, purpose: str, cost_usd: float | None, cached: bool = False
    ) -> None:
        self.cost_usd += cost_usd or 0.0
        self.calls.append(
            {"model": model, "purpose": purpose, "cost_usd": cost_usd, "cached": cached}
        )


def estimate_cost(resp: Any) -> float | None:
    """LiteLLM's price table lookup. Cost tracking must never fail a request."""
    try:
        import litellm

        return float(litellm.completion_cost(completion_response=resp))
    except Exception:
        return None
