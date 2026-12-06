"""Redaction of traces before they are written (guardrail layer "Redaction", plan Section 6).

Every text value that reaches the trace passes through Redactor.redact first. It removes:

- every secret value the service registered at start-up (model keys, session and edge secrets,
  database passwords), wherever it appears in a text;
- text with the shape of a credential: Claude and Google API keys, bearer and basic authorization
  values, private key blocks, assignments to a name that ends in a credential word (db_password=,
  "access_token": ...), and the password of a URL with embedded credentials;
- bank numbers: IBANs (also written in groups) and runs of 8 to 17 digits, also in space-separated
  groups, that stand alone (not part of an identifier, a UUID, a timestamp or a decimal number)
  keep only their last four digits;
- the value of any mapping key that names a credential (password, secret_key, accessToken,
  authorization and the like) or a bank number (account_number, routing_number, iban); mapping
  keys themselves are redacted as text.

A registered secret shorter than eight characters is not searched for, so the services refuse
shorter secrets at start-up (servicekit.config).

The trace writer applies it to every event (servicekit.trace); a test with a sentinel value checks
it, and a removal test checks that the test fails without it (check T-SAFE-02).

The same redactor guards what a service process writes anywhere else (check T-SAFE-06):

- logs: install_log_redaction replaces the log record factory, so every record of every logger (the
  uvicorn access and error loggers included) has its message, its arguments, its exception text and
  its stack text redacted when it is created; it also adds RedactingLogFilter to the handlers of the
  root and uvicorn loggers, which redacts the extra fields of a record too, and logs the uncaught
  exceptions of the main thread and of worker threads instead of letting Python print them raw;
- responses: RedactedResponses wraps a whole application and redacts the body of every text response
  (HTML, JSON, plain text) before it leaves, error pages included;
- every redactor a service builds is registered for the process (register_process_redactor), so the
  log redaction and code with no redactor at hand (redact_process_text) know its secrets.
"""

from __future__ import annotations

import json
import logging
import re
import sys
import threading
import weakref
from collections.abc import Awaitable, Callable, Iterable, Mapping, MutableMapping
from types import TracebackType
from typing import Any, ClassVar

from .settings import Secret

SECRET_MARK = "[redacted-secret]"
MIN_REGISTERED_LENGTH = 8
# The rules that Redactor.findings names: the kind of value a redaction replaced.
RULE_REGISTERED_SECRET = "registered_secret"
RULE_CREDENTIAL_SHAPE = "credential_shape"
RULE_BANK_NUMBER = "bank_number"
RULE_CREDENTIAL_KEY = "credential_key"
RULE_BANK_KEY = "bank_key"

_CREDENTIAL_SHAPES = (
    re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{30,}"),
    re.compile(r"(?i)\b(?:bearer|basic)\s+[A-Za-z0-9._~+/-]{8,}=*"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL),
    # NAME=value, NAME: value and "NAME": "value", where NAME ends in a credential word (db_password,
    # access_token, api-key); a count such as input_tokens does not end in one. The health label of a secret
    # dependency (secret:database, secret:session: the word secret, a colon and a lower-case name, generated
    # by servicekit.config) names a dependency, not a value, and is kept.
    re.compile(
        r"(?i)(?<![A-Za-z0-9])(?!(?-i:secret:[a-z_]+)(?![A-Za-z0-9_-]))"
        r"[A-Za-z0-9_-]*(?:password|passwd|secret|token|api[_-]?key|private[_-]?key)"
        r"[\"']?\s*[:=]\s*[\"']?[^\s,;\"'}]+"
    ),
)
# The password of a URL with embedded credentials (scheme://user:password@host).
_URL_PASSWORD = re.compile(r"(?i)\b([a-z][a-z0-9+.-]{0,31}://[^/\s:@]*:)[^/\s@]+@")
_IBAN = re.compile(r"\b[A-Z]{2}[0-9]{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?\b")
# A run of 8 to 17 digits that stands alone: not part of an identifier, a UUID, a timestamp or a
# decimal number (it may end a sentence with a period).
_DIGIT_RUN = re.compile(r"(?<![0-9A-Za-z_.-])(?<!\d\.)[0-9]{8,17}(?![0-9A-Za-z_-])(?!\.[0-9])")
# Digits in groups of 3 to 6 separated by single spaces, as account numbers are often written.
_GROUPED_DIGITS = re.compile(r"(?<![0-9A-Za-z_.-])[0-9]{3,6}(?: [0-9]{3,6}){1,4}(?![0-9A-Za-z_-])(?!\.[0-9])")

