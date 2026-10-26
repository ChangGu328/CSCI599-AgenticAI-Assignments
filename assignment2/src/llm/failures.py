"""Classify LLM call failures without ever keeping raw provider messages.

Provider error messages can echo request details (for example part of a rejected
API key), so a failure record keeps only our own fixed text, the exception class
name, and the HTTP status. Refusals arrive as successful responses and are
detected from response metadata.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal

from langchain_core.exceptions import (
    ContextOverflowError,
    ModelAPIError,
    ModelAuthenticationError,
    ModelConnectionError,
    ModelInvalidRequestError,
    ModelNotFoundError,
    ModelPermissionDeniedError,
    ModelRateLimitError,
    ModelTimeoutError,
    OutputParserException,
)
from pydantic import ValidationError

from src.config import Provider

FailureKind = Literal[
    "timeout",
    "rate_limit",
    "server_error",
    "connection",
    "auth",
    "not_found",
    "configuration",
    "bad_request",
    "context_overflow",
    "refusal",
    "invalid_output",
    "empty_response",
    "deadline",
    "unknown",
]

# Failures that say something about the provider's health open its circuit.
# Request-specific failures (a refusal, invalid output, a rejected request) still
# trigger fallback, but they do not count against the provider.
CIRCUIT_KINDS: Final[frozenset[str]] = frozenset(
    {
        "timeout",
        "rate_limit",
        "server_error",
        "connection",
        "auth",
        "not_found",
        "configuration",
        "unknown",
    }
)

FAILURE_TEXT: Final[dict[str, str]] = {
    "timeout": "timed out",
    "rate_limit": "was rate limited (HTTP 429)",
    "server_error": "reported a server error",
    "connection": "could not be reached",
    "auth": "rejected the credentials",
    "not_found": "did not find the model",
    "configuration": "is not configured",
    "bad_request": "rejected the request as invalid",
    "context_overflow": "rejected the prompt as too long",
    "refusal": "refused the request",
    "invalid_output": "returned output that did not match the schema",
    "empty_response": "returned an empty response",
    "deadline": "was not tried because the turn deadline was reached",
    "unknown": "failed with an unexpected error",
}

# Gemini finish reasons that mean the response was blocked rather than completed.
GEMINI_BLOCKED_FINISH: Final[frozenset[str]] = frozenset(
    {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION", "IMAGE_SAFETY"}
)


@dataclass(frozen=True)
class AttemptFailure:
    """A sanitized description of one failed attempt."""

    kind: FailureKind
    error_type: str
    status_code: int | None = None
    detail: str = ""

    @property
    def counts_toward_circuit(self) -> bool:
        return self.kind in CIRCUIT_KINDS

    def describe(self) -> str:
        text = FAILURE_TEXT[self.kind]
        if self.detail:
            text = f"{text} ({self.detail})"
        return text


class ProviderRefusal(Exception):
    """The provider answered with a refusal or a safety block instead of content."""

    def __init__(self, marker: str) -> None:
        super().__init__(marker)
        self.marker = marker


class EmptyResponse(Exception):
    """The provider returned no text and no tool calls."""


class InvalidStructuredOutput(Exception):
    """Structured output was missing or did not validate against the schema."""


class AttemptTimeout(TimeoutError):
    """Our own per-attempt timeout expired."""

    def __init__(self, phase: Literal["first_output", "call"], seconds: float) -> None:
        super().__init__(f"{phase} timeout after {seconds:g} s")
        self.phase = phase
        self.seconds = seconds


class ProviderNotConfigured(Exception):
    """No credential is configured for the provider."""


def _status(exc: BaseException) -> int | None:
    for name in ("status_code", "code"):
        value = getattr(exc, name, None)
        if isinstance(value, int) and 100 <= value <= 599:
            return value
    return None


def classify_exception(exc: BaseException) -> AttemptFailure:
    """Map an exception from a model call to a failure kind."""
    name = type(exc).__name__
    status = _status(exc)
    if isinstance(exc, AttemptTimeout):
        phase = "before the first output" if exc.phase == "first_output" else "for the call"
        return AttemptFailure("timeout", name, None, f"{exc.seconds:g} s {phase}")
    if isinstance(exc, ProviderRefusal):
        return AttemptFailure("refusal", name, None, exc.marker)
    if isinstance(exc, EmptyResponse):
        return AttemptFailure("empty_response", name)
    if isinstance(exc, InvalidStructuredOutput | OutputParserException | ValidationError):
        return AttemptFailure("invalid_output", name)
    if isinstance(exc, ProviderNotConfigured):
        return AttemptFailure("configuration", name)
    if "Refusal" in name:
        return AttemptFailure("refusal", name, status, "structured output refusal")
    if isinstance(exc, ModelTimeoutError | TimeoutError) or "Timeout" in name:
        return AttemptFailure("timeout", name, status, "provider client timeout")
    if isinstance(exc, ModelRateLimitError) or status == 429:
        return AttemptFailure("rate_limit", name, status)
    if isinstance(exc, ModelAuthenticationError | ModelPermissionDeniedError) or status in (
        401,
        403,
    ):
        return AttemptFailure("auth", name, status)
    if isinstance(exc, ModelNotFoundError) or status == 404:
        return AttemptFailure("not_found", name, status)
    if isinstance(exc, ContextOverflowError):
        return AttemptFailure("context_overflow", name, status)
    if isinstance(exc, ModelInvalidRequestError) or (status is not None and 400 <= status < 500):
        return AttemptFailure("bad_request", name, status)
    if isinstance(exc, ModelAPIError) or (status is not None and status >= 500):
        return AttemptFailure("server_error", name, status)
    if isinstance(exc, ModelConnectionError) or "Connection" in name:
        return AttemptFailure("connection", name, status)
    return AttemptFailure("unknown", name, status)


def refusal_marker(provider: Provider, message: Any) -> str | None:
    """Return a short refusal description if a response or chunk is a refusal."""
    metadata: Mapping[str, Any] = getattr(message, "response_metadata", None) or {}
    if provider == "anthropic":
        if metadata.get("stop_reason") == "refusal":
            details = metadata.get("stop_details") or {}
            category = details.get("category") if isinstance(details, Mapping) else None
            suffix = f", category {category}" if isinstance(category, str) else ""
            return f"Anthropic stop_reason refusal{suffix}"
        return None
    if provider == "openai":
        extra: Mapping[str, Any] = getattr(message, "additional_kwargs", None) or {}
        if extra.get("refusal"):
            return "OpenAI refusal"
        return None
    finish = metadata.get("finish_reason")
    if isinstance(finish, str) and finish in GEMINI_BLOCKED_FINISH:
        return f"Gemini finish_reason {finish}"
    feedback = metadata.get("prompt_feedback") or {}
    block = feedback.get("block_reason") if isinstance(feedback, Mapping) else None
    if block not in (None, 0, "", "BLOCK_REASON_UNSPECIFIED"):
        return "Gemini prompt blocked"
    return None
