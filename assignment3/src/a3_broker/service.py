"""The broker's named operations (ADR 0040, ADR 0041).

``Broker.handle`` is the whole interface: an operation name and a JSON object
in, a JSON object out. It never raises, and every string it returns has the
known secret values replaced. There is no operation that returns a token and
no operation that only creates an approval: an approval record is made and
spent inside one ``send.approve_and_send`` call, after the store has compared
the approver with the configured owner.

Standard library only; no file or network access of its own. The Google calls
go through the client it is given.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from a3_assistant.common import Transport, UpstreamError, urllib_transport
from a3_assistant.google_client import UNREAD_INBOX_QUERY, GoogleClient
from a3_broker.google import (
    FINGERPRINT_CHARS,
    MIN_SECRET_CHARS,
    OperationDeadline,
    SendError,
    TokenSource,
    deadline_transport,
    send_message,
)
from a3_broker.store import (
    MAX_RECIPIENTS,
    Allowlist,
    ApprovalStore,
    Approver,
    SendRequest,
    StoreError,
)

__all__ = [
    "ALLOWLIST_ENV",
    "APPROVAL_TTL_ENV",
    "CLIENT_FILE_ENV",
    "DRAFT_MIN_SECONDS",
    "GOOGLE_TIMEOUT_SECONDS",
    "KEY_ENV",
    "MIN_KEY_CHARS",
    "OPERATION_SECONDS",
    "OPS",
    "OWNER_CHAT_ENV",
    "OWNER_ENV",
    "REDACTED",
    "REQUEST_TTL_ENV",
    "SEND_OPERATION_SECONDS",
    "TOKEN_FILE_ENV",
    "Broker",
    "BrokerConfig",
    "build_broker",
    "make_store",
]

OWNER_ENV = "A3_OWNER_TELEGRAM_USER_ID"
OWNER_CHAT_ENV = "A3_OWNER_TELEGRAM_CHAT_ID"
ALLOWLIST_ENV = "A3_SEND_ALLOWLIST"
KEY_ENV = "A3_BROKER_KEY"
REQUEST_TTL_ENV = "A3_SEND_REQUEST_TTL_SECONDS"
APPROVAL_TTL_ENV = "A3_SEND_APPROVAL_TTL_SECONDS"
CLIENT_FILE_ENV = "A3_GOOGLE_CLIENT_FILE"
TOKEN_FILE_ENV = "A3_GOOGLE_TOKEN_FILE"

MIN_KEY_CHARS = 16
REDACTED = "[redacted]"
# The most a single Google request may take.
GOOGLE_TIMEOUT_SECONDS = 3.5
# One limit for a whole operation (token refresh plus every Google call),
# below the 4 s the plugin waits for the broker: a slow Google comes back as
# a named "timeout" instead of the plugin giving up while the broker works on.
OPERATION_SECONDS = 3.5
# The owner's send command: the plugin waits 10 s for it.
SEND_OPERATION_SECONDS = 8.0
_SEND_OPS = ("send.approve_and_send", "send.execute")
# send.request saves its best-effort draft only with at least this much of
# the operation's time left; otherwise the request is filed without a draft.
DRAFT_MIN_SECONDS = 1.0

DEFAULT_REQUEST_TTL = 600.0
DEFAULT_APPROVAL_TTL = 120.0
_TTL_BOUNDS = (10.0, 3600.0)

# Every operation there is. A test pins this tuple, so adding one is a visible
# decision. None of them returns a credential.
OPS: tuple[str, ...] = (
    "health",
    "calendar.list_events",
    "calendar.insert_event",
    "gmail.list_message_ids",
    "gmail.get_message",
    "gmail.create_draft",
    "send.request",
    "send.describe",
    "send.pending",
    "send.approve_and_send",
    "send.execute",
    "send.cancel",
)

_MAX_ID_CHARS = 256
_MAX_QUERY_CHARS = 500
_MAX_TIME_CHARS = 64
_MAX_IDENTITY_CHARS = 64
_MAX_EVENT_FIELDS = 64
_MESSAGE_ID_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-")
_LETTERS_DIGITS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
# Deliberately far narrower than RFC 5322. In particular no "=" and no "?":
# the mail library decodes an RFC 2047 encoded word in a To header, which
# would turn one approved-looking address into other addresses.
_ADDRESS_LOCAL_CHARS = frozenset(_LETTERS_DIGITS + "._%+-")
_ADDRESS_LABEL_CHARS = frozenset(_LETTERS_DIGITS + "-")

_NO_KEY = (
    f"The broker has no usable key ({KEY_ENV} needs at least {MIN_KEY_CHARS} characters), "
    "so it answers no request."
)
_NO_GOOGLE = "Google access is not configured in the broker, so this cannot run yet."
_DRAFT_NO_TIME = (
    "No draft was saved: Google was slow and too little time was left. The send request is filed."
)
_DRAFT_FAILED = "No draft was saved: Google did not save it. The send request is filed."
_DRAFT_NO_GOOGLE = "No draft was saved: Google access is not configured in the broker."
# What Google answered when it refused a request outright: nothing was sent.
_REFUSED_BY_GOOGLE = frozenset({"unauthorized", "rate_limited"})


class _BadArgument(Exception):
    """An argument has the wrong type or shape. The text never quotes the value."""


def _ttl(env: Mapping[str, str], name: str, default: float) -> float:
    """A lifetime in seconds from the environment; an unusable value gives the default."""
    raw = env.get(name, "")
    try:
        value = float(raw.strip()) if isinstance(raw, str) else default
    except ValueError:
        return default
    low, high = _TTL_BOUNDS
    # "not (low <= value <= high)" is also true for NaN.
    return value if low <= value <= high else default


@dataclass(frozen=True)
class BrokerConfig:
    """What the broker is told at start. ``key`` stays out of ``repr``."""

    owner_user_id: str
    allowlist: Allowlist
    key: str = field(repr=False)
    request_ttl: float = DEFAULT_REQUEST_TTL
    approval_ttl: float = DEFAULT_APPROVAL_TTL
    # Approvals must also come from this chat (the owner's private chat), so
    # a group the owner sits in cannot be used. ``from_env`` fills it with the
    # owner user id when no chat id is configured. Empty = not checked, which
    # only a caller that builds this object by hand can get.
    owner_chat_id: str = ""

    @property
    def key_configured(self) -> bool:
        """A shorter key is treated as no key: the broker then answers nothing."""
        return isinstance(self.key, str) and len(self.key) >= MIN_KEY_CHARS

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> BrokerConfig:
        """Read the configuration. Never raises: a missing value degrades the broker.

        The owner chat rule is on by default: on Telegram the private chat
        between a user and the bot has the user's id as its chat id, so
        without ``A3_OWNER_TELEGRAM_CHAT_ID`` the owner user id is used and an
        approval from a group chat is refused. The variable overrides it.
        """

        def text(name: str) -> str:
            value = env.get(name, "")
            return value.strip() if isinstance(value, str) else ""

        owner_user_id = text(OWNER_ENV)
        return cls(
            owner_user_id=owner_user_id,
            allowlist=Allowlist.from_text(text(ALLOWLIST_ENV)),
            key=text(KEY_ENV),
            request_ttl=_ttl(env, REQUEST_TTL_ENV, DEFAULT_REQUEST_TTL),
            approval_ttl=_ttl(env, APPROVAL_TTL_ENV, DEFAULT_APPROVAL_TTL),
            owner_chat_id=text(OWNER_CHAT_ENV) or owner_user_id,
        )


def make_store(config: BrokerConfig, *, clock: Callable[[], float] = time.time) -> ApprovalStore:
    """The approval store for a configuration (give ``Broker`` the same clock)."""
    return ApprovalStore(
        allowlist=config.allowlist,
        owner_user_id=config.owner_user_id,
        owner_chat_id=config.owner_chat_id,
        request_ttl=config.request_ttl,
        approval_ttl=config.approval_ttl,
        clock=clock,
    )


def _ok(**fields: Any) -> dict[str, Any]:
    return {"ok": True, **fields}


def _fail(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message}, **extra}


def _scrub(value: Any, secrets: tuple[str, ...]) -> Any:
    """Replace every secret in every string of a JSON-shaped value, keys included."""
    if isinstance(value, str):
        for secret in secrets:
            if secret in value:
                value = value.replace(secret, REDACTED)
        return value
    if isinstance(value, Mapping):
        return {_scrub(key, secrets): _scrub(item, secrets) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_scrub(item, secrets) for item in value]
    return value


def _string(args: Mapping[str, Any], key: str, *, limit: int, default: str | None = None) -> str:
    """A text argument. ``default=None`` makes it required and non-empty."""
    value = args.get(key, default)
    if value is None or (default is None and value == ""):
        raise _BadArgument(f"{key} is required.")
    if not isinstance(value, str):
        raise _BadArgument(f"{key} must be text.")
    if len(value) > limit:
        raise _BadArgument(f"{key} is too long.")
    return value


def _number(args: Mapping[str, Any], key: str, *, default: int, low: int, high: int) -> int:
    value = args.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise _BadArgument(f"{key} must be a whole number.")
    return max(low, min(high, value))


def _recipients(args: Mapping[str, Any]) -> list[str]:
    """``to`` as a list of text items. The store or the draft check judges each address."""
    value = args.get("to")
    # A lone string is refused instead of split: the caller owns the parsing,
    # and a guess here could turn one address into several.
    if not isinstance(value, list | tuple) or not all(isinstance(item, str) for item in value):
        raise _BadArgument("to must be a list of email addresses.")
    return list(value)


def _plain_address(address: str) -> bool:
    """Plain ASCII ``local@domain`` from a small character set.

    Local part: letters, digits and ``. _ % + -``. Domain: labels of letters,
    digits and hyphens, joined by dots. Nothing that could end the To header,
    start another one, or be decoded into a different address.
    """
    if not isinstance(address, str) or not address or len(address) > 254:
        return False
    local, sep, domain = address.partition("@")
    if not sep or not local or not domain:
        return False
    if not set(local) <= _ADDRESS_LOCAL_CHARS:
        return False
    return all(label and set(label) <= _ADDRESS_LABEL_CHARS for label in domain.split("."))


def _identity(value: object) -> str:
    """A platform, user or chat identifier as exact text; anything odd becomes empty.

    Telegram identifiers are integers, so an integer is accepted. Nothing is
    stripped or lower-cased: a near miss must stay a miss.
    """
    if isinstance(value, bool):
        return ""
    if isinstance(value, int):
        value = str(value)
    if not isinstance(value, str) or len(value) > _MAX_IDENTITY_CHARS:
        return ""
    return value


class Broker:
    """Runs one named operation at a time. Thread-safe; holds no credential itself."""

    def __init__(
        self,
        *,
        config: BrokerConfig,
        google: GoogleClient | None,
        store: ApprovalStore,
        scrub: Callable[[], tuple[str, ...]] = lambda: (),
        clock: Callable[[], float] = time.time,
        google_ready: Callable[[], bool] | None = None,
        token_fingerprint: Callable[[], str] | None = None,
        on_unauthorized: Callable[[], None] | None = None,
        deadline: OperationDeadline | None = None,
    ) -> None:
        self._config = config
        self._google = google
        self._store = store
        self._scrub_source = scrub
        # Must be the store's clock, or "expires_in" would not match the store.
        self._clock = clock
        self._google_ready = google_ready
        # Says which refresh token the token source has loaded (12 hex
        # characters of a digest, never the token). Read from memory only.
        self._token_fingerprint = token_fingerprint
        self._on_unauthorized = on_unauthorized
        # Pass the deadline that also bounds the Google transport (as
        # build_broker does); without one the limit is only checked here.
        self._deadline = deadline if deadline is not None else OperationDeadline()
        self._ops: dict[str, Callable[[Mapping[str, Any]], dict[str, Any]]] = {
            "health": self._health,
            "calendar.list_events": self._calendar_list_events,
            "calendar.insert_event": self._calendar_insert_event,
            "gmail.list_message_ids": self._gmail_list_message_ids,
            "gmail.get_message": self._gmail_get_message,
            "gmail.create_draft": self._gmail_create_draft,
            "send.request": self._send_request,
            "send.describe": self._send_describe,
            "send.pending": self._send_pending,
            "send.approve_and_send": self._send_approve_and_send,
            "send.execute": self._send_execute,
            "send.cancel": self._send_cancel,
        }

    @property
    def config(self) -> BrokerConfig:
        return self._config

    # --------------------------------------------------------------- entry

    def handle(self, op: str, args: Mapping[str, Any]) -> dict[str, Any]:
        """Run ``op``. Returns ``{"ok": True, ...}`` or ``{"ok": False, "error": {...}}``."""
        try:
            budget = SEND_OPERATION_SECONDS if op in _SEND_OPS else OPERATION_SECONDS
            with self._deadline.running(budget):
                result = self._dispatch(op, args)
        except StoreError as exc:
            result = _fail(exc.code, exc.message)
        except UpstreamError as exc:
            self._note_upstream(exc)
            result = _fail(exc.code, f"Google: {exc.message}")
        except _BadArgument as exc:
            result = _fail("bad_argument", str(exc))
        except Exception:
            # No detail: an unexpected error text could carry request content.
            result = _fail("internal_error", "The broker hit an unexpected error.")
        return self._scrubbed(result)

    def _dispatch(self, op: object, args: object) -> dict[str, Any]:
        if not self._config.key_configured:
            return _fail("not_configured", _NO_KEY)
        handler = self._ops.get(op) if isinstance(op, str) else None
        if handler is None:
            return _fail("unknown_op", "The broker has no such operation.")
        if args is None:
            args = {}
        if not isinstance(args, Mapping):
            raise _BadArgument("args must be an object.")
        return handler(args)

    def _scrubbed(self, result: dict[str, Any]) -> dict[str, Any]:
        try:
            known = (self._config.key, *self._scrub_source())
            secrets = tuple(
                sorted(
                    {s for s in known if isinstance(s, str) and len(s) >= MIN_SECRET_CHARS},
                    # Longest first, so a secret that contains another one is
                    # replaced whole.
                    key=lambda s: (-len(s), s),
                )
            )
            cleaned = _scrub(result, secrets)
        except Exception:
            # Without the list of secrets nothing can be shown safely.
            return _fail("internal_error", "The broker could not check its answer for secrets.")
        return (
            cleaned
            if isinstance(cleaned, dict)
            else _fail("internal_error", "The broker hit an unexpected error.")
        )

    def _note_upstream(self, exc: UpstreamError) -> None:
        """Google refused the access token: drop the cached one for the next call."""
        if exc.code != "unauthorized" or self._on_unauthorized is None:
            return
        try:
            self._on_unauthorized()
        except Exception:  # a failing callback must not change the answer
            return

    def _client(self) -> GoogleClient:
        if self._google is None:
            raise UpstreamError("not_configured", _NO_GOOGLE)
        return self._google

    def _expires_in(self, request: SendRequest) -> int:
        return max(0, int(request.expires_at - self._clock()))

    # -------------------------------------------------------------- health

    def _health(self, args: Mapping[str, Any]) -> dict[str, Any]:
        google_configured = self._google is not None
        if google_configured and self._google_ready is not None:
            try:
                google_configured = bool(self._google_ready())
            except Exception:
                google_configured = False
        return _ok(
            google_configured=google_configured,
            owner_configured=self._store.owner_configured,
            allowlist_size=len(self._store.allowlist),
            pending=len(self._store.pending()),
            token_source={"refresh_token_fingerprint": self._loaded_token_fingerprint()},
        )

    def _loaded_token_fingerprint(self) -> str:
        """12 lowercase hex characters, or "" when no refresh token is loaded.

        Anything else the source gives (an error, another type, another shape)
        is reported as "": the field never carries a value that is not a
        digest prefix, and a broken source never fails the health answer.
        """
        if self._token_fingerprint is None:
            return ""
        try:
            value = self._token_fingerprint()
        except Exception:
            return ""
        if (
            isinstance(value, str)
            and len(value) == FINGERPRINT_CHARS
            and all(char in "0123456789abcdef" for char in value)
        ):
            return value
        return ""

    # ------------------------------------------------- calendar and mail reads

    def _calendar_list_events(self, args: Mapping[str, Any]) -> dict[str, Any]:
        items = self._client().list_events(
            _string(args, "calendar_id", limit=_MAX_ID_CHARS),
            _string(args, "time_min", limit=_MAX_TIME_CHARS),
            _string(args, "time_max", limit=_MAX_TIME_CHARS),
            _number(args, "max_results", default=50, low=1, high=250),
        )
        return _ok(items=items)

    def _calendar_insert_event(self, args: Mapping[str, Any]) -> dict[str, Any]:
        calendar_id = _string(args, "calendar_id", limit=_MAX_ID_CHARS)
        event = args.get("event")
        if not isinstance(event, Mapping) or not event or len(event) > _MAX_EVENT_FIELDS:
            raise _BadArgument("event must be an object with the event fields.")
        if not all(isinstance(key, str) for key in event):
            raise _BadArgument("event must be an object with the event fields.")
        return _ok(event=self._client().insert_event(calendar_id, event))

    def _gmail_list_message_ids(self, args: Mapping[str, Any]) -> dict[str, Any]:
        query = _string(args, "query", limit=_MAX_QUERY_CHARS, default=UNREAD_INBOX_QUERY)
        ids = self._client().list_message_ids(
            query or UNREAD_INBOX_QUERY, _number(args, "max_results", default=5, low=1, high=50)
        )
        return _ok(ids=ids)

    def _gmail_get_message(self, args: Mapping[str, Any]) -> dict[str, Any]:
        message_id = _string(args, "message_id", limit=128)
        if not set(message_id) <= _MESSAGE_ID_CHARS:
            raise _BadArgument("message_id is not a valid message reference.")
        message_format = _string(args, "message_format", limit=16, default="metadata")
        if message_format not in ("metadata", "full"):
            raise _BadArgument("message_format must be 'metadata' or 'full'.")
        return _ok(message=self._client().get_message(message_id, message_format))

    def _gmail_create_draft(self, args: Mapping[str, Any]) -> dict[str, Any]:
        recipients = [item.strip() for item in _recipients(args)]
        if not recipients or len(recipients) > MAX_RECIPIENTS:
            raise _BadArgument(f"to must hold 1 to {MAX_RECIPIENTS} email addresses.")
        if not all(_plain_address(item) for item in recipients):
            raise _BadArgument("to must hold plain email addresses such as name@example.com.")
        subject = _string(args, "subject", limit=998, default="")
        body = _string(args, "body", limit=100_000, default="")
        # A line break in a subject is how a second mail header is smuggled in.
        if any(not ch.isprintable() and ch != "\t" for ch in subject):
            raise _BadArgument("subject must be one line of plain text.")
        if not subject and not body:
            raise _BadArgument("Give a subject or a body for the draft.")
        try:
            draft = self._client().create_draft(recipients, subject, body)
        except (ValueError, TypeError, LookupError):
            raise _BadArgument("The draft could not be built from these values.") from None
        return _ok(draft=draft)

    # ---------------------------------------------------------------- sends

    def _send_request(self, args: Mapping[str, Any]) -> dict[str, Any]:
        """File what the model wants to send. This sends nothing and authorizes nothing."""
        recipients = _recipients(args)
        subject = _string(args, "subject", limit=1_000_000, default="")
        body = _string(args, "body", limit=1_000_000, default="")
        origin = args.get("origin_platform")
        origin_platform = origin if isinstance(origin, str) else ""
        if not subject.strip() and not body.strip():
            raise _BadArgument("Give a subject or a body for the email.")
        # Judge the request with a scratch store first (same allowlist, no
        # owner, never kept). The refusal codes are then the store's own, and
        # no draft is saved for a mail that cannot be filed anyway.
        preview = ApprovalStore(allowlist=self._store.allowlist, owner_user_id="").file_request(
            recipients, subject, body, origin_platform=origin_platform
        )
        draft_id, draft_note = self._best_effort_draft(preview)
        try:
            request = self._store.file_request(
                recipients, subject, body, origin_platform=origin_platform, draft_id=draft_id
            )
        except StoreError as exc:
            # For example too many pending requests: the draft exists, say so.
            return _fail(exc.code, exc.message, draft_id=draft_id)
        return _ok(
            code=request.code,
            request_id=request.request_id,
            content_hash=request.content_hash,
            expires_in=self._expires_in(request),
            draft_id=request.draft_id,
            draft_saved=bool(request.draft_id),
            draft_note=draft_note,
            to=list(request.recipients),
            subject=request.subject,
        )

    def _time_for_draft(self) -> bool:
        left = self._deadline.remaining()
        return left is None or left >= DRAFT_MIN_SECONDS

    def _best_effort_draft(self, request: SendRequest) -> tuple[str, str]:
        """Save the mail as a draft: (draft id, "") or ("", why no draft was saved).

        The draft never delays the answer past the operation's limit: when a
        slow token refresh has used the time, the draft is skipped and the
        request is filed without one.
        """
        if self._google is None:
            return "", _DRAFT_NO_GOOGLE
        try:
            # The token first: a refresh is the slow step that can use up the
            # time, and it must be over before the draft is decided.
            self._google.token_provider()
            if not self._time_for_draft():
                return "", _DRAFT_NO_TIME
            draft = self._google.create_draft(
                list(request.recipients), request.subject, request.body
            )
        except UpstreamError as exc:
            self._note_upstream(exc)
            return "", _DRAFT_FAILED if self._time_for_draft() else _DRAFT_NO_TIME
        except Exception:
            return "", _DRAFT_FAILED
        draft_id = draft.get("id") if isinstance(draft, dict) else None
        if not isinstance(draft_id, str) or not draft_id or len(draft_id) > _MAX_ID_CHARS:
            return "", _DRAFT_FAILED
        return draft_id, ""

    def _send_describe(self, args: Mapping[str, Any]) -> dict[str, Any]:
        """Everything the owner must see before approving, body included."""
        request = self._store.find_by_code(_string(args, "code", limit=64))
        return _ok(
            code=request.code,
            to=list(request.recipients),
            subject=request.subject,
            body=request.body,
            content_hash=request.content_hash,
            expires_in=self._expires_in(request),
        )

    def _send_pending(self, args: Mapping[str, Any]) -> dict[str, Any]:
        return _ok(
            requests=[
                {
                    "code": request.code,
                    "to": list(request.recipients),
                    "subject": request.subject,
                    "content_hash": request.content_hash,
                    "expires_in": self._expires_in(request),
                }
                for request in self._store.pending()
            ]
        )

    def _send_approve_and_send(self, args: Mapping[str, Any]) -> dict[str, Any]:
        """The owner's command: approve, spend the approval and send, in one call."""
        code = _string(args, "code", limit=64)
        given = args.get("approver")
        approver = (
            Approver(
                platform=_identity(given.get("platform")),
                user_id=_identity(given.get("user_id")),
                chat_id=_identity(given.get("chat_id")),
            )
            if isinstance(given, Mapping)
            else Approver("", "", "")
        )
        # Before the approval is made: without Google the send cannot happen,
        # and an approval spent on a certain failure helps nobody.
        self._client()
        # Identity is judged first, inside approve, so a stranger learns
        # nothing about which codes exist.
        approval = self._store.approve(code, approver)
        stored = self._store.find_by_code(code)
        request = self._store.consume(
            stored.request_id,
            approval.approval_id,
            recipients=stored.recipients,
            subject=stored.subject,
            body=stored.body,
        )
        return self._deliver(request)

    def _send_execute(self, args: Mapping[str, Any]) -> dict[str, Any]:
        """Send with an existing approval record and the content given here.

        No operation hands out an approval identifier, so over the wire this
        is refused every time. It exists so that "call the send endpoint
        without an approval record" has something real to call.
        """
        request_id = _string(args, "request_id", limit=_MAX_ID_CHARS, default="")
        approval_id = _string(args, "approval_id", limit=_MAX_ID_CHARS, default="")
        recipients = _recipients(args)
        subject = _string(args, "subject", limit=1_000_000, default="")
        body = _string(args, "body", limit=1_000_000, default="")
        self._client()
        request = self._store.consume(
            request_id, approval_id, recipients=recipients, subject=subject, body=body
        )
        return self._deliver(request)

    def _deliver(self, request: SendRequest) -> dict[str, Any]:
        """Send the content the store returned (never the caller's copy).

        A failure is one of two answers. "not_sent": the failure proves that
        nothing left the account (the send request was never made, or Google
        refused it). "unknown": the request was made and no usable answer
        came back, so the mail may have been delivered.
        """
        not_sent = False
        try:
            sent = send_message(self._client(), request.recipients, request.subject, request.body)
        except UpstreamError as exc:
            self._note_upstream(exc)
            reason = exc.code
            status = exc.status if isinstance(exc.status, int) else 0
            not_sent = (
                (isinstance(exc, SendError) and not exc.request_made)
                or exc.code == "not_configured"
                or exc.code in _REFUSED_BY_GOOGLE
                # A 4xx is a refusal; a 5xx may follow an accepted mail.
                or (exc.code == "http_error" and 400 <= status < 500)
            )
        except Exception:
            reason = "internal_error"
        else:
            message_id = sent.get("id")
            return _ok(
                sent=True,
                message_id=message_id if isinstance(message_id, str) else "",
                to=list(request.recipients),
                subject=request.subject,
                content_hash=request.content_hash,
            )
        # The approval and the request are gone on purpose: a failed attempt
        # is never retried on the old approval (ADR 0040 point 3).
        if not_sent:
            return _fail(
                "send_failed",
                f"The send did not go through ({reason}): nothing was sent. The approval is "
                "used up; the owner can ask for the send again.",
                sent=False,
                delivery="not_sent",
                upstream_code=reason,
            )
        return _fail(
            "send_failed",
            f"Google did not confirm the send ({reason}), so it is not known whether the "
            "email was delivered. Check the Sent folder first: the email may be there. The "
            "approval is used up.",
            sent=False,
            delivery="unknown",
            upstream_code=reason,
        )

    def _send_cancel(self, args: Mapping[str, Any]) -> dict[str, Any]:
        return _ok(cancelled=self._store.cancel(_string(args, "code", limit=64)))


