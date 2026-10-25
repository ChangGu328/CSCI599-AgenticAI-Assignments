"""Provider adapters: one LangChain chat model per provider, built from settings.

Request-shape rules (ADR 0007, verified live in M1):

- Never send `temperature`, `top_p`, or `top_k` to Anthropic. Claude Sonnet 5.5
  rejects them. The OpenAI and Gemini models also run at their defaults, because
  gpt-6-sol accepts only its default temperature.
- Structured output uses `method="json_schema"` on every provider; forced tool
  choice is rejected by Claude Sonnet 5.5.
- No hidden output cap. OpenAI and Gemini use the model's own maximum. Anthropic
  requires `max_tokens`, so it is set to the model's published maximum output.
- Streaming reports token usage (`stream_usage=True` where the SDK needs it).
- Gemini's thinking depth is set with `thinking_level`, the documented alias of
  `reasoning_effort` in `langchain-google-genai` 4.4.2. `gemini-3.8-flash`
  supports low, medium (its default), and high (ADR 0022).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final, Literal

from langchain_core.language_models.chat_models import BaseChatModel
from pydantic import SecretStr

from src.config import Provider, Settings
from src.llm.catalog import limits_for
from src.llm.failures import ProviderNotConfigured

# One SDK retry for transient errors; the router's fallback handles the rest, and
# the executor's per-attempt timeout bounds the total time either way.
SDK_MAX_RETRIES: Final = 1
# Used only when the configured Anthropic model has no published limit in the catalog.
ANTHROPIC_UNKNOWN_MODEL_MAX_TOKENS: Final = 32_000
FORBIDDEN_ANTHROPIC_PARAMS: Final = ("temperature", "top_p", "top_k")
STRUCTURED_OUTPUT_METHOD: Final = "json_schema"

GeminiThinkingLevel = Literal["low", "medium", "high"]
# ADR 0022: "low" won the pre-registered live comparison against the model default
# (medium): all quality checks passed and the median streamed time to first text
# fell from 3.00 s to 1.72 s (planning/evidence/m3-gemini-thinking-20261025T214924Z.json).
# None would send no thinking level, so the model would use its default.
GEMINI_THINKING_LEVEL: Final[GeminiThinkingLevel | None] = "low"


def _key(settings: Settings, provider: Provider) -> SecretStr:
    key = settings.provider_key(provider)
    if key is None:
        raise ProviderNotConfigured(f"The {provider} credential is not configured.")
    return key


def anthropic_max_tokens(model: str) -> int:
    limits = limits_for(model)
    return limits.max_output_tokens if limits else ANTHROPIC_UNKNOWN_MODEL_MAX_TOKENS


def build_chat_model(
    settings: Settings,
    provider: Provider,
    *,
    model: str | None = None,
    timeout_seconds: float | None = None,
    max_retries: int = SDK_MAX_RETRIES,
    gemini_thinking_level: GeminiThinkingLevel | None = GEMINI_THINKING_LEVEL,
) -> BaseChatModel:
    """Build the chat model for a provider. Raises ProviderNotConfigured without a key.

    `gemini_thinking_level` applies only to Gemini; None keeps the model's default.
    """
    key = _key(settings, provider)
    model_id = model or settings.provider_model(provider)
    timeout = timeout_seconds if timeout_seconds is not None else settings.llm_call_timeout_seconds
    if provider == "openai":
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(
            model=model_id,
            api_key=key,
            stream_usage=True,
            timeout=timeout,
            max_retries=max_retries,
        )
    if provider == "anthropic":
        from langchain_anthropic import ChatAnthropic

        # Field aliases differ from the documented keyword names, so pass a mapping.
        params: dict[str, Any] = {
            "model": model_id,
            "api_key": key,
            "max_tokens": anthropic_max_tokens(model_id),
            "timeout": timeout,
            "max_retries": max_retries,
            "stream_usage": True,
        }
        return ChatAnthropic(**params)
    from langchain_google_genai import ChatGoogleGenerativeAI

    google: dict[str, Any] = {
        "model": model_id,
        "api_key": key.get_secret_value(),
        "timeout": timeout,
        "max_retries": max_retries,
    }
    if gemini_thinking_level is not None:
        google["thinking_level"] = gemini_thinking_level
    return ChatGoogleGenerativeAI(**google)


def forbidden_sampling_params(payload: Mapping[str, Any]) -> list[str]:
    """Return any sampling parameter that must never reach Anthropic."""
    return sorted(name for name in FORBIDDEN_ANTHROPIC_PARAMS if name in payload)
