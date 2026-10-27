"""Keep credentials out of traces, state, and logs (SEC-01, SEC-03; check T-SEC-03).

Three layers:

1. `Redactor` replaces every configured secret value with a marker and strips
   credential query parameters (such as `tavilyApiKey`) from any URL in a string.
   Every trace payload passes through it before it leaves a node.
2. `quiet_http_loggers()` turns off the HTTP client and MCP client loggers. The
   `httpx` logger prints each request URL at INFO, and the MCP Streamable HTTP
   client prints its endpoint URL at DEBUG; the Tavily URL carries the key.
3. `install_log_redaction()` adds a filter to the root handlers that scrubs any
   record that still reaches them.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping
from typing import Any, Final
from urllib.parse import parse_qsl, urlsplit

from src.config import Settings, redact_url

REDACTED: Final = "[redacted]"
# Loggers that would print request URLs or connection details.
HTTP_LOGGERS: Final = ("httpx", "httpcore", "mcp")
_URL = re.compile(r"https?://[^\s'\"<>()\[\]{}]+")
# Query parameter names that carry credentials, matched exactly (case-insensitive), so
# ordinary parameters such as author= or keyword= are kept (review finding).
CREDENTIAL_PARAMS: Final = frozenset(
    {
        "tavilyapikey",
        "apikey",
        "api_key",
        "api-key",
        "key",
        "token",
        "access_token",
        "accesstoken",
        "auth",
        "authorization",
        "secret",
        "client_secret",
        "password",
        "sig",
        "signature",
    }
)
_CREDENTIAL_ASSIGNMENT = re.compile(
    r"((?:tavily)?api[-_]?key|access[-_]?token|secret)=([^&\s'\"]+)", re.IGNORECASE
)
MAX_STRING_CHARS: Final = 20_000


def secrets_from(settings: Settings) -> list[str]:
    """Every configured credential value. Used only to scrub output, never logged."""
    values = [
        settings.openai_api_key,
        settings.anthropic_api_key,
        settings.google_api_key,
        settings.tavily_api_key,
    ]
    return [value.get_secret_value() for value in values if value is not None]


def _scrub_url(match: re.Match[str]) -> str:
    url = match.group(0)
    try:
        query = urlsplit(url).query
        if query and any(
            name.lower() in CREDENTIAL_PARAMS
            for name, _ in parse_qsl(query, keep_blank_values=True)
        ):
            return redact_url(url)
        return url
    except ValueError:
        # A URL that urlsplit rejects (for example fullwidth punctuation in the host,
        # ADR 0039) keeps only its scheme and host text, never its query or user info.
        head = url.split("?", 1)[0].split("#", 1)[0]
        scheme, _, rest = head.partition("://")
        host = rest.split("/", 1)[0].rpartition("@")[2]
        return f"{scheme}://{host}/[redacted]" if host else REDACTED


class Redactor:
    """Remove secret values and credential URL parameters from any JSON-like value."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        # Longest first, so a secret that contains another is replaced whole.
        self._secrets = sorted({s for s in secrets if len(s) >= 4}, key=len, reverse=True)

    def scrub(self, value: str) -> str:
        """Remove secrets and credential URL parameters, without the length cap.

        Used on whole texts before they are cut into pieces, so a secret can never
        be split across two pieces (ADR 0039)."""
        # URLs first, so a credential query is dropped whole rather than masked.
        value = _URL.sub(_scrub_url, value)
        for secret in self._secrets:
            if secret in value:
                value = value.replace(secret, REDACTED)
        return _CREDENTIAL_ASSIGNMENT.sub(lambda m: f"{m.group(1)}={REDACTED}", value)

    def text(self, value: str) -> str:
        value = self.scrub(value)
        if len(value) > MAX_STRING_CHARS:
            value = value[:MAX_STRING_CHARS] + f"... [{len(value) - MAX_STRING_CHARS} chars cut]"
        return value

    def value(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, Mapping):
            return {str(k): self.value(v) for k, v in value.items()}
        if isinstance(value, list | tuple | set | frozenset):
            return [self.value(item) for item in value]
        if value is None or isinstance(value, bool | int | float):
            return value
        return self.text(str(value))


class _RedactingFilter(logging.Filter):
    def __init__(self, redactor: Redactor) -> None:
        super().__init__("a2-redaction")
        self.redactor = redactor

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        cleaned = self.redactor.text(message)
        if cleaned != message:
            record.msg, record.args = cleaned, None
        if record.exc_info:
            # Exception text can carry request URLs. If it holds anything the
            # redactor would change, keep only the exception class name.
            text = logging.Formatter().formatException(record.exc_info)
            if self.redactor.text(text) != text:
                exc_type = record.exc_info[0]
                name = exc_type.__name__ if exc_type else "error"
                record.msg = f"{record.getMessage()} ({name}; details redacted)"
                record.args, record.exc_info, record.exc_text = None, None, None
        return True


def quiet_http_loggers() -> None:
    """Turn off HTTP and MCP client logging; their records can contain the Tavily URL."""
    for name in HTTP_LOGGERS:
        logging.getLogger(name).setLevel(logging.CRITICAL + 1)


def install_log_redaction(redactor: Redactor) -> None:
    """Scrub every record that reaches a root handler. Safe to call more than once."""
    for handler in logging.getLogger().handlers:
        if not any(isinstance(f, _RedactingFilter) for f in handler.filters):
            handler.addFilter(_RedactingFilter(redactor))