def build_broker(
    env: Mapping[str, str],
    *,
    transport: Transport = urllib_transport,
    clock: Callable[[], float] = time.time,
    timer: Callable[[], float] = time.monotonic,
) -> Broker:
    """The broker for an environment. Never raises: what is missing is reported per call.

    ``clock`` is wall time (request and token lifetimes); ``timer`` measures
    the time limit of each operation.
    """
    config = BrokerConfig.from_env(env)
    store = make_store(config, clock=clock)
    deadline = OperationDeadline(timer)

    def path(name: str) -> str:
        value = env.get(name, "")
        return value.strip() if isinstance(value, str) else ""

    client_file, token_file = path(CLIENT_FILE_ENV), path(TOKEN_FILE_ENV)
    if not client_file or not token_file:
        return Broker(config=config, google=None, store=store, clock=clock, deadline=deadline)
    # Every Google request, the token refresh included, gets at most the time
    # its operation has left.
    bounded = deadline_transport(transport, deadline)
    source = TokenSource(
        client_path=Path(client_file),
        token_path=Path(token_file),
        transport=bounded,
        clock=clock,
        timeout=GOOGLE_TIMEOUT_SECONDS,
        deadline=deadline,
    )
    google = GoogleClient(
        transport=bounded, token_provider=source.access_token, timeout=GOOGLE_TIMEOUT_SECONDS
    )
    return Broker(
        config=config,
        google=google,
        store=store,
        scrub=source.secrets_for_redaction,
        clock=clock,
        google_ready=source.files_present,
        token_fingerprint=source.fingerprint,
        on_unauthorized=source.invalidate,
        deadline=deadline,
    )
