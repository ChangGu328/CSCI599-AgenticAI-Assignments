"""Offline configuration and provider-boundary checks; all credentials are synthetic."""

from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage
from openai import APIConnectionError, APITimeoutError, AuthenticationError, RateLimitError
from pydantic import SecretStr

from app.agent import OUTPUT_TRUNCATED
from app.errors import ServiceError
from app.provider import ENDPOINT, OpenAIChatModel
from app.settings import ConfigurationError, Settings, load_settings
from app.telemetry import Telemetry


def test_named_settings_no_expansion_and_environment_priority(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(
        "OPENAI_API_KEY=synthetic-${UNEXPANDED}\nOPENAI_MODEL=gpt-5.6-sol\nPORT=9090\nUNKNOWN=ignored\n"
    )
    settings = load_settings(tmp_path, {"PORT": "9091", "UNKNOWN": "other"})
    assert settings.openai_key.get_secret_value() == "synthetic-${UNEXPANDED}"
    assert "synthetic" not in repr(settings)
    assert settings.port == 9091
    assert settings.model == "gpt-5.6-sol"
    assert settings.host == "127.0.0.1"


@pytest.mark.parametrize(
    "overrides",
    [
        {},
        {"OPENAI_API_KEY": ""},
        {"OPENAI_API_KEY": "synthetic\nprivate"},
        {"OPENAI_API_KEY": "synthetic", "PORT": "0"},
        {"OPENAI_API_KEY": "synthetic", "OPENAI_MODEL": "https://private.example"},
        {"OPENAI_API_KEY": "synthetic", "A1_MAX_TURNS": "10000000"},
        {"OPENAI_API_KEY": "synthetic", "HOST": "example.invalid"},
        {"OPENAI_API_KEY": "synthetic", "A1_REQUEST_TIMEOUT_SECONDS": "1"},
    ],
)
def test_invalid_settings_fail_without_value_disclosure(
    tmp_path: Path, overrides: dict[str, str]
) -> None:
    with pytest.raises(ConfigurationError) as failure:
        load_settings(tmp_path, overrides)
    assert "synthetic" not in str(failure.value)
    assert "private.example" not in str(failure.value)


def test_symbolic_settings_and_logs_rejected(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.write_text("OPENAI_API_KEY=synthetic")
    (tmp_path / ".env").symlink_to(target)
    with pytest.raises(ConfigurationError):
        load_settings(tmp_path, {})
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "events.jsonl").symlink_to(target)
    with pytest.raises(ValueError):
        Telemetry("instance", "gpt-5.6-sol", logs)
    assert target.read_text() == "OPENAI_API_KEY=synthetic"


@pytest.mark.asyncio
async def test_provider_explicit_settings_and_client_cleanup() -> None:
    response = AIMessage(content="A safe answer", response_metadata={"status": "completed"})
    fake = AsyncMock()
    fake.ainvoke.return_value = response
    with patch("app.provider.ChatOpenAI", return_value=fake) as factory:
        provider = await OpenAIChatModel.create(Settings(openai_key=SecretStr("synthetic")))
        kwargs = factory.call_args.kwargs
        assert kwargs["base_url"] == ENDPOINT
        assert kwargs["use_responses_api"] is True
        assert kwargs["store"] is False
        assert kwargs["use_previous_response_id"] is False
        assert kwargs["max_retries"] == 0
        assert kwargs["reasoning_effort"] == "none"
        assert kwargs["cache"] is False
        assert await provider.complete([HumanMessage(content="test")]) is response
        assert not kwargs["http_async_client"].is_closed
        assert not kwargs["http_client"].is_closed
        await provider.aclose()
        assert kwargs["http_async_client"].is_closed
        assert kwargs["http_client"].is_closed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kind,expected",
    [
        (APITimeoutError, 504),
        (APIConnectionError, 503),
        (AuthenticationError, 503),
        (RateLimitError, 503),
    ],
)
async def test_provider_error_categories_hide_raw_details(
    kind: type[Exception], expected: int
) -> None:
    request = httpx.Request("POST", "https://example.invalid")
    if kind in (APITimeoutError, APIConnectionError):
        error = kind(request=request)
    else:
        error = kind(
            "SYNTHETIC_PRIVATE_RESPONSE",
            response=httpx.Response(401, request=request),
            body={"private": "value"},
        )
    fake = AsyncMock()
    fake.ainvoke.side_effect = error
    with patch("app.provider.ChatOpenAI", return_value=fake):
        provider = await OpenAIChatModel.create(Settings(openai_key=SecretStr("synthetic")))
        try:
            with pytest.raises(ServiceError) as caught:
                await provider.complete([HumanMessage(content="test")])
            assert caught.value.status_code == expected
            assert "SYNTHETIC_PRIVATE_RESPONSE" not in str(caught.value)
        finally:
            await provider.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "metadata",
    [
        {"status": "incomplete"},
        {"status": "completed", "incomplete_details": {"reason": "max_output_tokens"}},
    ],
)
async def test_incomplete_provider_response_is_not_success(metadata: dict[str, object]) -> None:
    fake = AsyncMock()
    fake.ainvoke.return_value = AIMessage(content="Partial answer", response_metadata=metadata)
    with patch("app.provider.ChatOpenAI", return_value=fake):
        provider = await OpenAIChatModel.create(Settings(openai_key=SecretStr("synthetic")))
        try:
            with pytest.raises(ServiceError) as error:
                await provider.complete([HumanMessage(content="test")])
            assert error.value.code == "incomplete_model_response"
        finally:
            await provider.aclose()


