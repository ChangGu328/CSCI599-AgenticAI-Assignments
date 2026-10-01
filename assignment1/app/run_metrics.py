"""Per-request observable counts; never store prompts, arguments, results, or reasoning."""

from __future__ import annotations

from dataclasses import dataclass, field

from langchain_core.messages import AIMessage


@dataclass
class TurnMetrics:
    model_calls: int = 0
    completed_model_calls: int = 0
    known_usage: bool = True
    observed_input_tokens: int = 0
    observed_output_tokens: int = 0
    output_truncated: bool = False
    quotation_unverified: bool = False
    tool_events: list[dict[str, object]] = field(default_factory=list)

    def response(self, message: AIMessage) -> None:
        self.completed_model_calls += 1
        usage = message.usage_metadata
        if usage is None:
            self.known_usage = False
        else:
            self.observed_input_tokens += usage["input_tokens"]
            self.observed_output_tokens += usage["output_tokens"]

    @property
    def input_tokens(self) -> int | None:
        if self.known_usage and self.completed_model_calls == self.model_calls:
            return self.observed_input_tokens if self.model_calls else None
        return None

    @property
    def output_tokens(self) -> int | None:
        if self.known_usage and self.completed_model_calls == self.model_calls:
            return self.observed_output_tokens if self.model_calls else None
        return None

    @property
    def tool_names(self) -> list[str]:
        return [str(event["name"]) for event in self.tool_events]
