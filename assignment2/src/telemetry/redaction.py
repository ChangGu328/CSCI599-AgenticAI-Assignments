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
# Characters that end a URL's authority; a non-ASCII character whose NFKC form holds one
# makes urlsplit reject the URL (ADR 0039).
_AUTHORITY_DELIMITERS: Final = frozenset("/?#@:")
# Every non-ASCII code point whose NFKC form holds an authority delimiter (Unicode
# 15.1, Python 3.13), such as U+FF1A and U+FF1F; tests/app/test_m6_url_chain_scrub.py
# recomputes the set. A URL's authority ends at one of them, as in Chinese or Japanese
# text where a fullwidth colon or question mark follows the host directly.
_AUTHORITY_STOPS: Final = "".join(
    map(
        chr,
        (
            0x2047, 0x2048, 0x2049, 0x2100, 0x2101, 0x2105, 0x2106, 0x2A74, 0xFE13, 0xFE16,
            0xFE55, 0xFE56, 0xFE5F, 0xFE6B, 0xFF03, 0xFF0F, 0xFF1A, 0xFF1F, 0xFF20,
        ),
    )
)  # fmt: skip
# One linear scan: the authority stops at "/", "?", "#", or one of those characters;
# only an authority that ended at "/", "?", or "#" continues with a path, query, or
# fragment. The rest of the text is then scanned for the next URL, so a long run of
# chained URLs never recurses (review finding B6).
_URL = re.compile(
    rf"https?://[^\s'\"<>()\[\]{{}}/?#{re.escape(_AUTHORITY_STOPS)}]*"
    rf"(?:[/?#][^\s'\"<>()\[\]{{}}]*)?"
)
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
# A value that starts with "[" is skipped: it is a marker this redactor wrote, or a
# piece of one cut by streaming, so re-redacting a piece never splits a marker
# (final-review R2, ADR 0040).
_CREDENTIAL_ASSIGNMENT = re.compile(
    r"((?:tavily)?api[-_]?key|access[-_]?token|secret)=(?!\[)([^&\s'\"]+)", re.IGNORECASE
)
MAX_STRING_CHARS: Final = 20_000
# Message fields besides `content` that can carry text (LangChain message classes).
MESSAGE_TEXT_FIELDS: Final = (
    "additional_kwargs",
    "response_metadata",
    "tool_calls",
    "invalid_tool_calls",
)
# A run of at least this many characters that matches the start of a configured secret
# is masked too, so a key that a model's output cut short never shows (final-review C1,
# ADR 0040). No ordinary text matches 12 characters of a key.
PARTIAL_SECRET_CHARS: Final = 12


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
    return _scrub_url_text(match.group(0))


def _scrub_url_text(url: str) -> str:
    try:
        query = urlsplit(url).query
        if query and any(
            name.lower() in CREDENTIAL_PARAMS
            for name, _ in parse_qsl(query, keep_blank_values=True)
        ):
            return redact_url(url)
        return url
    except ValueError:
        return _unsplittable(url)


def _unsplittable(url: str) -> str:
    """A URL that urlsplit rejects (ADR 0039; final-review R1, ADR 0040).

    A fullwidth character such as U+FF1F or U+FF1A right after the host no longer
    gets here: `_URL` already ends the URL at it, so ordinary text after it is kept
    and scanned for further URLs (review finding B6). For any other cause only the
    scheme and host text are kept, never the query or user info, and a marker shows
    that something was removed."""
    scheme, _, rest = url.partition("://")
    host = rest.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].rpartition("@")[2]
    kept = f"{scheme}://{host}"
    if kept == url:
        return url
    return f"{kept}/{REDACTED}" if host else REDACTED


class Redactor:
    """Remove secret values and credential URL parameters from any JSON-like value."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        # Longest first, so a secret that contains another is replaced whole.
        self._secrets = sorted({s for s in secrets if len(s) >= 4}, key=len, reverse=True)

    @property
    def secrets(self) -> tuple[str, ...]:
        """The configured secret values (never logged or traced)."""
        return tuple(self._secrets)

    def replace_secrets(self, value: str, *, partial: bool = True) -> str:
        """Mask every configured secret, and (unless `partial` is False) every long
        start of one (C1)."""
        for secret in self._secrets:
            if secret in value:
                value = value.replace(secret, REDACTED)
        if not partial:
            return value
        for secret in self._secrets:
            if len(secret) <= PARTIAL_SECRET_CHARS:
                continue
            if secret[:PARTIAL_SECRET_CHARS] not in value:
                continue
            for size in range(len(secret) - 1, PARTIAL_SECRET_CHARS - 1, -1):
                if secret[:size] in value:
                    value = value.replace(secret[:size], REDACTED)
        return value

    def scrub(self, value: str) -> str:
        """Remove secrets and credential URL parameters, without the length cap.

        Used on whole texts before they are cut into pieces, so a secret can never
        be split across two pieces (ADR 0039)."""
        # URLs first, so a credential query is dropped whole rather than masked.
        value = self.replace_secrets(_URL.sub(_scrub_url, value))
        return _CREDENTIAL_ASSIGNMENT.sub(lambda m: f"{m.group(1)}={REDACTED}", value)

    def deep_scrub(self, value: Any) -> Any:
        """A copy of `value` with every string scrubbed (no length cap), through dicts,
        lists, tuples, and messages; other objects are returned unchanged.

        Used on conversation state before it is stored, so a credential that reached
        an answer, an agent result, or a tool output is never checkpointed (ADR 0040
        P15). A message's content and every field that carries text besides it are
        scrubbed: the stored answer keeps its citations (web titles and URLs) in
        `additional_kwargs` (review findings B3, B8)."""
        if isinstance(value, str):
            return self.scrub(value)
        if isinstance(value, Mapping):
            return {k: self.deep_scrub(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.deep_scrub(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self.deep_scrub(item) for item in value)
        content = getattr(value, "content", None)
        if isinstance(content, str | list) and callable(getattr(value, "model_copy", None)):
            update = {
                name: self.deep_scrub(getattr(value, name))
                for name in MESSAGE_TEXT_FIELDS
                if getattr(value, name, None)
            }
            return value.model_copy(update={**update, "content": self.deep_scrub(content)})
        return value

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
