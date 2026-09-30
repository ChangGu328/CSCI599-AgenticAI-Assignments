"""Explicit local settings; credentials and unknown environment values stay private."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values
from pydantic import SecretStr

ROOT = Path(__file__).resolve().parents[1]
MODEL_PATTERN = re.compile(
    r"(?:gpt-[A-Za-z0-9][A-Za-z0-9._-]{0,95}|o[1-9][0-9]*(?:-[A-Za-z0-9._-]+)?)"
)
QUERY_MAX_CHARS = 4096
BODY_MAX_BYTES = 32768
# Final answers stay bounded, with generous headroom for long URL or code tokens.
MIN_RESPONSE_CHARS = 12000
RESPONSE_CHARS_PER_OUTPUT_TOKEN = 8


class ConfigurationError(ValueError):
    """Configuration failure with a static, non-sensitive explanation."""


@dataclass(frozen=True)
class Settings:
    """Only public options appear in repr; programmatic injection supports offline tests."""

    openai_key: SecretStr = field(repr=False)
    model: str = "gpt-5.6-sol"
    host: str = "127.0.0.1"
    port: int = 8080
    max_sessions: int = 128
    max_turns: int = 32
    max_concurrent_requests: int = 8
    max_output_tokens: int = 2048
    model_timeout_seconds: float = 45
    request_timeout_seconds: float = 60
    tavily_key: SecretStr | None = field(default=None, repr=False)
    mcp_mode: str = "all"
    max_tool_calls: int = 3
    max_model_calls: int = 4

    @property
    def max_response_chars(self) -> int:
        """Keep the final-answer limit consistent with the configured output budget."""
        return max(MIN_RESPONSE_CHARS, RESPONSE_CHARS_PER_OUTPUT_TOKEN * self.max_output_tokens)


def _local_values(root: Path) -> Mapping[str, str | None]:
    path = root / ".env"
    local: Mapping[str, str | None] = {}
    try:
        if path.is_symlink():
            raise ConfigurationError("The local settings file must not be a symbolic link.")
        if path.exists():
            if not path.is_file() or path.stat().st_size > 65536:
                raise ConfigurationError("The local settings file is invalid or too large.")
            local = dotenv_values(path, interpolate=False)
    except (OSError, UnicodeError):
        raise ConfigurationError("The local settings file could not be read.") from None
    return local


def _optional_credential(value: str) -> SecretStr | None:
    value = value.strip()
    if not value:
        return None
    if len(value) > 4096 or any(ord(c) < 33 or ord(c) > 126 for c in value):
        raise ConfigurationError("A configured credential is invalid.")
    return SecretStr(value)


def load_tavily_key(
    root: Path = ROOT, environment: Mapping[str, str] | None = None
) -> SecretStr | None:
    """Load a named credential for protocol probes without requiring OpenAI access."""
    environment = os.environ if environment is None else environment
    local = _local_values(root)
    return _optional_credential(
        environment.get("TAVILY_API_KEY", local.get("TAVILY_API_KEY") or "")
    )


def load_settings(root: Path = ROOT, environment: Mapping[str, str] | None = None) -> Settings:
    """Load named values only; environment overrides .env without interpolation."""
    environment = os.environ if environment is None else environment
    local = _local_values(root)

    def value(name: str, default: str = "") -> str:
        return environment.get(name, local.get(name) or default).strip()

    def integer(name: str, default: int, low: int, high: int) -> int:
        raw = value(name, str(default))
        if not re.fullmatch(r"[0-9]{1,6}", raw) or not low <= int(raw) <= high:
            raise ConfigurationError("A numeric runtime setting is outside its allowed range.")
        return int(raw)

    key = value("OPENAI_API_KEY")
    if not key or len(key) > 4096 or any(ord(c) < 33 or ord(c) > 126 for c in key):
        raise ConfigurationError("Set a valid OPENAI_API_KEY in the local environment or .env.")
    model = value("OPENAI_MODEL", "gpt-5.6-sol")
    if len(model) > 100 or not MODEL_PATTERN.fullmatch(model):
        raise ConfigurationError("The configured model identifier is invalid.")
    host = value("HOST", "127.0.0.1")
    if host not in {"127.0.0.1", "0.0.0.0", "::1"}:
        raise ConfigurationError("HOST must be a supported local bind address.")
    model_timeout = integer("A1_MODEL_TIMEOUT_SECONDS", 45, 1, 60)
    request_timeout = integer("A1_REQUEST_TIMEOUT_SECONDS", 60, 1, 90)
    if request_timeout < model_timeout:
        raise ConfigurationError("The request deadline must cover the model timeout.")
    mode = value("A1_MCP_MODE", "all")
    if mode not in {"all", "local", "off"}:
        raise ConfigurationError("A1_MCP_MODE must be all, local, or off.")
    max_tool_calls = integer("A1_MAX_TOOL_CALLS", 3, 1, 6)
    max_model_calls = integer("A1_MAX_MODEL_CALLS", 4, 2, 7)
    if max_model_calls < max_tool_calls + 1:
        raise ConfigurationError("The model call limit must allow final synthesis after tools.")
    return Settings(
        openai_key=SecretStr(key),
        model=model,
        host=host,
        port=integer("PORT", 8080, 1, 65535),
        max_sessions=integer("A1_MAX_SESSIONS", 128, 1, 256),
        max_turns=integer("A1_MAX_TURNS", 32, 1, 64),
        max_concurrent_requests=integer("A1_MAX_CONCURRENT_REQUESTS", 8, 1, 16),
        max_output_tokens=integer("A1_MAX_OUTPUT_TOKENS", 2048, 64, 2048),
        model_timeout_seconds=float(model_timeout),
        request_timeout_seconds=float(request_timeout),
        tavily_key=_optional_credential(value("TAVILY_API_KEY")),
        mcp_mode=mode,
        max_tool_calls=max_tool_calls,
        max_model_calls=max_model_calls,
    )
