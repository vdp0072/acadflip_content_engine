from __future__ import annotations

from dataclasses import dataclass


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    words = len(text.split())
    return max(1, words)


@dataclass(slots=True)
class Usage:
    prompt_tokens: int
    completion_tokens: int
    estimated_cost_usd: float

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


def estimate_usage(prompt: str, completion: str, cost_per_1k_tokens: float = 0.0) -> Usage:
    prompt_tokens = estimate_tokens(prompt)
    completion_tokens = estimate_tokens(completion)
    total_tokens = prompt_tokens + completion_tokens
    estimated_cost = (total_tokens / 1000.0) * cost_per_1k_tokens
    return Usage(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        estimated_cost_usd=round(estimated_cost, 6),
    )