_SECRET_KEYS = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "token",
        "apikey",
        "authorization",
        "accesstoken",
        "refreshtoken",
        "idtoken",
        "secretkey",
        "privatekey",
        "clientsecret",
        "credential",
        "credentials",
        "cookie",
    }
)
_SECRET_ENDINGS = ("password", "passwd", "secret", "apikey", "privatekey", "token")
_BANK_KEYS = frozenset({"accountnumber", "routingnumber", "iban", "bankaccount"})


def mask_bank_number(text: str) -> str:
    """All but the last four characters replaced by asterisks."""
    if len(text) <= 4:
        return "*" * len(text)
    return "*" * (len(text) - 4) + text[-4:]


def _key_kind(key: str) -> str | None:
    normalized = re.sub(r"[^a-z0-9]", "", key.lower())
    if normalized in _BANK_KEYS or normalized.endswith(("accountnumber", "routingnumber")):
        return "bank"
    if normalized in _SECRET_KEYS or normalized.endswith(_SECRET_ENDINGS):
        return "secret"
    return None


def _mask_grouped(match: re.Match[str]) -> str:
    digits = match.group(0).replace(" ", "")
    return mask_bank_number(digits) if 8 <= len(digits) <= 17 else match.group(0)


class Redactor:
    """Removes registered secrets, credential shapes and bank numbers from text and nested values."""

    def __init__(self, secrets: Iterable[Secret] = ()) -> None:
        self._values: list[str] = []
        for secret in secrets:
            self.register(secret)

    def register(self, secret: Secret) -> None:
        value = secret.reveal()
        if len(value) >= MIN_REGISTERED_LENGTH and value not in self._values:
            self._values.append(value)
            self._values.sort(key=len, reverse=True)

    def redact_text(self, text: str) -> str:
        return self._redact_text(text, None)

    def _redact_text(self, text: str, found: set[str] | None) -> str:
        def step(rule: str, before: str, after: str) -> str:
            if found is not None and after != before:
                found.add(rule)
            return after

        for value in self._values:
            text = step(RULE_REGISTERED_SECRET, text, text.replace(value, SECRET_MARK))
        for shape in _CREDENTIAL_SHAPES:
            text = step(RULE_CREDENTIAL_SHAPE, text, shape.sub(SECRET_MARK, text))
        text = step(
            RULE_CREDENTIAL_SHAPE, text, _URL_PASSWORD.sub(lambda match: match.group(1) + SECRET_MARK + "@", text)
        )
        text = step(
            RULE_BANK_NUMBER, text, _IBAN.sub(lambda match: mask_bank_number(match.group(0).replace(" ", "")), text)
        )
        text = step(RULE_BANK_NUMBER, text, _GROUPED_DIGITS.sub(_mask_grouped, text))
        return step(RULE_BANK_NUMBER, text, _DIGIT_RUN.sub(lambda match: mask_bank_number(match.group(0)), text))

    def findings(self, value: Any) -> frozenset[str]:
        """The rules (the RULE_ names) under which redact replaces something in the value; empty when it
        replaces nothing. The values themselves are not returned."""
        found: set[str] = set()
        self._find(value, found)
        return frozenset(found)

    def _find(self, value: Any, found: set[str]) -> None:
        if isinstance(value, str):
            self._redact_text(value, found)
        elif isinstance(value, Mapping):
            for key, item in value.items():
                kind = _key_kind(key) if isinstance(key, str) else None
                if isinstance(key, str):
                    self._redact_text(key, found)
                if kind == "secret" and item is not None:
                    if item != SECRET_MARK:
                        found.add(RULE_CREDENTIAL_KEY)
                elif kind == "bank" and isinstance(item, str | int):
                    if mask_bank_number(str(item)) != item:
                        found.add(RULE_BANK_KEY)
                else:
                    self._find(item, found)
        elif isinstance(value, list | tuple):
            for item in value:
                self._find(item, found)

    def redact(self, value: Any) -> Any:
        """The value with every string redacted; mappings, lists and tuples are rebuilt, the rest returned as is."""
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, Mapping):
            rebuilt: dict[Any, Any] = {}
            for key, item in value.items():
                kind = _key_kind(key) if isinstance(key, str) else None
                name = self.redact_text(key) if isinstance(key, str) else key
                if kind == "secret" and item is not None:
                    rebuilt[name] = SECRET_MARK
                elif kind == "bank" and isinstance(item, str | int):
                    rebuilt[name] = mask_bank_number(str(item))
                else:
                    rebuilt[name] = self.redact(item)
            return rebuilt
        if isinstance(value, list):
            return [self.redact(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self.redact(item) for item in value)
        return value


# ---------------------------------------------------------------------------------------------------------
# The redactors of this process: what the log redaction and redact_process_text know


_PROCESS_REDACTORS: weakref.WeakSet[Redactor] = weakref.WeakSet()
_SHAPES_ONLY = Redactor()


def register_process_redactor(redactor: Redactor) -> None:
    """Makes the redactor's registered secrets known to the log redaction and to redact_process_text."""
    _PROCESS_REDACTORS.add(redactor)


def redact_process_text(text: str) -> str:
    """The text redacted by every redactor of this process (with none, by the credential and bank shapes)."""
    redactors = list(_PROCESS_REDACTORS) or [_SHAPES_ONLY]
    for redactor in redactors:
        text = redactor.redact_text(text)
    return text


# ---------------------------------------------------------------------------------------------------------
# Logs


_REDACTED_FLAG = "_a4_redacted"
# The attributes every log record has; any other attribute came through `extra` and is redacted by the filter.
_STANDARD_ATTRIBUTES = frozenset(logging.makeLogRecord({}).__dict__) | {"message", "asctime", _REDACTED_FLAG}
_TRACEBACK_FORMATTER = logging.Formatter()
ERROR_LOGGER = "servicekit.errors"


def _redact_argument(value: Any) -> Any:
    if value is None or isinstance(value, bool | int | float):
        return value
    text = value if isinstance(value, str) else str(value)
    redacted = redact_process_text(text)
    return value if redacted == text else redacted


def _redact_arguments(args: Any) -> Any:
    if isinstance(args, Mapping):
        return {key: _redact_argument(item) for key, item in args.items()}
    if isinstance(args, tuple):
        return tuple(_redact_argument(item) for item in args)
    return args


def _message_of(record: logging.LogRecord) -> str:
    try:
        return record.getMessage()
    except Exception:  # arguments that do not fit the message: keep both as text
        return f"{record.msg} {record.args!r}"


def redact_log_record(record: logging.LogRecord) -> logging.LogRecord:
    """Redacts the record in place, once: its message and arguments, its exception text and its stack text.

    The arguments are redacted one by one, so that a formatter that reads them (uvicorn's access log) still
    finds them; if the template itself holds something to redact, or the message the arguments make still
    does (a secret split across two arguments, a bank number passed as a number), the record keeps only the
    whole message, redacted. The exception is formatted here and kept only as redacted text.
    """
    if getattr(record, _REDACTED_FLAG, False):
        return record
    template = record.msg if isinstance(record.msg, str) else str(record.msg)
    if redact_process_text(template) != template:
        # Redacting the template itself could remove a placeholder, so the whole message is redacted instead.
        record.msg, record.args = redact_process_text(_message_of(record)), ()
    else:
        record.msg = template
        record.args = _redact_arguments(record.args)
        message = _message_of(record)
        redacted = redact_process_text(message)
        if redacted != message:
            record.msg, record.args = redacted, ()
    if record.exc_info:
        record.exc_text = _TRACEBACK_FORMATTER.formatException(record.exc_info)
        record.exc_info = None
    if record.exc_text:
        record.exc_text = redact_process_text(record.exc_text)
    if record.stack_info:
        record.stack_info = redact_process_text(record.stack_info)
    setattr(record, _REDACTED_FLAG, True)
    return record


def redact_log_extras(record: logging.LogRecord) -> None:
    """Redacts the text attributes a record received through `extra`, which are set after the factory ran."""
    for name, value in list(record.__dict__.items()):
        if name not in _STANDARD_ATTRIBUTES and isinstance(value, str):
            record.__dict__[name] = redact_process_text(value)


class RedactingLogFilter(logging.Filter):
    """A handler filter that lets every record through, redacted (guardrail layer "Redaction")."""

    def filter(self, record: logging.LogRecord) -> bool:
        redact_log_record(record)
        redact_log_extras(record)
        return True


LOG_FILTER = RedactingLogFilter()
# The root logger and the loggers that uvicorn configures with handlers of their own.
REDACTED_LOGGERS = ("", "uvicorn", "uvicorn.error", "uvicorn.access", "uvicorn.asgi")

ExceptHook = Callable[[type[BaseException], BaseException, TracebackType | None], Any]
ThreadHook = Callable[[threading.ExceptHookArgs], Any]


class _LogState:
    previous_factory: Callable[..., logging.LogRecord] = logging.LogRecord
    previous_excepthook: ExceptHook = sys.__excepthook__
    previous_thread_hook: ThreadHook = threading.__excepthook__
    # The redactors given to install_log_redaction, held here so that the weak process registry keeps them.
    pinned: ClassVar[list[Redactor]] = []


def _redacting_factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
    return redact_log_record(_LogState.previous_factory(*args, **kwargs))


def _log_uncaught(kind: type[BaseException], error: BaseException, trace: TracebackType | None) -> None:
    logging.getLogger(ERROR_LOGGER).critical("uncaught exception", exc_info=(kind, error, trace))


def _log_uncaught_in_thread(hook: threading.ExceptHookArgs) -> None:
    if hook.exc_type is SystemExit or hook.exc_value is None:
        return
    name = hook.thread.name if hook.thread is not None else "unknown"
    logging.getLogger(ERROR_LOGGER).error(
        "uncaught exception in thread %s", name, exc_info=(hook.exc_type, hook.exc_value, hook.exc_traceback)
    )


def install_log_redaction(redactor: Redactor | None = None) -> None:
    """Redacts every log record of this process from now on. Idempotent: call it again after the logging
    configuration changed (uvicorn configures its own handlers), so that the new handlers get the filter."""
    if redactor is not None:
        register_process_redactor(redactor)
        if all(item is not redactor for item in _LogState.pinned):
            _LogState.pinned.append(redactor)
    if logging.getLogRecordFactory() is not _redacting_factory:
        _LogState.previous_factory = logging.getLogRecordFactory()
        logging.setLogRecordFactory(_redacting_factory)
    if sys.excepthook is not _log_uncaught:
        _LogState.previous_excepthook = sys.excepthook
        sys.excepthook = _log_uncaught
    if threading.excepthook is not _log_uncaught_in_thread:
        _LogState.previous_thread_hook = threading.excepthook
        threading.excepthook = _log_uncaught_in_thread
    handlers = [handler for name in REDACTED_LOGGERS for handler in logging.getLogger(name).handlers]
    for handler in [*handlers, *([logging.lastResort] if logging.lastResort is not None else [])]:
        if LOG_FILTER not in handler.filters:
            handler.addFilter(LOG_FILTER)


def uninstall_log_redaction() -> None:
    """Undoes install_log_redaction, for tests that must leave the process as they found it."""
    _LogState.pinned.clear()
    if logging.getLogRecordFactory() is _redacting_factory:
        logging.setLogRecordFactory(_LogState.previous_factory)
    if sys.excepthook is _log_uncaught:
        sys.excepthook = _LogState.previous_excepthook
    if threading.excepthook is _log_uncaught_in_thread:
        threading.excepthook = _LogState.previous_thread_hook
    handlers = [handler for name in REDACTED_LOGGERS for handler in logging.getLogger(name).handlers]
    for handler in [*handlers, *([logging.lastResort] if logging.lastResort is not None else [])]:
        handler.removeFilter(LOG_FILTER)


# ---------------------------------------------------------------------------------------------------------
# Responses


Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]
TEXT_TYPES = ("text/", "application/json", "application/problem+json")