@pytest.mark.parametrize(
    "configured,tokens,characters",
    [
        (None, None, None),
        ("", None, None),
        ("64", 64, 12000),
        ("512", 512, 12000),
        ("2048", 2048, 16384),
        ("32768", 32768, 262144),
    ],
)
def test_output_budget_default_range_and_answer_limit(
    tmp_path: Path, configured: str | None, tokens: int | None, characters: int | None
) -> None:
    environment = {"OPENAI_API_KEY": "synthetic"}
    if configured is not None:
        environment["A1_MAX_OUTPUT_TOKENS"] = configured
    loaded = load_settings(tmp_path, environment)
    assert loaded.max_output_tokens == tokens
    assert loaded.max_response_chars == characters


@pytest.mark.parametrize("configured", ["63", "32769", "unlimited"])
def test_output_budget_outside_range_is_rejected(tmp_path: Path, configured: str) -> None:
    with pytest.raises(ConfigurationError):
        load_settings(tmp_path, {"OPENAI_API_KEY": "synthetic", "A1_MAX_OUTPUT_TOKENS": configured})


def test_production_defaults_have_no_call_budget_and_longer_deadlines(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(
        "OPENAI_API_KEY=synthetic\nA1_MAX_OUTPUT_TOKENS=512\nA1_MAX_TOOL_CALLS=3\n"
    )
    pinned = load_settings(tmp_path, {})
    assert (pinned.max_output_tokens, pinned.max_tool_calls) == (512, 3)
    cleared = load_settings(tmp_path, {"A1_MAX_OUTPUT_TOKENS": "", "A1_MAX_TOOL_CALLS": ""})
    assert cleared.max_output_tokens is None and cleared.max_tool_calls is None
    defaults = load_settings(tmp_path / "absent", {"OPENAI_API_KEY": "synthetic"})
    assert defaults.max_tool_calls is None and defaults.max_model_calls is None
    assert (defaults.model_timeout_seconds, defaults.request_timeout_seconds) == (120, 180)


@pytest.mark.parametrize(
    "overrides,valid",
    [
        ({"A1_MAX_TOOL_CALLS": "8"}, True),
        ({"A1_MAX_MODEL_CALLS": "2"}, True),
        ({"A1_MAX_TOOL_CALLS": "3", "A1_MAX_MODEL_CALLS": "4"}, True),
        ({"A1_MAX_TOOL_CALLS": "3", "A1_MAX_MODEL_CALLS": "3"}, False),
        ({"A1_MAX_TOOL_CALLS": "0"}, False),
        ({"A1_MAX_MODEL_CALLS": "66"}, False),
        ({"A1_MODEL_TIMEOUT_SECONDS": "301"}, False),
        ({"A1_REQUEST_TIMEOUT_SECONDS": "601"}, False),
        ({"A1_MODEL_TIMEOUT_SECONDS": "300", "A1_REQUEST_TIMEOUT_SECONDS": "200"}, False),
    ],
)
def test_explicit_call_budgets_and_deadlines_stay_validated(
    tmp_path: Path, overrides: dict[str, str], valid: bool
) -> None:
    environment = {"OPENAI_API_KEY": "synthetic", **overrides}
    if valid:
        load_settings(tmp_path, environment)
    else:
        with pytest.raises(ConfigurationError):
            load_settings(tmp_path, environment)


BUDGET_STOP = {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}}


