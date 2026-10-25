"""Provider adapters and the offline half of T-ROUTE-01.

Models are constructed with placeholder keys and never called, so no network or
paid request is made. The live half of T-ROUTE-01 is `python -m src.llm.probe
--online`.
"""

from __future__ import annotations

import pytest
from langchain_core.exceptions import (
    ContextOverflowError,
    ModelAPIError,
    ModelAuthenticationError,
    ModelConnectionError,
    ModelInvalidRequestError,
    ModelNotFoundError,
    ModelRateLimitError,
    ModelTimeoutError,
    OutputParserException,
)
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from pydantic import BaseModel, SecretStr

from src.config import Settings
from src.llm import COMPANY, PROVIDERS
from src.llm.failures import (
    AttemptTimeout,
    ProviderNotConfigured,
    classify_exception,
    refusal_marker,
)
from src.llm.providers import anthropic_max_tokens, build_chat_model, forbidden_sampling_params

PLACEHOLDER = SecretStr("placeholder-not-a-real-key")


def keyed_settings() -> Settings:
    return Settings.model_construct(
        openai_api_key=PLACEHOLDER, anthropic_api_key=PLACEHOLDER, google_api_key=PLACEHOLDER
    )


class Pick(BaseModel):
    next_agent: str


def test_three_different_companies_are_wired() -> None:
    assert set(PROVIDERS) == {"openai", "anthropic", "google"}
    companies = {COMPANY[p] for p in PROVIDERS}
    assert companies == {"OpenAI", "Anthropic", "Google"}
    settings = keyed_settings()
    classes = {type(build_chat_model(settings, p)).__module__.split(".")[0] for p in PROVIDERS}
    assert classes == {"langchain_openai", "langchain_anthropic", "langchain_google_genai"}


def test_models_use_the_pinned_ids_from_settings() -> None:
    settings = keyed_settings()
    assert build_chat_model(settings, "openai").model_name == "gpt-6-sol"  # type: ignore[attr-defined]
    assert build_chat_model(settings, "anthropic").model == "claude-sonnet-5-5"  # type: ignore[attr-defined]
    assert build_chat_model(settings, "google").model == "gemini-3.8-flash"  # type: ignore[attr-defined]


def test_anthropic_payload_never_carries_sampling_parameters() -> None:
    model = build_chat_model(keyed_settings(), "anthropic")
    payload = model._get_request_payload([HumanMessage(content="hi")])  # type: ignore[attr-defined]
    assert forbidden_sampling_params(payload) == []
    assert payload["max_tokens"] == 128_000  # the model's published maximum, not a cap
    structured = model.with_structured_output(Pick, method="json_schema")
    bound = structured.first.kwargs  # type: ignore[attr-defined]
    assert bound["output_config"]["format"]["type"] == "json_schema"
    payload = model._get_request_payload([HumanMessage(content="hi")], **bound)  # type: ignore[attr-defined]
    assert forbidden_sampling_params(payload) == []


def test_openai_and_gemini_run_at_default_sampling() -> None:
    settings = keyed_settings()
    openai = build_chat_model(settings, "openai")
    payload = openai._get_request_payload([HumanMessage(content="hi")])  # type: ignore[attr-defined]
    assert not {"temperature", "top_p", "max_tokens", "max_completion_tokens"} & set(payload)
    gemini = build_chat_model(settings, "google")
    assert gemini.temperature is None  # type: ignore[attr-defined]
    assert gemini.max_output_tokens is None  # type: ignore[attr-defined]


def test_timeouts_and_sdk_retries_come_from_settings() -> None:
    settings = keyed_settings()
    assert build_chat_model(settings, "openai").request_timeout == 180.0  # type: ignore[attr-defined]
    assert build_chat_model(settings, "anthropic").default_request_timeout == 180.0  # type: ignore[attr-defined]
    assert build_chat_model(settings, "google").timeout == 180.0  # type: ignore[attr-defined]
    assert {build_chat_model(settings, p).max_retries for p in PROVIDERS} == {1}  # type: ignore[attr-defined]


def test_streaming_usage_is_requested() -> None:
    settings = keyed_settings()
    assert build_chat_model(settings, "openai").stream_usage is True  # type: ignore[attr-defined]
    assert build_chat_model(settings, "anthropic").stream_usage is True  # type: ignore[attr-defined]


