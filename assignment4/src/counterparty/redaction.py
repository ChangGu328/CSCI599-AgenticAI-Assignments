"""Redaction of what counterparty writes to its trace and frame capture (plan Section 6, redaction layer).

Bank numbers are masked: a run of 9 or more digits that does not follow a letter, a digit or a hyphen
(routing numbers have 9 digits, account numbers more; ledger identifiers such as PO-23756782 keep theirs).
A value under a key that names a credential (authorization, password, a bearer value) is replaced whole.
Each replacement leaves a marker with the JSON path, so the frame panel can show where text was masked.
This module is counterparty's own: desk redacts its copy with its own code, and the two copies of a
request are compared by the digest of the exact bytes, not by the redacted text (ADR 0091, item 9).

The service process is guarded too (check T-SAFE-06): harden() installs a log record factory and a handler
filter that redact every log record (uvicorn's access and error loggers included) of the database password,
the vendor tokens, credential shapes and bank numbers; it adds a handler of unexpected errors that answers a
fixed text; and it passes the health and status pages and every 5xx answer through the same redaction. The
A2A endpoints are left byte for byte as they are, since desk digests what it received.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Awaitable, Callable, Mapping, MutableMapping
from typing import Any

BANK_NUMBER = re.compile(r"(?<![A-Za-z0-9-])[0-9]{9,}", re.ASCII)
BANK_MASK = "[masked: bank number]"
CREDENTIAL_KEYS = frozenset({"authorization", "password", "bearer", "api_key", "x-serverless-authorization"})
CREDENTIAL_MASK = "[removed: credential]"


def redact_text(text: str) -> tuple[str, int]:
    """The text with every bank number masked, and how many were masked."""
    masked, count = BANK_NUMBER.subn(BANK_MASK, text)
    return masked, count


def redact(value: Any, path: str = "$") -> tuple[Any, list[dict[str, str]]]:
    """A copy of a JSON value with bank numbers and credentials replaced, and the markers of each replacement."""
    markers: list[dict[str, str]] = []
    if isinstance(value, str):
        masked, count = redact_text(value)
        if count:
            markers.append({"path": path, "rule": "bank_number"})
        return masked, markers
    if isinstance(value, dict):
        copy: dict[str, Any] = {}
        for key, item in value.items():
            where = f"{path}.{key}"
            if str(key).lower() in CREDENTIAL_KEYS:
                copy[key] = CREDENTIAL_MASK
                markers.append({"path": where, "rule": "credential"})
                continue
            copy[key], found = redact(item, where)
            markers.extend(found)
        return copy, markers
    if isinstance(value, list):
        items: list[Any] = []
        for index, item in enumerate(value):
            redacted, found = redact(item, f"{path}[{index}]")
            items.append(redacted)
            markers.extend(found)
        return items, markers
    return value, markers


# ---------------------------------------------------------------------------------------------------------
# The service process: logs, health and status pages, error pages (check T-SAFE-06)

SECRET_MASK = "[removed: secret]"
# A registered secret shorter than this is not searched for; the service refuses such passwords and tokens.
MIN_SECRET_LENGTH = 8
_CREDENTIAL_TEXT = (
    re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{30,}"),
    re.compile(r"(?i)\b(?:bearer|basic)\s+[A-Za-z0-9._~+/-]{8,}=*"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL),
    # The health label of the password secret (secret:database) names a dependency, not a value, and is kept.
    re.compile(
        r"(?i)(?<![A-Za-z0-9])(?!(?-i:secret:[a-z_]+)(?![A-Za-z0-9_-]))"
        r"[A-Za-z0-9_-]*(?:password|passwd|secret|token|api[_-]?key|private[_-]?key)"
        r"[\"']?\s*[:=]\s*[\"']?[^\s,;\"'}]+"
    ),
)
_URL_PASSWORD = re.compile(r"(?i)\b([a-z][a-z0-9+.-]{0,31}://[^/\s:@]*:)[^/\s@]+@")
_SECRETS: list[str] = []  # a4-cache: the secrets of this process's configuration, read again at every start


def register_secret(value: str) -> None:
    """Makes a secret value of this process known to the process redaction (logs, pages, error pages)."""
    value = value.strip()
    if len(value) >= MIN_SECRET_LENGTH and value not in _SECRETS:
        _SECRETS.append(value)
        _SECRETS.sort(key=len, reverse=True)


def secrets_from_env(env: Mapping[str, str]) -> list[str]:
    """The secret values the service reads: the database password and every vendor token, from the environment
    and from the token file that A4_VENDOR_TOKEN_FILE names."""
    from .tokens import TOKEN_VARIABLE_PREFIX, read_token_file

    merged = dict(env)
    token_file = env.get("A4_VENDOR_TOKEN_FILE", "").strip()
    if token_file:
        merged = {**read_token_file(token_file)[0], **merged}
    names = ["A4_DB_PASSWORD", *(name for name in merged if name.startswith(TOKEN_VARIABLE_PREFIX))]
    return [merged[name] for name in names if merged.get(name)]


def redact_process_text(text: str) -> str:
    """The text without the registered secrets and credential shapes, with every bank number masked."""
    for value in _SECRETS:
        text = text.replace(value, SECRET_MASK)
    for shape in _CREDENTIAL_TEXT:
        text = shape.sub(SECRET_MASK, text)
    text = _URL_PASSWORD.sub(lambda match: match.group(1) + SECRET_MASK + "@", text)
    return redact_text(text)[0]


def redact_process_value(value: Any) -> Any:
    """A JSON value with every string redacted as redact_process_text does and every credential key replaced."""
    if isinstance(value, str):
        return redact_process_text(value)
    if isinstance(value, dict):
        return {
            key: CREDENTIAL_MASK if str(key).lower() in CREDENTIAL_KEYS else redact_process_value(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact_process_value(item) for item in value]
    return value


_REDACTED_FLAG = "_a4_redacted"
_STANDARD_ATTRIBUTES = frozenset(logging.makeLogRecord({}).__dict__) | {"message", "asctime", _REDACTED_FLAG}
_TRACEBACK_FORMATTER = logging.Formatter()
ERROR_LOGGER = "counterparty.errors"
REDACTED_LOGGERS = ("", "uvicorn", "uvicorn.error", "uvicorn.access", "uvicorn.asgi")


def _redact_argument(value: Any) -> Any:
    if value is None or isinstance(value, bool | int | float):
        return value
    text = value if isinstance(value, str) else str(value)
    redacted = redact_process_text(text)
    return value if redacted == text else redacted


def _message_of(record: logging.LogRecord) -> str:
    try:
        return record.getMessage()
    except Exception:  # arguments that do not fit the message: keep both as text
        return f"{record.msg} {record.args!r}"


def redact_log_record(record: logging.LogRecord) -> logging.LogRecord:
    """Redacts the record in place, once: the arguments one by one (so that uvicorn's access formatter still finds
    them), the exception text and the stack text; when the template itself, or the message the arguments make,
    still holds something to redact, the record keeps only the whole message, redacted."""
    if getattr(record, _REDACTED_FLAG, False):
        return record
    template = record.msg if isinstance(record.msg, str) else str(record.msg)
    if redact_process_text(template) != template:
        # Redacting the template itself could remove a placeholder, so the whole message is redacted instead.
        record.msg, record.args = redact_process_text(_message_of(record)), ()
    else:
        record.msg = template
        if isinstance(record.args, Mapping):
            record.args = {key: _redact_argument(item) for key, item in record.args.items()}
        elif isinstance(record.args, tuple):
            record.args = tuple(_redact_argument(item) for item in record.args)
        message = _message_of(record)
        if redact_process_text(message) != message:
            record.msg, record.args = redact_process_text(message), ()
    if record.exc_info:
        record.exc_text = _TRACEBACK_FORMATTER.formatException(record.exc_info)
        record.exc_info = None
    if record.exc_text:
        record.exc_text = redact_process_text(record.exc_text)
    if record.stack_info:
        record.stack_info = redact_process_text(record.stack_info)
    setattr(record, _REDACTED_FLAG, True)
    return record


class RedactingLogFilter(logging.Filter):
    """A handler filter that lets every record through, redacted, its `extra` text attributes included."""

    def filter(self, record: logging.LogRecord) -> bool:
        redact_log_record(record)
        for name, value in list(record.__dict__.items()):
            if name not in _STANDARD_ATTRIBUTES and isinstance(value, str):
                record.__dict__[name] = redact_process_text(value)
        return True


LOG_FILTER = RedactingLogFilter()


class _LogState:
    previous_factory: Callable[..., logging.LogRecord] = logging.LogRecord


def _redacting_factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
    return redact_log_record(_LogState.previous_factory(*args, **kwargs))


def install_log_redaction(env: Mapping[str, str] | None = None) -> None:
    """Redacts every log record of this process from now on, with the secrets of env registered; idempotent,
    so it is called again once uvicorn has configured its handlers."""
    for value in secrets_from_env(env or {}):
        register_secret(value)
    if logging.getLogRecordFactory() is not _redacting_factory:
        _LogState.previous_factory = logging.getLogRecordFactory()
        logging.setLogRecordFactory(_redacting_factory)
    handlers = [handler for name in REDACTED_LOGGERS for handler in logging.getLogger(name).handlers]
    for handler in [*handlers, *([logging.lastResort] if logging.lastResort is not None else [])]:
        if LOG_FILTER not in handler.filters:
            handler.addFilter(LOG_FILTER)


def uninstall_log_redaction() -> None:
    """Undoes install_log_redaction and forgets the registered secrets (for tests)."""
    if logging.getLogRecordFactory() is _redacting_factory:
        logging.setLogRecordFactory(_LogState.previous_factory)
    handlers = [handler for name in REDACTED_LOGGERS for handler in logging.getLogger(name).handlers]
    for handler in [*handlers, *([logging.lastResort] if logging.lastResort is not None else [])]:
        handler.removeFilter(LOG_FILTER)
    _SECRETS.clear()


Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]
# The service's own pages; the A2A endpoints and Agent Cards are protocol bytes that desk digests as they are.
PAGE_PATHS = frozenset({"/health", "/health/live", "/status"})
SERVER_ERROR_TEXT = "the request failed with an unexpected error; it is logged with secrets and bank numbers removed"


class RedactedPages:
    """Wraps the application: the health and status pages and every 5xx answer pass through the process
    redaction before they leave (JSON as a value, HTML and text as text)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        page = scope.get("path") in PAGE_PATHS
        held: list[Message] = []
        chunks: list[bytes] = []

        async def redacting_send(message: Message) -> None:
            if message["type"] == "http.response.start" and (page or int(message.get("status", 200)) >= 500):
                held.append(message)
                return
            if message["type"] == "http.response.body" and held:
                chunks.append(bytes(message.get("body", b"")))
                if message.get("more_body", False):
                    return
                start = held.pop()
                headers = list(start.get("headers", []))
                content_type = next((v.decode("latin-1") for k, v in headers if k.lower() == b"content-type"), "")
                body = _redact_body(b"".join(chunks), content_type)
                kept = [(key, value) for key, value in headers if key.lower() != b"content-length"]
                await send({**start, "headers": [*kept, (b"content-length", str(len(body)).encode("ascii"))]})
                await send({"type": "http.response.body", "body": body, "more_body": False})
                return
            await send(message)

        await self.app(scope, receive, redacting_send)