@pytest.mark.asyncio
async def test_budget_truncated_text_is_marked_for_labeling() -> None:
    reply = AIMessage(
        content=[{"type": "text", "text": "A long partial"}], response_metadata=BUDGET_STOP
    )
    fake = AsyncMock()
    fake.ainvoke.return_value = reply
    with patch("app.provider.ChatOpenAI", return_value=fake):
        provider = await OpenAIChatModel.create(Settings(openai_key=SecretStr("synthetic")))
        try:
            marked = await provider.complete([HumanMessage(content="test")])
        finally:
            await provider.aclose()
    assert marked.response_metadata[OUTPUT_TRUNCATED] is True
    assert marked.response_metadata["incomplete_details"] == {"reason": "max_output_tokens"}
    assert marked.content == reply.content
    assert OUTPUT_TRUNCATED not in reply.response_metadata


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply",
    [
        AIMessage(
            content="Partial",
            tool_calls=[{"name": "tavily_search", "args": {"query": "x"}, "id": "call_1"}],
            response_metadata=BUDGET_STOP,
        ),
        AIMessage(
            content="Partial",
            invalid_tool_calls=[
                {
                    "type": "invalid_tool_call",
                    "name": "tavily_search",
                    "args": '{"query": "x',
                    "id": "call_1",
                    "error": "Unterminated string",
                }
            ],
            response_metadata=BUDGET_STOP,
        ),
        AIMessage(content="  ", response_metadata=BUDGET_STOP),
        AIMessage(
            content="Partial",
            response_metadata={
                "status": "incomplete",
                "incomplete_details": {"reason": "content_filter"},
            },
        ),
    ],
    ids=["tool-call", "cut-off-tool-call", "empty-text", "content-filter"],
)
async def test_other_incomplete_responses_remain_failures(reply: AIMessage) -> None:
    fake = AsyncMock()
    fake.ainvoke.return_value = reply
    with patch("app.provider.ChatOpenAI", return_value=fake):
        provider = await OpenAIChatModel.create(Settings(openai_key=SecretStr("synthetic")))
        try:
            with pytest.raises(ServiceError) as error:
                await provider.complete([HumanMessage(content="test")])
            assert error.value.code == "incomplete_model_response"
            assert error.value.status_code == 502
        finally:
            await provider.aclose()


def test_rotated_metadata_logs_remain_private(tmp_path: Path) -> None:
    from app.telemetry import PrivateRotatingHandler

    handler = PrivateRotatingHandler(tmp_path / "events.jsonl", maxBytes=64, backupCount=2)
    try:
        handler.doRollover()
        assert (tmp_path / "events.jsonl").stat().st_mode & 0o777 == 0o600
        assert (tmp_path / "events.jsonl.1").stat().st_mode & 0o777 == 0o600
    finally:
        handler.close()


def test_model_identifier_bound_and_filesystem_error_sanitization(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError):
        load_settings(tmp_path, {"OPENAI_API_KEY": "synthetic", "OPENAI_MODEL": "o1" + "0" * 1000})
    with patch.object(Path, "is_symlink", side_effect=OSError("SYNTHETIC_PRIVATE_PATH")):
        with pytest.raises(ConfigurationError) as error:
            load_settings(tmp_path, {})
        assert "SYNTHETIC_PRIVATE_PATH" not in str(error.value)


@pytest.mark.asyncio
async def test_provider_initialization_failure_closes_both_clients() -> None:
    sync_client = httpx.Client(trust_env=False)
    async_client = httpx.AsyncClient(trust_env=False)
    try:
        with (
            patch("app.provider.httpx.Client", return_value=sync_client),
            patch("app.provider.httpx.AsyncClient", return_value=async_client),
            patch(
                "app.provider.ChatOpenAI",
                side_effect=ValueError("Synthetic initialization failure"),
            ),
        ):
            with pytest.raises(ValueError, match="Synthetic initialization failure"):
                await OpenAIChatModel.create(Settings(openai_key=SecretStr("synthetic")))
        assert sync_client.is_closed
        assert async_client.is_closed
    finally:
        await async_client.aclose()
        sync_client.close()


@pytest.mark.asyncio
async def test_second_client_initialization_failure_closes_first_client() -> None:
    sync_client = httpx.Client(trust_env=False)
    try:
        with (
            patch("app.provider.httpx.Client", return_value=sync_client),
            patch(
                "app.provider.httpx.AsyncClient",
                side_effect=RuntimeError("Synthetic client failure"),
            ),
            patch("app.provider.ChatOpenAI") as model_factory,
        ):
            with pytest.raises(RuntimeError, match="Synthetic client failure"):
                await OpenAIChatModel.create(Settings(openai_key=SecretStr("synthetic")))
        assert sync_client.is_closed
        model_factory.assert_not_called()
    finally:
        sync_client.close()