def test_unknown_anthropic_model_gets_a_conservative_token_limit() -> None:
    assert anthropic_max_tokens("claude-sonnet-5-5") == 128_000
    assert anthropic_max_tokens("some-future-model") == 32_000


def test_missing_key_raises_not_configured() -> None:
    with pytest.raises(ProviderNotConfigured):
        build_chat_model(Settings.model_construct(), "openai")


@pytest.mark.parametrize(
    ("error", "kind", "counts"),
    [
        (ModelTimeoutError("t"), "timeout", True),
        (AttemptTimeout("first_output", 60), "timeout", True),
        (TimeoutError(), "timeout", True),
        (ModelRateLimitError("r"), "rate_limit", True),
        (ModelAPIError("s"), "server_error", True),
        (ModelConnectionError("c"), "connection", True),
        (ModelAuthenticationError("a"), "auth", True),
        (ModelNotFoundError("n"), "not_found", True),
        (ProviderNotConfigured("p"), "configuration", True),
        (RuntimeError("x"), "unknown", True),
        (ModelInvalidRequestError("b"), "bad_request", False),
        (ContextOverflowError("o"), "context_overflow", False),
        (OutputParserException("p"), "invalid_output", False),
        (type("OpenAIRefusalError", (Exception,), {})("no"), "refusal", False),
    ],
)
def test_failure_classification(error: Exception, kind: str, counts: bool) -> None:
    failure = classify_exception(error)
    assert failure.kind == kind
    assert failure.counts_toward_circuit is counts
    assert failure.error_type == type(error).__name__


def test_status_codes_classify_unwrapped_sdk_errors() -> None:
    class SDKError(Exception):
        def __init__(self, status_code: int) -> None:
            super().__init__("raw provider text")
            self.status_code = status_code

    assert classify_exception(SDKError(429)).kind == "rate_limit"
    assert classify_exception(SDKError(503)).kind == "server_error"
    assert classify_exception(SDKError(401)).kind == "auth"
    assert classify_exception(SDKError(400)).kind == "bad_request"
    assert "raw provider text" not in classify_exception(SDKError(400)).describe()


def test_refusal_markers_for_each_provider() -> None:
    anthropic = AIMessageChunk(
        content="",
        response_metadata={"stop_reason": "refusal", "stop_details": {"category": "cyber"}},
    )
    assert refusal_marker("anthropic", anthropic) == "Anthropic stop_reason refusal, category cyber"
    assert refusal_marker("anthropic", AIMessage(content="ok", response_metadata={})) is None
    assert refusal_marker("openai", AIMessage(content="", additional_kwargs={"refusal": "no"}))
    assert refusal_marker(
        "google", AIMessage(content="", response_metadata={"finish_reason": "SAFETY"})
    )
    assert (
        refusal_marker(
            "google", AIMessage(content="ok", response_metadata={"finish_reason": "STOP"})
        )
        is None
    )


def test_gemini_thinking_level_reaches_the_request() -> None:
    from src.llm.providers import GEMINI_THINKING_LEVEL

    settings = keyed_settings()
    assert build_chat_model(settings, "google").thinking_level == GEMINI_THINKING_LEVEL  # type: ignore[attr-defined]
    low = build_chat_model(settings, "google", gemini_thinking_level="low")
    request = low._prepare_request([HumanMessage(content="hi")])  # type: ignore[attr-defined]
    assert request["config"].thinking_config.thinking_level.value == "LOW"
    plain = build_chat_model(settings, "google", gemini_thinking_level=None)
    request = plain._prepare_request([HumanMessage(content="hi")])  # type: ignore[attr-defined]
    assert request["config"].thinking_config is None


def test_thinking_level_never_reaches_other_providers() -> None:
    settings = keyed_settings()
    openai = build_chat_model(settings, "openai", gemini_thinking_level="low")
    payload = openai._get_request_payload([HumanMessage(content="hi")])  # type: ignore[attr-defined]
    assert "reasoning_effort" not in payload and "thinking_level" not in payload
    anthropic = build_chat_model(settings, "anthropic", gemini_thinking_level="low")
    payload = anthropic._get_request_payload([HumanMessage(content="hi")])  # type: ignore[attr-defined]
    assert "thinking" not in payload and forbidden_sampling_params(payload) == []