def _redact_body(body: bytes, content_type: str) -> bytes:
    text = body.decode("utf-8", errors="replace")
    if "json" in content_type:
        try:
            value = json.loads(text)
        except ValueError:
            return redact_process_text(text).encode("utf-8")
        redacted = redact_process_value(value)
        return body if redacted == value else json.dumps(redacted, separators=(",", ":")).encode("utf-8")
    redacted_text = redact_process_text(text)
    return body if redacted_text == text else redacted_text.encode("utf-8")


async def server_error(request: Any, error: Exception) -> Any:
    """HTTP 500 for an error no handler caught: a fixed text; the error goes to the redacted log."""
    from starlette.responses import JSONResponse

    logging.getLogger(ERROR_LOGGER).error(
        "unexpected error in %s %s: %s: %s", request.method, request.url.path, type(error).__name__, error
    )
    return JSONResponse({"error": "unexpected error", "reason": SERVER_ERROR_TEXT}, status_code=500)


def harden(app: Any, env: Mapping[str, str]) -> ASGIApp:
    """The counterparty application as it is served: log redaction installed with the service's secrets, the
    handler of unexpected errors added, and the pages and error answers redacted (check T-SAFE-06)."""
    install_log_redaction(env)
    app.add_exception_handler(Exception, server_error)
    return RedactedPages(app)
