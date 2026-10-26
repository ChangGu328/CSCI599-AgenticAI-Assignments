"""Provider-neutral token usage.

All three LangChain integrations report `usage_metadata` in one convention:

- `input_tokens` includes cache reads and cache writes;
- `output_tokens` includes reasoning or thinking tokens;
- `output_token_details["reasoning"]` is the reasoning share of `output_tokens`
  (OpenAI `reasoning_tokens`, Anthropic `thinking_tokens`, Gemini
  `thoughts_token_count`).

Cost estimates must use these reported counts. M1 observed Gemini reporting 93
output tokens for a one-word answer, which is internal thinking.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict


class TokenUsage(BaseModel):
    """Normalized token counts for one LLM call."""

    model_config = ConfigDict(frozen=True)

    input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    reported: bool = False

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    @property
    def visible_output_tokens(self) -> int:
        """Output tokens that were not reasoning or thinking."""
        return max(self.output_tokens - self.reasoning_tokens, 0)

    def __add__(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            reasoning_tokens=self.reasoning_tokens + other.reasoning_tokens,
            cache_read_tokens=self.cache_read_tokens + other.cache_read_tokens,
            cache_write_tokens=self.cache_write_tokens + other.cache_write_tokens,
            reported=self.reported or other.reported,
        )


def _count(mapping: Mapping[str, Any] | None, key: str) -> int:
    if not mapping:
        return 0
    value = mapping.get(key)
    return value if isinstance(value, int) and value > 0 else 0


def normalize_usage(usage_metadata: Mapping[str, Any] | None) -> TokenUsage:
    """Convert a LangChain `usage_metadata` mapping into `TokenUsage`."""
    if not usage_metadata:
        return TokenUsage()
    input_details = usage_metadata.get("input_token_details") or {}
    output_details = usage_metadata.get("output_token_details") or {}
    cache_write = (
        _count(input_details, "cache_creation")
        + _count(input_details, "ephemeral_5m_input_tokens")
        + _count(input_details, "ephemeral_1h_input_tokens")
    )
    return TokenUsage(
        input_tokens=_count(usage_metadata, "input_tokens"),
        output_tokens=_count(usage_metadata, "output_tokens"),
        reasoning_tokens=_count(output_details, "reasoning"),
        cache_read_tokens=_count(input_details, "cache_read"),
        cache_write_tokens=cache_write,
        reported=True,
    )