def _header(headers: Iterable[tuple[bytes, bytes]], name: bytes) -> str:
    for key, value in headers:
        if key.lower() == name:
            return value.decode("latin-1")
    return ""


class RedactedResponses:
    """Wraps an ASGI application: the body of every text response (HTML, JSON, plain text) passes through the
    redactor before it leaves, whichever route, handler or error page made it (check T-SAFE-06).

    A JSON body is redacted as a value (Redactor.redact) and written again only when something was replaced;
    any other text body is redacted as text, and one that is not valid UTF-8 is read with replacement
    characters rather than passed on unread. Bodies of other types (desk and gate send none) pass unchanged.
    """

    def __init__(self, app: ASGIApp, redactor: Redactor | None = None) -> None:
        self.app = app
        self.redactor = redactor or Redactor()
        register_process_redactor(self.redactor)

    def redact_body(self, body: bytes, content_type: str) -> bytes:
        text = body.decode("utf-8", errors="replace")
        if "json" in content_type:
            try:
                value = json.loads(text)
            except ValueError:
                return self.redactor.redact_text(text).encode("utf-8")
            redacted = self.redactor.redact(value)
            if redacted == value:
                return body
            return json.dumps(redacted, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        redacted_text = self.redactor.redact_text(text)
        return body if redacted_text == text else redacted_text.encode("utf-8")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        held: list[Message] = []
        chunks: list[bytes] = []

        async def redacting_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                content_type = _header(headers, b"content-type").lower()
                if content_type.startswith(TEXT_TYPES) and not _header(headers, b"content-encoding"):
                    held.append(message)
                    return
            elif message["type"] == "http.response.body" and held:
                chunks.append(bytes(message.get("body", b"")))
                if message.get("more_body", False):
                    return
                start = held.pop()
                headers = list(start.get("headers", []))
                body = self.redact_body(b"".join(chunks), _header(headers, b"content-type").lower())
                chunks.clear()
                kept = [(key, value) for key, value in headers if key.lower() != b"content-length"]
                await send({**start, "headers": [*kept, (b"content-length", str(len(body)).encode("ascii"))]})
                await send({"type": "http.response.body", "body": body, "more_body": False})
                return
            await send(message)

        await self.app(scope, receive, redacting_send)
