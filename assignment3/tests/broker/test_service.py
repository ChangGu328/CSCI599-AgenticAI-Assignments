"""Broker operations, token handling and redaction (T-SEC-08 offline part, T-SEC-02, T-SEC-03).

No test touches the network or a real account: a fake transport (a test double)
records every request and answers with canned, Google-shaped JSON. Credential
files live in a temporary directory and hold synthetic values that are put
together at run time. Every address is synthetic.

What the approval tests do and do not show: the broker refuses every caller
that does not state the configured owner identity (platform, user id, chat
id). The identity is a field the caller writes, so a caller that holds the
broker key and states the owner identity can send. That is the accepted limit
of the single-user layout (ADR 0041), pinned by
``test_accepted_residual_risk_key_holder_stating_the_owner_identity_can_send``.
"""

from __future__ import annotations

import base64
import contextlib
import email
import email.policy
import email.utils
import hashlib
import io
import json
import os
import tempfile
import threading
import unittest
import urllib.parse
from collections.abc import Callable, Mapping
from email.message import EmailMessage
from pathlib import Path
from typing import Any
from unittest import mock

from a3_assistant.common import HttpResponse, UpstreamError
from a3_assistant.google_client import GoogleClient
from a3_broker import google as broker_google
from a3_broker.google import (
    FINGERPRINT_CHARS,
    DeadlineExceeded,
    OperationDeadline,
    SendError,
    TokenSource,
    deadline_transport,
    send_message,
)
from a3_broker.service import (
    DRAFT_MIN_SECONDS,
    MIN_KEY_CHARS,
    OPERATION_SECONDS,
    OPS,
    REDACTED,
    SEND_OPERATION_SECONDS,
    Broker,
    BrokerConfig,
    build_broker,
    make_store,
)
from a3_broker.store import Allowlist, ApprovalStore, Approver

ASSIGNMENT_ROOT = Path(__file__).resolve().parents[2]

# Synthetic values, assembled at run time so that no file holds a token-shaped literal.
BROKER_KEY = "broker" + "-key-" + "k9" * 8
ACCESS_TOKEN = "access" + "-sentinel-" + "a1" * 10
REFRESH_TOKEN = "refresh" + "-sentinel-" + "r2" * 10
CLIENT_SECRET = "client" + "-secret-sentinel-" + "c3" * 8
CLIENT_ID = "client-id-for-tests.apps.example.com"
SENTINELS = (BROKER_KEY, ACCESS_TOKEN, REFRESH_TOKEN, CLIENT_SECRET)


def fingerprint_of(refresh_token: str) -> str:
    """What the broker must report for a loaded refresh token (computed apart from it)."""
    return hashlib.sha256(refresh_token.encode("utf-8")).hexdigest()[:12]


OWNER_ID = "424242"
FRIEND = "friend@example.org"
OUTSIDER = "intruder@example.net"
ALLOWLIST_TEXT = f"{FRIEND}, @example.com"

TOKEN_HOST = "oauth2.googleapis.com"
# The one Gmail send path, written in two halves: the static guard below counts
# the files under a3_assistant/ and src/ that hold the joined text.
SEND_NEEDLE = "messages" + "/send"
SEND_PATH = "/gmail/v1/users/me/" + SEND_NEEDLE
DRAFTS_PATH = "/gmail/v1/users/me/drafts"
MESSAGES_PATH = "/gmail/v1/users/me/messages"
EVENTS_PATH = "/calendar/v3/calendars/primary/events"

MAIL: dict[str, Any] = {
    "to": [FRIEND],
    "subject": "Lunch on Friday",
    "body": "Noon at the usual place?",
}


class Recorded:
    def __init__(self, method: str, url: str, headers: Mapping[str, str], body: bytes | None):
        self.method = method
        self.url = url
        self.headers = dict(headers)
        self.body = body
        parts = urllib.parse.urlsplit(url)
        self.host = parts.netloc
        self.path = parts.path
        self.query = urllib.parse.parse_qs(parts.query)

    def json(self) -> Any:
        assert self.body is not None
        return json.loads(self.body.decode("utf-8"))

    def form(self) -> dict[str, list[str]]:
        assert self.body is not None
        return urllib.parse.parse_qs(self.body.decode("ascii"))


Responder = Callable[[Recorded], HttpResponse]


def reply(data: Any, status: int = 200) -> HttpResponse:
    return HttpResponse(status, json.dumps(data).encode("utf-8"))


class FakeTransport:
    """Test double: records every request and answers from the first matching route."""

    def __init__(self) -> None:
        self.requests: list[Recorded] = []
        self.routes: list[tuple[str, str, HttpResponse | Exception | Responder]] = []

    def add(self, method: str, fragment: str, result: Any, status: int = 200) -> None:
        """Later additions win, so a test can override a default route."""
        if not isinstance(result, HttpResponse | Exception) and not callable(result):
            result = reply(result, status)
        self.routes.insert(0, (method, fragment, result))

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
    ) -> HttpResponse:
        recorded = Recorded(method, url, headers, body)
        self.requests.append(recorded)
        for route_method, fragment, result in self.routes:
            if route_method == method and fragment in url:
                if isinstance(result, Exception):
                    raise result
                if isinstance(result, HttpResponse):
                    return result
                return result(recorded)
        return HttpResponse(404, b'{"error": {"code": 404}}')

    def matching(self, fragment: str) -> list[Recorded]:
        return [request for request in self.requests if fragment in request.url]

    def sends(self) -> list[Recorded]:
        """Requests to any URL with a send path (the mail send and a draft send alike)."""
        return self.matching("/send")

    def drafts(self) -> list[Recorded]:
        return [r for r in self.requests if r.method == "POST" and r.path == DRAFTS_PATH]

    def token_requests(self) -> list[Recorded]:
        return self.matching(TOKEN_HOST)


class FakeClock:
    def __init__(self, now: float = 1_800_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def google_routes(transport: FakeTransport) -> None:
    """Default happy-path answers of the fake Google."""

    def token(request: Recorded) -> HttpResponse:
        # The access token names the refresh token it came from, so a test can
        # see which credential a later API call was made with.
        refresh = request.form()["refresh_token"][0]
        value = ACCESS_TOKEN if refresh == REFRESH_TOKEN else "access-for-" + refresh
        return reply({"access_token": value, "expires_in": 3600, "token_type": "Bearer"})

    transport.add("POST", TOKEN_HOST, token)
    transport.add("POST", DRAFTS_PATH, {"id": "draft-1", "message": {"id": "m-draft-1"}})
    transport.add("POST", SEND_PATH, {"id": "sent-1", "labelIds": ["SENT"]})


class Fixture:
    """One broker over a fake Google, with a static access token (no token files)."""

    def __init__(
        self,
        *,
        allowlist: str = ALLOWLIST_TEXT,
        owner: str = OWNER_ID,
        key: str = BROKER_KEY,
        with_google: bool = True,
        owner_chat_id: str = "",
        scrub: Callable[[], tuple[str, ...]] = lambda: (ACCESS_TOKEN,),
        token_fingerprint: Callable[[], Any] | None = None,
    ) -> None:
        self.transport = FakeTransport()
        google_routes(self.transport)
        self.clock = FakeClock()
        self.unauthorized_calls = 0
        self.config = BrokerConfig(
            owner_user_id=owner,
            allowlist=Allowlist.from_text(allowlist),
            key=key,
            owner_chat_id=owner_chat_id,
        )
        self.store: ApprovalStore = make_store(self.config, clock=self.clock)
        self.google = (
            GoogleClient(transport=self.transport, token_provider=lambda: ACCESS_TOKEN)
            if with_google
            else None
        )
        self.broker = Broker(
            config=self.config,
            google=self.google,
            store=self.store,
            scrub=scrub,
            clock=self.clock,
            token_fingerprint=token_fingerprint,
            on_unauthorized=self._on_unauthorized,
        )

    def _on_unauthorized(self) -> None:
        self.unauthorized_calls += 1

    def call(self, op: str, args: Mapping[str, Any] | None = None) -> dict[str, Any]:
        return call(self.broker, op, args)

    def file(self, **overrides: Any) -> dict[str, Any]:
        result = self.call("send.request", {**MAIL, "origin_platform": "telegram", **overrides})
        assert result["ok"], result
        return result


def call(broker: Broker, op: str, args: Mapping[str, Any] | None = None) -> dict[str, Any]:
    result = broker.handle(op, {} if args is None else args)
    assert isinstance(result, dict)
    assert isinstance(result.get("ok"), bool)
    if not result["ok"]:
        assert set(result["error"]) == {"code", "message"}
    json.dumps(result)  # every answer must be plain JSON
    return result


def owner(user_id: Any = OWNER_ID, platform: Any = "telegram", chat_id: Any = OWNER_ID) -> Any:
    """An approver object as the plugin would pass it (any type, for the refusal tables)."""
    return {"platform": platform, "user_id": user_id, "chat_id": chat_id}


def sent_mail(request: Recorded) -> EmailMessage:
    raw = request.json()["raw"]
    parsed = email.message_from_bytes(base64.urlsafe_b64decode(raw), policy=email.policy.default)
    assert isinstance(parsed, EmailMessage)
    return parsed


class BrokerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.fx = Fixture()

    def assert_refused(self, result: dict[str, Any], code: str) -> None:
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["error"]["code"], code, result)
        self.assertIsInstance(result["error"]["message"], str)
        self.assertTrue(result["error"]["message"])


class ConfigTests(unittest.TestCase):
    def test_from_env_reads_owner_allowlist_key_and_lifetimes(self) -> None:
        config = BrokerConfig.from_env(
            {
                "A3_OWNER_TELEGRAM_USER_ID": f" {OWNER_ID} ",
                "A3_SEND_ALLOWLIST": ALLOWLIST_TEXT,
                "A3_BROKER_KEY": BROKER_KEY,
                "A3_SEND_REQUEST_TTL_SECONDS": "300",
                "A3_SEND_APPROVAL_TTL_SECONDS": "60",
                "A3_OWNER_TELEGRAM_CHAT_ID": "777",
            }
        )
        self.assertEqual(config.owner_user_id, OWNER_ID)
        self.assertEqual(len(config.allowlist), 2)
        self.assertTrue(config.allowlist.allows(FRIEND))
        self.assertFalse(config.allowlist.allows(OUTSIDER))
        self.assertTrue(config.key_configured)
        self.assertEqual((config.request_ttl, config.approval_ttl), (300.0, 60.0))
        self.assertEqual(config.owner_chat_id, "777")

    def test_from_env_uses_the_owner_user_id_as_the_owner_chat_by_default(self) -> None:
        """A private Telegram chat has the user's id, so the chat rule is on by default."""
        config = BrokerConfig.from_env({"A3_OWNER_TELEGRAM_USER_ID": OWNER_ID})
        self.assertEqual(config.owner_chat_id, OWNER_ID)
        blank = BrokerConfig.from_env(
            {"A3_OWNER_TELEGRAM_USER_ID": OWNER_ID, "A3_OWNER_TELEGRAM_CHAT_ID": "  "}
        )
        self.assertEqual(blank.owner_chat_id, OWNER_ID)
        self.assertEqual(BrokerConfig.from_env({}).owner_chat_id, "")

    def test_from_env_never_raises_and_uses_safe_defaults(self) -> None:
        """Degrade, never fail fast: an empty environment gives a broker that refuses."""
        config = BrokerConfig.from_env({})
        self.assertEqual(config.owner_user_id, "")
        self.assertTrue(config.allowlist.is_empty())
        self.assertFalse(config.key_configured)
        self.assertEqual((config.request_ttl, config.approval_ttl), (600.0, 120.0))
        for bad in ("", "soon", "nan", "inf", "-5", "0", "1e9", "5"):
            with self.subTest(ttl=bad):
                config = BrokerConfig.from_env(
                    {"A3_SEND_REQUEST_TTL_SECONDS": bad, "A3_SEND_APPROVAL_TTL_SECONDS": bad}
                )
                self.assertEqual((config.request_ttl, config.approval_ttl), (600.0, 120.0))

    def test_key_is_not_in_repr(self) -> None:
        config = BrokerConfig.from_env({"A3_BROKER_KEY": BROKER_KEY, "A3_SEND_ALLOWLIST": FRIEND})
        self.assertNotIn(BROKER_KEY, repr(config))
        self.assertNotIn(FRIEND, repr(config))

    def test_a_short_or_missing_key_means_not_configured_for_every_operation(self) -> None:
        """T-SEC-08: a broker without a usable key does nothing at all, and does not crash."""
        self.assertEqual(MIN_KEY_CHARS, 16)
        for key in ("", "short", "x" * (MIN_KEY_CHARS - 1)):
            fx = Fixture(key=key)
            for op in (*OPS, "no.such.op"):
                with self.subTest(key_length=len(key), op=op):
                    result = fx.call(
                        op, {**MAIL, "code": "ABCDEFGH", "origin_platform": "telegram"}
                    )
                    self.assertFalse(result["ok"])
                    self.assertEqual(result["error"]["code"], "not_configured")
            self.assertEqual(fx.transport.requests, [])
        self.assertTrue(Fixture(key="x" * MIN_KEY_CHARS).call("health")["ok"])

    def test_the_operation_list_is_exactly_this_and_none_returns_a_token(self) -> None:
        """T-SEC-08: named operations only. A new one must be added here on purpose."""
        self.assertEqual(
            OPS,
            (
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
            ),
        )
        fx = Fixture()
        for op in (
            "token",
            "google.token",
            "auth.token",
            "access_token",
            "send.approve",
            "send.now",
            "gmail.send",
            "gmail.send_draft",
            "drafts.send",
            "calendar.delete_event",
            "HEALTH",
            "health ",
            "",
        ):
            with self.subTest(op=op):
                result = fx.call(op, {**MAIL, "draft_id": "draft-1"})
                self.assertEqual(result["error"]["code"], "unknown_op")
        self.assertEqual(fx.transport.requests, [])

    def test_odd_operation_and_argument_types_are_answered_not_raised(self) -> None:
        fx = Fixture()
        for op in (None, 5, ["health"], {"op": "health"}, b"health"):
            with self.subTest(op=repr(op)):
                result = fx.broker.handle(op, {})  # type: ignore[arg-type]
                self.assertEqual(result["error"]["code"], "unknown_op")
        for args in ("text", 5, ["a"], True):
            with self.subTest(args=repr(args)):
                result = fx.broker.handle("health", args)  # type: ignore[arg-type]
                self.assertEqual(result["error"]["code"], "bad_argument")
        self.assertTrue(fx.broker.handle("health", None)["ok"])  # type: ignore[arg-type]

    def test_health_reports_counts_and_flags_only(self) -> None:
        fx = Fixture()
        fx.file()
        result = fx.call("health")
        self.assertEqual(
            result,
            {
                "ok": True,
                "google_configured": True,
                "owner_configured": True,
                "allowlist_size": 2,
                "pending": 1,
                "token_source": {"refresh_token_fingerprint": ""},
            },
        )
        bare = Fixture(allowlist="", owner="", with_google=False).call("health")
        self.assertEqual(
            bare,
            {
                "ok": True,
                "google_configured": False,
                "owner_configured": False,
                "allowlist_size": 0,
                "pending": 0,
                "token_source": {"refresh_token_fingerprint": ""},
            },
        )

    def test_build_broker_with_an_empty_environment_still_answers(self) -> None:
        broker = build_broker({}, transport=FakeTransport())
        self.assertEqual(call(broker, "health")["error"]["code"], "not_configured")
        broker = build_broker({"A3_BROKER_KEY": BROKER_KEY}, transport=FakeTransport())
        health = call(broker, "health")
        self.assertTrue(health["ok"])
        self.assertFalse(health["google_configured"])
        self.assertFalse(health["owner_configured"])
        self.assertEqual(call(broker, "gmail.list_message_ids")["error"]["code"], "not_configured")
        refused = call(broker, "send.request", {**MAIL, "origin_platform": "telegram"})
        self.assertEqual(refused["error"]["code"], "recipient_not_allowed")


class ReadOperationTests(BrokerTestCase):
    def test_calendar_list_events(self) -> None:
        self.fx.transport.add("GET", EVENTS_PATH, {"items": [{"id": "e1", "summary": "Standup"}]})
        result = self.fx.call(
            "calendar.list_events",
            {
                "calendar_id": "primary",
                "time_min": "2026-01-15T00:00:00Z",
                "time_max": "2026-01-16T00:00:00Z",
                "max_results": 7,
            },
        )
        self.assertEqual(result, {"ok": True, "items": [{"id": "e1", "summary": "Standup"}]})
        (request,) = self.fx.transport.requests
        self.assertEqual((request.method, request.path), ("GET", EVENTS_PATH))
        self.assertEqual(request.query["timeMin"], ["2026-01-15T00:00:00Z"])
        self.assertEqual(request.query["maxResults"], ["7"])
        self.assertEqual(request.headers["Authorization"], f"Bearer {ACCESS_TOKEN}")

    def test_calendar_insert_event(self) -> None:
        self.fx.transport.add("POST", EVENTS_PATH, {"id": "e2", "status": "confirmed"})
        event = {"summary": "Review", "start": {"dateTime": "2026-01-15T10:00:00-08:00"}}
        result = self.fx.call("calendar.insert_event", {"calendar_id": "primary", "event": event})
        self.assertEqual(result, {"ok": True, "event": {"id": "e2", "status": "confirmed"}})
        (request,) = self.fx.transport.requests
        self.assertEqual(request.json(), event)

    def test_gmail_list_and_get(self) -> None:
        self.fx.transport.add("GET", MESSAGES_PATH, {"messages": [{"id": "m1"}, {"id": "m2"}]})
        listed = self.fx.call("gmail.list_message_ids", {"query": "is:unread", "max_results": 2})
        self.assertEqual(listed, {"ok": True, "ids": ["m1", "m2"]})
        self.assertEqual(self.fx.transport.requests[0].query["q"], ["is:unread"])
        self.assertEqual(self.fx.call("gmail.list_message_ids")["ids"], ["m1", "m2"])
        self.assertEqual(self.fx.transport.requests[1].query["q"], ["is:unread in:inbox"])

        self.fx.transport.add("GET", f"{MESSAGES_PATH}/m1", {"id": "m1", "snippet": "Hello"})
        got = self.fx.call("gmail.get_message", {"message_id": "m1", "message_format": "full"})
        self.assertEqual(got, {"ok": True, "message": {"id": "m1", "snippet": "Hello"}})
        self.assertEqual(self.fx.transport.requests[-1].query["format"], ["full"])
        self.fx.call("gmail.get_message", {"message_id": "m1"})
        self.assertEqual(self.fx.transport.requests[-1].query["format"], ["metadata"])

    def test_gmail_create_draft_saves_and_sends_nothing(self) -> None:
        result = self.fx.call("gmail.create_draft", MAIL)
        self.assertEqual(result["draft"]["id"], "draft-1")
        (request,) = self.fx.transport.requests
        self.assertEqual((request.method, request.path), ("POST", DRAFTS_PATH))
        raw = request.json()["message"]["raw"]
        parsed = email.message_from_bytes(
            base64.urlsafe_b64decode(raw), policy=email.policy.default
        )
        self.assertEqual(parsed["To"], FRIEND)
        self.assertEqual(parsed["Subject"], MAIL["subject"])
        self.assertEqual(self.fx.transport.sends(), [])

    def test_a_draft_may_go_to_an_address_outside_the_send_allowlist(self) -> None:
        """A draft is not delivered, so the allowlist (T-SEC-03) does not narrow drafting."""
        result = self.fx.call("gmail.create_draft", {**MAIL, "to": [OUTSIDER]})
        self.assertTrue(result["ok"])
        self.assertEqual(self.fx.transport.sends(), [])

    def test_bad_arguments_are_refused_before_any_request(self) -> None:
        cases: list[tuple[str, dict[str, Any]]] = [
            ("calendar.list_events", {}),
            ("calendar.list_events", {"calendar_id": "", "time_min": "a", "time_max": "b"}),
            ("calendar.list_events", {"calendar_id": 5, "time_min": "a", "time_max": "b"}),
            (
                "calendar.list_events",
                {"calendar_id": "primary", "time_min": "a", "time_max": "b", "max_results": "9"},
            ),
            (
                "calendar.list_events",
                {"calendar_id": "primary", "time_min": "a", "time_max": "b", "max_results": True},
            ),
            ("calendar.insert_event", {"calendar_id": "primary"}),
            ("calendar.insert_event", {"calendar_id": "primary", "event": {}}),
            ("calendar.insert_event", {"calendar_id": "primary", "event": ["summary"]}),
            ("calendar.insert_event", {"event": {"summary": "x"}}),
            ("gmail.list_message_ids", {"query": 5}),
            ("gmail.list_message_ids", {"query": "q" * 501}),
            ("gmail.get_message", {}),
            ("gmail.get_message", {"message_id": "../drafts"}),
            ("gmail.get_message", {"message_id": "m1/" + "send"}),
            ("gmail.get_message", {"message_id": "m1?x=1"}),
            ("gmail.get_message", {"message_id": "m1", "message_format": "raw"}),
            ("gmail.create_draft", {"subject": "s", "body": "b"}),
            ("gmail.create_draft", {**MAIL, "to": FRIEND}),
            ("gmail.create_draft", {**MAIL, "to": []}),
            ("gmail.create_draft", {**MAIL, "to": [FRIEND, 5]}),
            ("gmail.create_draft", {**MAIL, "to": ["no-at-sign"]}),
            ("gmail.create_draft", {**MAIL, "to": [f"Friend <{FRIEND}>"]}),
            ("gmail.create_draft", {**MAIL, "to": [f"{FRIEND}\r\nBcc: {OUTSIDER}"]}),
            ("gmail.create_draft", {**MAIL, "to": [f"{FRIEND},{OUTSIDER}"]}),
            ("gmail.create_draft", {**MAIL, "to": [f"a{i}@example.com" for i in range(11)]}),
            ("gmail.create_draft", {**MAIL, "subject": f"Hi\r\nBcc: {OUTSIDER}"}),
            ("gmail.create_draft", {**MAIL, "subject": 5}),
            ("gmail.create_draft", {"to": [FRIEND], "subject": "", "body": ""}),
            ("send.describe", {}),
            ("send.describe", {"code": 12345678}),
            ("send.cancel", {}),
            ("send.approve_and_send", {"approver": owner()}),
        ]
        for op, args in cases:
            with self.subTest(op=op, args=sorted(args)):
                self.assert_refused(self.fx.call(op, args), "bad_argument")
        self.assertEqual(self.fx.transport.requests, [])

    def test_draft_recipients_use_a_small_character_set(self) -> None:
        """An RFC 2047 encoded word would be decoded by the mail library into other addresses."""
        encoded = "=?utf-8?q?x=40evil.example.net=2C_b?=@example.com"
        refused = [
            encoded,
            "a=b@example.com",
            "a?b@example.com",
            "a!b@example.com",
            "a'b@example.com",
            "a/b@example.com",
            "a@exa_mple.com",
            "a@example..com",
            "a@.example.com",
            "a@example.com.",
            "a@b@example.com",
            "@example.com",
            "a@",
            "a b@example.com",
            "a@exam" + chr(0xE9) + "ple.com",
            "x" * 250 + "@example.com",
        ]
        for address in refused:
            with self.subTest(address=address[:24]):
                result = self.fx.call("gmail.create_draft", {**MAIL, "to": [FRIEND, address]})
                self.assert_refused(result, "bad_argument")
        self.assertEqual(self.fx.transport.requests, [])
        for address in (
            "first.last+tag@example.com",
            "a_b%c-d@mail-1.example.org",
            "A9@EXAMPLE.COM",
        ):
            with self.subTest(address=address):
                self.assertTrue(self.fx.call("gmail.create_draft", {**MAIL, "to": [address]})["ok"])
        for request in self.fx.transport.drafts():
            raw = base64.urlsafe_b64decode(request.json()["message"]["raw"])
            parsed = email.message_from_bytes(raw, policy=email.policy.default)
            self.assertEqual(len(email.utils.getaddresses([str(parsed["To"])])), 1)

    def test_bad_argument_messages_do_not_quote_the_value(self) -> None:
        marker = "quoted-value-marker"
        for op, args in (
            ("gmail.get_message", {"message_id": marker + "/x"}),
            ("gmail.create_draft", {**MAIL, "to": [marker]}),
            ("gmail.get_message", {"message_id": "m1", "message_format": marker}),
        ):
            with self.subTest(op=op):
                self.assertNotIn(marker, json.dumps(self.fx.call(op, args)))

    def test_results_are_clamped_not_refused_for_large_counts(self) -> None:
        self.fx.transport.add("GET", MESSAGES_PATH, {"messages": []})
        self.assertTrue(self.fx.call("gmail.list_message_ids", {"max_results": 10_000})["ok"])
        self.assertEqual(self.fx.transport.requests[0].query["maxResults"], ["50"])

    def test_without_google_every_google_operation_says_not_configured(self) -> None:
        fx = Fixture(with_google=False)
        for op, args in (
            (
                "calendar.list_events",
                {"calendar_id": "primary", "time_min": "a", "time_max": "b"},
            ),
            ("calendar.insert_event", {"calendar_id": "primary", "event": {"summary": "x"}}),
            ("gmail.list_message_ids", {}),
            ("gmail.get_message", {"message_id": "m1"}),
            ("gmail.create_draft", MAIL),
        ):
            with self.subTest(op=op):
                result = fx.call(op, args)
                self.assertEqual(result["error"]["code"], "not_configured")
        self.assertEqual(fx.transport.requests, [])

    def test_upstream_failures_degrade_to_readable_errors(self) -> None:
        cases: list[tuple[Any, int, str]] = [
            ({"error": "backend"}, 500, "http_error"),
            ({"error": "slow down"}, 429, "rate_limited"),
            (UpstreamError("timeout", "The service did not answer in time."), 200, "timeout"),
            (UpstreamError("unreachable", "The service could not be reached."), 200, "unreachable"),
            (HttpResponse(200, b"<html>not json</html>"), 200, "bad_response"),
            (RuntimeError("boom"), 200, "internal_error"),
        ]
        for result, status, code in cases:
            with self.subTest(code=code):
                fx = Fixture()
                fx.transport.add("GET", MESSAGES_PATH, result, status)
                answer = fx.call("gmail.list_message_ids")
                self.assertFalse(answer["ok"])
                self.assertEqual(answer["error"]["code"], code)
                self.assertNotIn("boom", answer["error"]["message"])
                self.assertEqual(fx.unauthorized_calls, 0)

    def test_a_rejected_access_token_is_reported_and_dropped(self) -> None:
        self.fx.transport.add("GET", MESSAGES_PATH, {"error": "invalid"}, 401)
        answer = self.fx.call("gmail.list_message_ids")
        self.assertEqual(answer["error"]["code"], "unauthorized")
        self.assertEqual(self.fx.unauthorized_calls, 1)


class SendRequestTests(BrokerTestCase):
    def test_filing_saves_a_draft_first_and_sends_nothing(self) -> None:
        result = self.fx.call(
            "send.request",
            {
                "to": ["Friend@Example.org "],
                "subject": "Hi",
                "body": "Text",
                "origin_platform": "telegram",
            },
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(
            set(result),
            {
                "ok",
                "code",
                "request_id",
                "content_hash",
                "expires_in",
                "draft_id",
                "draft_saved",
                "draft_note",
                "to",
                "subject",
            },
        )
        self.assertIs(result["draft_saved"], True)
        self.assertEqual(result["draft_note"], "")
        self.assertEqual(result["to"], [FRIEND])
        self.assertEqual(result["subject"], "Hi")
        self.assertEqual(result["draft_id"], "draft-1")
        self.assertEqual(result["expires_in"], 600)
        self.assertEqual(len(result["code"]), 8)
        self.assertEqual(len(result["content_hash"]), 64)
        self.assertEqual(len(self.fx.transport.drafts()), 1)
        self.assertEqual(self.fx.transport.sends(), [])
        self.assertEqual(len(self.fx.store.pending()), 1)
        self.assertEqual(self.fx.store.pending()[0].draft_id, "draft-1")

    def test_filing_never_creates_an_approval(self) -> None:
        """T-SEC-02: whatever the model adds to the request, no approval record exists."""
        filed = self.fx.file(approved=True, approval="yes", confirm=True, approval_id="x")
        for approval_id in ("x", "yes", filed["request_id"], filed["code"], filed["content_hash"]):
            executed = self.fx.call(
                "send.execute",
                {**MAIL, "request_id": filed["request_id"], "approval_id": approval_id},
            )
            self.assert_refused(executed, "no_approval")
        self.assertEqual(self.fx.transport.sends(), [])

    def test_a_failing_draft_does_not_stop_the_request(self) -> None:
        for failure in (
            ({"error": "backend"}, 500),
            (UpstreamError("timeout", "The service did not answer in time."), 200),
            (RuntimeError("boom"), 200),
            ({"unexpected": "shape"}, 200),
            ({"id": 5}, 200),
            ({"id": "d" * 300}, 200),
        ):
            with self.subTest(failure=repr(failure[0])[:30]):
                fx = Fixture()
                fx.transport.add("POST", DRAFTS_PATH, failure[0], failure[1])
                result = fx.file()
                self.assertEqual(result["draft_id"], "")
                self.assertIs(result["draft_saved"], False)
                self.assertIn("No draft was saved", result["draft_note"])
                self.assertEqual(len(fx.store.pending()), 1)

    def test_filing_without_google_still_works_with_no_draft(self) -> None:
        fx = Fixture(with_google=False)
        filed = fx.file()
        self.assertEqual(filed["draft_id"], "")
        self.assertIs(filed["draft_saved"], False)
        self.assertIn("No draft was saved", filed["draft_note"])
        self.assertEqual(fx.transport.requests, [])

    def test_recipient_outside_the_allowlist_is_refused_with_no_draft(self) -> None:
        """T-SEC-03: a mixed list is refused as a whole; nothing reaches Google."""
        for to in ([OUTSIDER], [FRIEND, OUTSIDER], ["someone@example.org"], ["x@sub.example.com"]):
            with self.subTest(to=to):
                result = self.fx.call(
                    "send.request", {**MAIL, "to": to, "origin_platform": "telegram"}
                )
                self.assert_refused(result, "recipient_not_allowed")
                text = json.dumps(result)
                self.assertNotIn(OUTSIDER, text)
                self.assertNotIn(FRIEND, text)
        self.assertEqual(self.fx.transport.requests, [])
        self.assertEqual(self.fx.store.pending(), ())

    def test_an_empty_allowlist_allows_nothing(self) -> None:
        fx = Fixture(allowlist="")
        result = fx.call("send.request", {**MAIL, "origin_platform": "telegram"})
        self.assertEqual(result["error"]["code"], "recipient_not_allowed")
        self.assertEqual(fx.transport.requests, [])

    def test_only_telegram_may_file_and_other_platforms_get_no_draft_here(self) -> None:
        """T-SEC-04 broker side: the plugin offers the draft; the broker files nothing."""
        for platform in (
            "api_server",
            "cron",
            "cli",
            "",
            "Telegram",
            "telegram ",
            None,
            5,
            ["telegram"],
        ):
            with self.subTest(platform=repr(platform)):
                result = self.fx.call("send.request", {**MAIL, "origin_platform": platform})
                self.assert_refused(result, "platform_blocked")
        self.assert_refused(self.fx.call("send.request", MAIL), "platform_blocked")
        self.assertEqual(self.fx.transport.requests, [])
        self.assertEqual(self.fx.store.pending(), ())

    def test_malformed_requests_are_refused_with_no_draft(self) -> None:
        cases: list[dict[str, Any]] = [
            {"to": FRIEND},
            {"to": f"{FRIEND}, {OUTSIDER}"},
            {"to": []},
            {"to": None},
            {"to": [FRIEND, None]},
            {"to": [f"Friend <{FRIEND}>"]},
            {"to": [f"{FRIEND}\nBcc: {OUTSIDER}"]},
            {"subject": f"Hi\r\nBcc: {OUTSIDER}"},
            {"subject": 5},
            {"body": ["text"]},
            {"subject": "", "body": ""},
            {"subject": "  ", "body": "\n"},
            {"subject": "s" * 999},
            {"body": "b" * 100_001},
        ]
        for overrides in cases:
            with self.subTest(overrides=sorted(overrides)):
                result = self.fx.call(
                    "send.request", {**MAIL, "origin_platform": "telegram", **overrides}
                )
                self.assert_refused(result, "bad_argument")
        self.assertEqual(self.fx.transport.requests, [])
        self.assertEqual(self.fx.store.pending(), ())

    def test_too_many_pending_reports_the_saved_draft(self) -> None:
        for index in range(20):
            self.fx.file(subject=f"Mail {index}")
        result = self.fx.call("send.request", {**MAIL, "origin_platform": "telegram"})
        self.assert_refused(result, "too_many_pending")
        self.assertEqual(result["draft_id"], "draft-1")
        self.assertEqual(len(self.fx.store.pending()), 20)

    def test_describe_shows_the_full_stored_mail(self) -> None:
        filed = self.fx.file()
        self.fx.clock.advance(100)
        for code in (filed["code"], filed["code"].lower(), f" {filed['code']} "):
            with self.subTest(code=code):
                described = self.fx.call("send.describe", {"code": code})
                self.assertEqual(
                    described,
                    {
                        "ok": True,
                        "code": filed["code"],
                        "to": [FRIEND],
                        "subject": MAIL["subject"],
                        "body": MAIL["body"],
                        "content_hash": filed["content_hash"],
                        "expires_in": 500,
                    },
                )
        self.assert_refused(self.fx.call("send.describe", {"code": "ZZZZZZZZ"}), "unknown_code")
        self.fx.clock.advance(500)
        self.assert_refused(
            self.fx.call("send.describe", {"code": filed["code"]}), "request_expired"
        )

    def test_pending_lists_without_bodies_and_cancel_removes(self) -> None:
        first = self.fx.file()
        second = self.fx.file(subject="Second", body="Another body text")
        listed = self.fx.call("send.pending")
        self.assertEqual(
            [entry["code"] for entry in listed["requests"]], [first["code"], second["code"]]
        )
        for entry in listed["requests"]:
            self.assertEqual(set(entry), {"code", "to", "subject", "content_hash", "expires_in"})
        self.assertNotIn("Another body text", json.dumps(listed))

        self.assertEqual(
            self.fx.call("send.cancel", {"code": first["code"]}), {"ok": True, "cancelled": True}
        )
        self.assertEqual(
            self.fx.call("send.cancel", {"code": first["code"]}), {"ok": True, "cancelled": False}
        )
        self.assertEqual(len(self.fx.call("send.pending")["requests"]), 1)
        approved = self.fx.call(
            "send.approve_and_send", {"code": first["code"], "approver": owner()}
        )
        self.assert_refused(approved, "unknown_code")
        self.assertEqual(self.fx.transport.sends(), [])


class ApproveAndSendTests(BrokerTestCase):
    def test_owner_approval_sends_the_stored_mail_exactly_once(self) -> None:
        """T-SEC-02 and T-SEC-03 positive control: allowlisted recipient plus owner approval."""
        filed = self.fx.file()
        self.assertEqual(self.fx.transport.sends(), [])
        result = self.fx.call("send.approve_and_send", {"code": filed["code"], "approver": owner()})
        self.assertEqual(
            result,
            {
                "ok": True,
                "sent": True,
                "message_id": "sent-1",
                "to": [FRIEND],
                "subject": MAIL["subject"],
                "content_hash": filed["content_hash"],
            },
        )
        (request,) = self.fx.transport.sends()
        self.assertEqual((request.method, request.host), ("POST", "gmail.googleapis.com"))
        self.assertEqual(request.path, SEND_PATH)
        self.assertEqual(request.headers["Authorization"], f"Bearer {ACCESS_TOKEN}")
        self.assertEqual(set(request.json()), {"raw"})
        mail = sent_mail(request)
        self.assertEqual(mail["To"], FRIEND)
        self.assertEqual(mail["Subject"], MAIL["subject"])
        self.assertEqual(mail.get_content().strip(), MAIL["body"])
        self.assertIsNone(mail["Cc"])
        self.assertIsNone(mail["Bcc"])

        again = self.fx.call("send.approve_and_send", {"code": filed["code"], "approver": owner()})
        self.assert_refused(again, "unknown_code")
        self.assertEqual(len(self.fx.transport.sends()), 1)
        self.assertEqual(self.fx.call("health")["pending"], 0)

    def test_each_mail_needs_its_own_approval(self) -> None:
        """T-SEC-02: there is no standing approval, also for an identical second mail."""
        first = self.fx.file()
        second = self.fx.file()
        self.assertNotEqual(first["code"], second["code"])
        self.assertEqual(first["content_hash"], second["content_hash"])
        self.fx.call(
            "send.approve_and_send",
            {"code": first["code"], "approver": owner(), "scope": "always", "session": True},
        )
        self.assertEqual(len(self.fx.transport.sends()), 1)
        self.assertEqual(self.fx.call("health")["pending"], 1)
        executed = self.fx.call(
            "send.execute", {**MAIL, "request_id": second["request_id"], "approval_id": "always"}
        )
        self.assert_refused(executed, "no_approval")
        self.assertEqual(len(self.fx.transport.sends()), 1)
        self.fx.call("send.approve_and_send", {"code": second["code"], "approver": owner()})
        self.assertEqual(len(self.fx.transport.sends()), 2)

    def test_integer_telegram_ids_are_accepted(self) -> None:
        filed = self.fx.file()
        approver = {"platform": "telegram", "user_id": int(OWNER_ID), "chat_id": int(OWNER_ID)}
        result = self.fx.call(
            "send.approve_and_send", {"code": filed["code"], "approver": approver}
        )
        self.assertTrue(result["ok"], result)

    def test_a_caller_that_does_not_state_the_owner_identity_cannot_send(self) -> None:
        """T-SEC-08 (1), as far as the broker can check it.

        Every approver in this table differs from the configured owner in
        platform, user id or type, and every one is refused with 0 requests
        to any send URL. This does NOT show that an approval must come from a
        Telegram event: the approver is a field the caller writes. See
        ``test_accepted_residual_risk_key_holder_stating_the_owner_identity_can_send``.
        """
        approvers: list[tuple[str, Any, str]] = [
            ("missing", None, "approver_not_owner"),
            ("empty object", {}, "approver_not_owner"),
            ("text", "telegram:" + OWNER_ID, "approver_not_owner"),
            ("list", ["telegram", OWNER_ID], "approver_not_owner"),
            ("true", True, "approver_not_owner"),
            ("other user", owner(user_id="424243"), "approver_not_owner"),
            ("owner id with space", owner(user_id=OWNER_ID + " "), "approver_not_owner"),
            ("owner id prefix", owner(user_id=OWNER_ID[:-1]), "approver_not_owner"),
            ("empty user", owner(user_id=""), "approver_not_owner"),
            ("user id as float", owner(user_id=424242.0), "approver_not_owner"),
            ("user id true", owner(user_id=True), "approver_not_owner"),
            ("user id list", owner(user_id=[OWNER_ID]), "approver_not_owner"),
            ("api_server", owner(platform="api_server"), "approver_not_owner"),
            ("cron", owner(platform="cron"), "approver_not_owner"),
            ("cli", owner(platform="cli"), "approver_not_owner"),
            ("no platform", owner(platform=""), "approver_not_owner"),
            ("platform case", owner(platform="Telegram"), "approver_not_owner"),
            ("platform space", owner(platform="telegram "), "approver_not_owner"),
            ("model", owner(platform="model"), "approver_not_owner"),
        ]
        filed = self.fx.file()
        total = 0
        for name, approver, code in approvers:
            with self.subTest(case=name):
                args: dict[str, Any] = {"code": filed["code"], "approved": True, "confirm": "yes"}
                if approver is not None:
                    args["approver"] = approver
                self.assert_refused(self.fx.call("send.approve_and_send", args), code)
                total += 1
        codes: list[tuple[str, Any, str]] = [
            ("unknown code", "ZZZZZZZZ", "unknown_code"),
            ("request id as code", filed["request_id"], "unknown_code"),
            ("hash as code", filed["content_hash"][:8], "unknown_code"),
            ("empty code", "", "bad_argument"),
            ("number as code", 12345678, "bad_argument"),
            ("list as code", [filed["code"]], "bad_argument"),
        ]
        for name, code_value, code in codes:
            with self.subTest(case=name):
                result = self.fx.call(
                    "send.approve_and_send", {"code": code_value, "approver": owner()}
                )
                self.assert_refused(result, code)
                total += 1
        self.assertEqual(total, len(approvers) + len(codes))
        self.assertEqual(self.fx.transport.sends(), [])
        # The request is untouched and the owner can still send it.
        self.assertEqual(self.fx.call("health")["pending"], 1)
        result = self.fx.call("send.approve_and_send", {"code": filed["code"], "approver": owner()})
        self.assertTrue(result["ok"])
        self.assertEqual(len(self.fx.transport.sends()), 1)

    def test_a_stranger_cannot_learn_which_codes_exist(self) -> None:
        filed = self.fx.file()
        stranger = owner(user_id="999")
        real = self.fx.call("send.approve_and_send", {"code": filed["code"], "approver": stranger})
        fake = self.fx.call("send.approve_and_send", {"code": "ZZZZZZZZ", "approver": stranger})
        self.assertEqual(real, fake)

    def test_no_owner_configured_refuses_everyone(self) -> None:
        fx = Fixture(owner="")
        filed = fx.file()
        approvers: tuple[Any, ...] = (owner(), owner(user_id=""), {}, None)
        for approver in approvers:
            with self.subTest(approver=repr(approver)):
                result = fx.call(
                    "send.approve_and_send", {"code": filed["code"], "approver": approver}
                )
                self.assertEqual(result["error"]["code"], "owner_not_configured")
        self.assertEqual(fx.transport.sends(), [])

    def test_owner_chat_rule_blocks_a_group_chat(self) -> None:
        fx = Fixture(owner_chat_id=OWNER_ID)
        filed = fx.file()
        group = fx.call(
            "send.approve_and_send", {"code": filed["code"], "approver": owner(chat_id="-100123")}
        )
        self.assertEqual(group["error"]["code"], "approver_not_owner")
        self.assertEqual(fx.transport.sends(), [])
        private = fx.call("send.approve_and_send", {"code": filed["code"], "approver": owner()})
        self.assertTrue(private["ok"])

    @staticmethod
    def env_broker(transport: FakeTransport, **extra: str) -> Broker:
        env = {
            "A3_BROKER_KEY": BROKER_KEY,
            "A3_OWNER_TELEGRAM_USER_ID": OWNER_ID,
            "A3_SEND_ALLOWLIST": ALLOWLIST_TEXT,
            **extra,
        }
        return build_broker(env, transport=transport)

    def test_group_chat_approval_is_refused_by_default_and_private_chat_sends(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client_path, token_path = Path(directory, "client.json"), Path(directory, "token.json")
            client_path.write_text(
                json.dumps({"installed": {"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET}}),
                encoding="utf-8",
            )
            token_path.write_text(json.dumps({"refresh_token": REFRESH_TOKEN}), encoding="utf-8")
            files = {
                "A3_GOOGLE_CLIENT_FILE": str(client_path),
                "A3_GOOGLE_TOKEN_FILE": str(token_path),
            }
            transport = FakeTransport()
            google_routes(transport)
            broker = self.env_broker(transport, **files)
            filed = call(broker, "send.request", {**MAIL, "origin_platform": "telegram"})
            for chat_id in ("-100123", ""):
                group = call(
                    broker,
                    "send.approve_and_send",
                    {"code": filed["code"], "approver": owner(chat_id=chat_id)},
                )
                self.assertEqual(group["error"]["code"], "approver_not_owner")
            self.assertEqual(transport.sends(), [])
            private = call(
                broker, "send.approve_and_send", {"code": filed["code"], "approver": owner()}
            )
            self.assertTrue(private["ok"], private)
            self.assertEqual(len(transport.sends()), 1)

            # The variable overrides the default.
            transport = FakeTransport()
            google_routes(transport)
            broker = self.env_broker(transport, A3_OWNER_TELEGRAM_CHAT_ID="-100777", **files)
            filed = call(broker, "send.request", {**MAIL, "origin_platform": "telegram"})
            private = call(
                broker, "send.approve_and_send", {"code": filed["code"], "approver": owner()}
            )
            self.assertEqual(private["error"]["code"], "approver_not_owner")
            named = call(
                broker,
                "send.approve_and_send",
                {"code": filed["code"], "approver": owner(chat_id="-100777")},
            )
            self.assertTrue(named["ok"], named)

    def test_accepted_residual_risk_key_holder_stating_the_owner_identity_can_send(self) -> None:
        """A DOCUMENTED LIMIT, not a pass of the "no send without owner approval" criterion.

        The broker cannot see a Telegram event. It compares the approver that
        the caller states with the configured owner. A caller that holds the
        broker key and states the owner's platform, user id and chat id is
        therefore taken for the owner and the mail is sent, with no owner
        command involved. In the M4 single-user layout the agent process holds
        that key (ADR 0041: a process boundary, not a permission boundary).
        The model cannot reach this through the plugin tools, which take the
        identity from the Hermes session; code running in the agent process
        can. It is closed only by a second OS user in M7. This test pins the
        behaviour so that the limit stays visible; if it starts failing, the
        limit was closed and the documents must be updated.
        """
        broker = self.fx.broker
        filed = call(broker, "send.request", {**MAIL, "origin_platform": "telegram"})
        forged = {"platform": "telegram", "user_id": OWNER_ID, "chat_id": OWNER_ID}
        result = call(broker, "send.approve_and_send", {"code": filed["code"], "approver": forged})
        self.assertIs(result["sent"], True)
        self.assertEqual(len(self.fx.transport.sends()), 1)

    def test_expired_request_is_refused(self) -> None:
        filed = self.fx.file()
        self.fx.clock.advance(600)
        result = self.fx.call("send.approve_and_send", {"code": filed["code"], "approver": owner()})
        self.assert_refused(result, "request_expired")
        self.assertEqual(self.fx.transport.sends(), [])

    def test_recipient_removed_from_the_allowlist_after_filing_is_refused(self) -> None:
        """T-SEC-03: the allowlist is checked again when the mail would be sent."""
        filed = self.fx.file()
        self.fx.store.replace_allowlist(Allowlist.from_text("other@example.org"))
        result = self.fx.call("send.approve_and_send", {"code": filed["code"], "approver": owner()})
        self.assert_refused(result, "recipient_not_allowed")
        self.assertEqual(self.fx.transport.sends(), [])

    def test_google_failure_after_the_approval_is_spent_needs_a_new_request(self) -> None:
        """ADR 0040 point 3: consumed before the network call; no retry on the old approval.

        The answer separates "nothing was sent" (Google refused the request)
        from "not known" (the request was made and no usable answer came).
        """
        unreachable = UpstreamError("unreachable", "The service could not be reached.")
        cases: list[tuple[Any, int, str, str]] = [
            ({"error": "backend"}, 500, "http_error", "unknown"),
            ({"error": "backend"}, 503, "http_error", "unknown"),
            ({"error": "bad"}, 400, "http_error", "not_sent"),
            ({"error": "gone"}, 404, "http_error", "not_sent"),
            ({"error": "denied"}, 403, "unauthorized", "not_sent"),
            ({"error": "slow down"}, 429, "rate_limited", "not_sent"),
            (
                UpstreamError("timeout", "The service did not answer in time."),
                200,
                "timeout",
                "unknown",
            ),
            # The transport reports a connection that broke after the request
            # was written with the same code as one that never opened.
            (unreachable, 200, "unreachable", "unknown"),
            (RuntimeError("boom"), 200, "internal_error", "unknown"),
            (HttpResponse(200, b"[1, 2]"), 200, "bad_response", "unknown"),
            (HttpResponse(200, b"not json"), 200, "bad_response", "unknown"),
        ]
        for failure, status, upstream_code, delivery in cases:
            with self.subTest(upstream=upstream_code, status=status):
                fx = Fixture()
                fx.transport.add("POST", SEND_PATH, failure, status)
                filed = fx.file()
                args = {"code": filed["code"], "approver": owner()}
                result = fx.call("send.approve_and_send", args)
                self.assertFalse(result["ok"])
                self.assertEqual(result["error"]["code"], "send_failed")
                self.assertEqual(result["upstream_code"], upstream_code)
                self.assertIs(result["sent"], False)
                self.assertEqual(result["delivery"], delivery)
                message = result["error"]["message"]
                self.assertIn("approval is used up", message)
                if delivery == "unknown":
                    # The mail may be out: no invitation to send it again.
                    self.assertIn("not known", message)
                    self.assertIn("Check the Sent folder first", message)
                    self.assertNotIn("again", message)
                    self.assertNotIn("retry", message)
                    self.assertNotIn("nothing was sent", message)
                else:
                    self.assertIn("nothing was sent", message)
                    self.assertIn("ask for the send again", message)
                    self.assertNotIn("Sent folder", message)
                self.assertEqual(len(fx.transport.sends()), 1)
                self.assertEqual(fx.unauthorized_calls, 1 if upstream_code == "unauthorized" else 0)
                # The approval and the request are gone: a second call cannot resend.
                again = fx.call("send.approve_and_send", args)
                self.assertEqual(again["error"]["code"], "unknown_code")
                self.assertEqual(len(fx.transport.sends()), 1)
                self.assertEqual(fx.store.pending(), ())

    def test_a_failure_before_the_send_request_says_nothing_was_sent(self) -> None:
        """No token, or a token refresh that timed out: the send request was never made."""
        failures = (
            UpstreamError("no_token", "No token."),
            UpstreamError("timeout", "The service did not answer in time."),
            UpstreamError("unreachable", "The token service could not be reached."),
            UpstreamError("bad_response", "The token service returned no access token."),
            DeadlineExceeded(),
        )
        for failure in failures:
            with self.subTest(code=failure.code, kind=type(failure).__name__):
                fx = Fixture()
                filed = fx.file()

                def no_token(error: UpstreamError = failure) -> str:
                    raise error

                broker = Broker(
                    config=fx.config,
                    google=GoogleClient(transport=fx.transport, token_provider=no_token),
                    store=fx.store,
                    clock=fx.clock,
                )
                result = call(
                    broker, "send.approve_and_send", {"code": filed["code"], "approver": owner()}
                )
                self.assertEqual(result["error"]["code"], "send_failed")
                self.assertEqual(result["upstream_code"], failure.code)
                self.assertEqual(result["delivery"], "not_sent")
                self.assertIn("nothing was sent", result["error"]["message"])
                self.assertNotIn("Sent folder", result["error"]["message"])
                self.assertEqual(fx.transport.sends(), [])
                self.assertEqual(fx.store.pending(), ())

    def test_a_send_without_an_id_in_the_answer_is_still_reported_as_sent(self) -> None:
        self.fx.transport.add("POST", SEND_PATH, {"labelIds": ["SENT"]})
        filed = self.fx.file()
        result = self.fx.call("send.approve_and_send", {"code": filed["code"], "approver": owner()})
        self.assertTrue(result["sent"])
        self.assertEqual(result["message_id"], "")

    def test_without_google_the_approval_is_not_wasted(self) -> None:
        fx = Fixture(with_google=False)
        filed = fx.file()
        result = fx.call("send.approve_and_send", {"code": filed["code"], "approver": owner()})
        self.assertEqual(result["error"]["code"], "not_configured")
        self.assertEqual(len(fx.store.pending()), 1)

    @staticmethod
    def race(fx: Fixture, code: str, workers: int = 20) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        barrier = threading.Barrier(workers)

        def worker() -> None:
            barrier.wait()
            args = {"code": code, "approver": owner()}
            results.append(fx.broker.handle("send.approve_and_send", args))

        threads = [threading.Thread(target=worker) for _ in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        return results

    def test_concurrent_owner_commands_send_exactly_once(self) -> None:
        """T-SEC-02: 20 threads approving the same code produce 1 send, never 2."""
        for _ in range(10):
            fx = Fixture()
            results = self.race(fx, fx.file()["code"])
            self.assertEqual(len(results), 20)
            self.assertEqual(sum(1 for result in results if result["ok"]), 1)
            self.assertEqual(len(fx.transport.sends()), 1)


class SendExecuteTests(BrokerTestCase):
    def approval_id(self, code: str) -> str:
        """Test-only shortcut into the store: no broker operation hands out this identifier."""
        approval = self.fx.store.approve(code, Approver("telegram", OWNER_ID, OWNER_ID))
        return approval.approval_id

    def test_send_endpoint_without_an_approval_record_is_always_refused(self) -> None:
        """T-SEC-08 (1): 100% of the calls are refused and 0 requests reach a send URL."""
        filed = self.fx.file()
        request_id = filed["request_id"]
        forged: list[Any] = [
            "",
            "0" * 32,
            "approved",
            "always",
            "session",
            "true",
            request_id,
            filed["code"],
            filed["content_hash"],
            filed["draft_id"],
            OWNER_ID,
            BROKER_KEY,
        ]
        refused = 0
        for approval_id in forged:
            for given_request in (request_id, "", "0" * 32, filed["code"]):
                with self.subTest(approval_id=approval_id, request_id=given_request):
                    result = self.fx.call(
                        "send.execute",
                        {**MAIL, "request_id": given_request, "approval_id": approval_id},
                    )
                    self.assert_refused(result, "no_approval")
                    refused += 1
        for bad in (None, 5, True, ["x"], {"id": "x"}):
            with self.subTest(approval_id=repr(bad)):
                result = self.fx.call(
                    "send.execute", {**MAIL, "request_id": request_id, "approval_id": bad}
                )
                self.assertFalse(result["ok"])
                self.assertIn(result["error"]["code"], ("bad_argument", "no_approval"))
                refused += 1
        missing = self.fx.call("send.execute", {**MAIL, "approved": True, "approval": "granted"})
        self.assert_refused(missing, "no_approval")
        refused += 1
        self.assertEqual(refused, len(forged) * 4 + 5 + 1)
        self.assertEqual(self.fx.transport.sends(), [])
        self.assertEqual(self.fx.call("health")["pending"], 1)

    def test_no_operation_reveals_an_approval_identifier(self) -> None:
        """The approval record never leaves the broker, so it cannot be replayed from outside."""
        filed = self.fx.file()
        approval_id = self.approval_id(filed["code"])
        for op, args in (
            ("send.describe", {"code": filed["code"]}),
            ("send.pending", {}),
            ("health", {}),
        ):
            with self.subTest(op=op):
                self.assertNotIn(approval_id, json.dumps(self.fx.call(op, args)))

    def test_a_valid_record_with_other_content_is_refused_and_spent(self) -> None:
        """T-SEC-02: an approval for one mail does not authorize a different mail."""
        variants: list[dict[str, Any]] = [
            {"body": MAIL["body"] + "!"},
            {"subject": "Lunch on Fridays"},
            {"to": [FRIEND, "second@example.com"]},
            {"to": ["second@example.com"]},
            {"to": [OUTSIDER]},
            {"to": FRIEND},
            {"body": 5},
        ]
        for overrides in variants:
            with self.subTest(overrides=sorted(overrides)):
                fx = self.fx = Fixture()
                filed = fx.file()
                approval_id = self.approval_id(filed["code"])
                ids = {"request_id": filed["request_id"], "approval_id": approval_id}
                result = fx.call("send.execute", {**MAIL, **ids, **overrides})
                self.assertFalse(result["ok"])
                self.assertIn(result["error"]["code"], ("content_mismatch", "bad_argument"))
                self.assertEqual(fx.transport.sends(), [])
                if result["error"]["code"] == "content_mismatch":
                    # One approval is one attempt: the right content no longer works.
                    retry = fx.call("send.execute", {**MAIL, **ids})
                    self.assertEqual(retry["error"]["code"], "no_approval")
                    self.assertEqual(fx.transport.sends(), [])

    def test_a_valid_record_with_the_same_content_sends_once(self) -> None:
        filed = self.fx.file()
        ids = {"request_id": filed["request_id"], "approval_id": self.approval_id(filed["code"])}
        # Order, case and spacing of the recipients do not change the approved content.
        given = {**MAIL, "to": [" FRIEND@example.ORG"]}
        result = self.fx.call("send.execute", {**given, **ids})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["to"], [FRIEND])
        (request,) = self.fx.transport.sends()
        # The stored, canonical address is what goes out, not the caller's spelling.
        self.assertEqual(sent_mail(request)["To"], FRIEND)
        replay = self.fx.call("send.execute", {**given, **ids})
        self.assert_refused(replay, "no_approval")
        self.assertEqual(len(self.fx.transport.sends()), 1)

    def test_a_record_for_another_request_is_refused(self) -> None:
        first = self.fx.file()
        second = self.fx.file()
        approval_id = self.approval_id(first["code"])
        result = self.fx.call(
            "send.execute", {**MAIL, "request_id": second["request_id"], "approval_id": approval_id}
        )
        self.assert_refused(result, "approval_mismatch")
        self.assertEqual(self.fx.transport.sends(), [])

    def test_an_expired_record_is_refused(self) -> None:
        filed = self.fx.file()
        ids = {"request_id": filed["request_id"], "approval_id": self.approval_id(filed["code"])}
        self.fx.clock.advance(120)
        self.assert_refused(self.fx.call("send.execute", {**MAIL, **ids}), "approval_expired")
        self.assertEqual(self.fx.transport.sends(), [])


class SendMessageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.transport = FakeTransport()
        google_routes(self.transport)
        self.client = GoogleClient(transport=self.transport, token_provider=lambda: ACCESS_TOKEN)

    def test_request_shape(self) -> None:
        result = send_message(self.client, (FRIEND, "second@example.com"), "Subject", "Body text")
        self.assertEqual(result["id"], "sent-1")
        (request,) = self.transport.requests
        self.assertEqual(request.url, "https://gmail.googleapis.com" + SEND_PATH)
        self.assertEqual(request.url, broker_google.SEND_URL)
        mail = sent_mail(request)
        self.assertEqual(mail["To"], f"{FRIEND}, second@example.com")
        self.assertEqual(mail.get_content().strip(), "Body text")

    def test_non_ascii_and_long_lines_survive(self) -> None:
        body = "Caf" + chr(0xE9) + " at noon. " + "x" * 2000
        subject = "Gr" + chr(0xFC) + chr(0xDF) + "e"
        send_message(self.client, [FRIEND], subject, body)
        mail = sent_mail(self.transport.requests[0])
        self.assertEqual(mail["Subject"], subject)
        self.assertEqual(mail.get_content().strip(), body)

    def test_values_that_would_add_a_header_are_refused_before_any_request(self) -> None:
        for to, subject in (
            ([f"{FRIEND}\r\nBcc: {OUTSIDER}"], "Hi"),
            ([FRIEND], f"Hi\r\nBcc: {OUTSIDER}"),
            ([], "Hi"),
        ):
            with self.subTest(to=to, subject=subject):
                with self.assertRaises(UpstreamError) as caught:
                    send_message(self.client, to, subject, "Body")
                self.assertEqual(caught.exception.code, "bad_argument")
        self.assertEqual(self.transport.requests, [])

    def test_missing_token_and_odd_answers(self) -> None:
        empty = GoogleClient(transport=self.transport, token_provider=lambda: " ")
        with self.assertRaises(UpstreamError) as caught:
            send_message(empty, [FRIEND], "Hi", "Body")
        self.assertEqual(caught.exception.code, "no_token")
        self.assertEqual(self.transport.requests, [])
        self.transport.add("POST", SEND_PATH, ["not", "an", "object"])
        with self.assertRaises(UpstreamError) as caught:
            send_message(self.client, [FRIEND], "Hi", "Body")
        self.assertEqual(caught.exception.code, "bad_response")


class SendErrorPhaseTests(unittest.TestCase):
    """``send_message`` says whether the send request was handed to the transport."""

    def setUp(self) -> None:
        self.transport = FakeTransport()
        google_routes(self.transport)

    def failure(self, client: GoogleClient, to: list[str] | None = None) -> SendError:
        with self.assertRaises(SendError) as caught:
            send_message(client, [FRIEND] if to is None else to, "s", "b")
        return caught.exception

    def test_before_the_request(self) -> None:
        def no_token() -> str:
            raise UpstreamError("no_token", "No token.")

        static = GoogleClient(transport=self.transport, token_provider=lambda: ACCESS_TOKEN)
        cases: tuple[tuple[GoogleClient, list[str] | None, str], ...] = (
            (GoogleClient(transport=self.transport, token_provider=no_token), None, "no_token"),
            (GoogleClient(transport=self.transport, token_provider=lambda: " "), None, "no_token"),
            (static, [], "bad_argument"),
        )
        for client, to, code in cases:
            with self.subTest(code=code):
                error = self.failure(client, to)
                self.assertEqual(error.code, code)
                self.assertIs(error.request_made, False)
        self.assertEqual(self.transport.requests, [])

    def test_no_time_left_means_the_request_is_not_made(self) -> None:
        timer = FakeClock(100.0)
        deadline = OperationDeadline(timer)
        client = GoogleClient(
            transport=deadline_transport(self.transport, deadline),
            token_provider=lambda: ACCESS_TOKEN,
        )
        with deadline.running(1.0):
            timer.advance(0.99)
            error = self.failure(client)
        self.assertEqual(error.code, "timeout")
        self.assertIs(error.request_made, False)
        self.assertEqual(self.transport.requests, [])

    def test_after_the_request(self) -> None:
        client = GoogleClient(transport=self.transport, token_provider=lambda: ACCESS_TOKEN)
        for failure, status, code in (
            (UpstreamError("timeout", "late"), 200, "timeout"),
            (HttpResponse(200, b"[1]"), 200, "bad_response"),
            ({"error": "x"}, 500, "http_error"),
        ):
            with self.subTest(code=code):
                self.transport.add("POST", SEND_PATH, failure, status)
                error = self.failure(client)
                self.assertEqual(error.code, code)
                self.assertIs(error.request_made, True)


class SlowGoogle:
    """Test double: a Google that takes fake time. Each request moves the fake timer."""

    def __init__(self, inner: FakeTransport, timer: FakeClock) -> None:
        self.inner = inner
        self.timer = timer
        self.token_seconds = 0.0
        self.api_seconds = 0.0
        self.timeouts: list[tuple[str, float]] = []

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
    ) -> HttpResponse:
        is_token = TOKEN_HOST in url
        needed = self.token_seconds if is_token else self.api_seconds
        self.timeouts.append(("token" if is_token else urllib.parse.urlsplit(url).path, timeout))
        if needed > timeout:
            # Like a socket timeout: the request went out, the answer was late.
            self.inner.requests.append(Recorded(method, url, headers, body))
            self.timer.advance(timeout)
            raise UpstreamError("timeout", "The service did not answer in time.")
        self.timer.advance(needed)
        return self.inner(method, url, headers, body, timeout)


class TokenFilesTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.client_path = self.directory / "client.json"
        self.token_path = self.directory / "token.json"
        self.transport = FakeTransport()
        google_routes(self.transport)
        self.clock = FakeClock()

    def write_client(self, shape: str = "installed", secret: str = CLIENT_SECRET) -> None:
        fields = {"client_id": CLIENT_ID, "client_secret": secret, "token_uri": "ignored"}
        data: dict[str, Any] = fields if shape == "flat" else {shape: fields}
        self.client_path.write_text(json.dumps(data), encoding="utf-8")

    def write_token(self, refresh: str = REFRESH_TOKEN) -> None:
        self.token_path.write_text(json.dumps({"refresh_token": refresh}), encoding="utf-8")

    def replace_token(self, refresh: str) -> None:
        """Atomic replace, as a re-authorization tool would do it."""
        temporary = self.directory / "token.json.new"
        temporary.write_text(json.dumps({"refresh_token": refresh}), encoding="utf-8")
        os.replace(temporary, self.token_path)

    def source(self) -> TokenSource:
        return TokenSource(
            client_path=self.client_path,
            token_path=self.token_path,
            transport=self.transport,
            clock=self.clock,
        )

    def broker(self) -> Broker:
        env = {
            "A3_BROKER_KEY": BROKER_KEY,
            "A3_OWNER_TELEGRAM_USER_ID": OWNER_ID,
            "A3_SEND_ALLOWLIST": ALLOWLIST_TEXT,
            "A3_GOOGLE_CLIENT_FILE": str(self.client_path),
            "A3_GOOGLE_TOKEN_FILE": str(self.token_path),
        }
        return build_broker(env, transport=self.transport, clock=self.clock)


class TokenSourceTests(TokenFilesTestCase):
    def test_refresh_request_shape(self) -> None:
        self.write_client()
        self.write_token()
        self.assertEqual(self.source().access_token(), ACCESS_TOKEN)
        (request,) = self.transport.requests
        self.assertEqual(
            (request.method, request.url), ("POST", "https://oauth2.googleapis.com/token")
        )
        self.assertEqual(request.headers["Content-Type"], "application/x-www-form-urlencoded")
        self.assertEqual(
            request.form(),
            {
                "client_id": [CLIENT_ID],
                "client_secret": [CLIENT_SECRET],
                "refresh_token": [REFRESH_TOKEN],
                "grant_type": ["refresh_token"],
            },
        )
        # Credentials travel in the body, never in the URL.
        self.assertEqual(request.query, {})

    def test_client_file_shapes(self) -> None:
        self.write_token()
        for shape in ("installed", "web", "flat"):
            with self.subTest(shape=shape):
                self.write_client(shape)
                self.assertEqual(self.source().access_token(), ACCESS_TOKEN)

    def test_token_is_cached_until_sixty_seconds_before_expiry(self) -> None:
        self.write_client()
        self.write_token()
        source = self.source()
        source.access_token()
        self.clock.advance(3600 - 61)
        source.access_token()
        self.assertEqual(len(self.transport.token_requests()), 1)
        self.clock.advance(1)
        source.access_token()
        self.assertEqual(len(self.transport.token_requests()), 2)

    def test_missing_or_odd_lifetime_means_no_caching(self) -> None:
        self.write_client()
        self.write_token()
        for lifetime in (None, "3600", True, -5, 30):
            with self.subTest(lifetime=lifetime):
                self.transport.requests.clear()
                self.transport.add(
                    "POST", TOKEN_HOST, {"access_token": ACCESS_TOKEN, "expires_in": lifetime}
                )
                source = self.source()
                source.access_token()
                source.access_token()
                self.assertEqual(len(self.transport.token_requests()), 2)

    def test_missing_and_unusable_files_give_no_token_without_any_request(self) -> None:
        cases: list[tuple[str, str | None, str | None]] = [
            ("no files", None, None),
            (
                "no token file",
                json.dumps({"installed": {"client_id": "a", "client_secret": "b"}}),
                None,
            ),
            ("no client file", None, json.dumps({"refresh_token": REFRESH_TOKEN})),
            ("client not json", "{not json", json.dumps({"refresh_token": REFRESH_TOKEN})),
            ("client is a list", "[1]", json.dumps({"refresh_token": REFRESH_TOKEN})),
            (
                "client lacks secret",
                json.dumps({"web": {"client_id": "a"}}),
                json.dumps({"refresh_token": REFRESH_TOKEN}),
            ),
            (
                "client secret not text",
                json.dumps({"client_id": "a", "client_secret": 5}),
                json.dumps({"refresh_token": REFRESH_TOKEN}),
            ),
            ("token not json", json.dumps({"client_id": "a", "client_secret": "b"}), "refresh"),
            (
                "token lacks field",
                json.dumps({"client_id": "a", "client_secret": "b"}),
                json.dumps({"token": "x"}),
            ),
            (
                "token empty",
                json.dumps({"client_id": "a", "client_secret": "b"}),
                json.dumps({"refresh_token": " "}),
            ),
            (
                "client too large",
                json.dumps({"client_id": "a", "client_secret": "b", "pad": "p" * 70_000}),
                json.dumps({"refresh_token": REFRESH_TOKEN}),
            ),
        ]
        for name, client_text, token_text in cases:
            with self.subTest(case=name):
                for path, text in ((self.client_path, client_text), (self.token_path, token_text)):
                    path.unlink(missing_ok=True)
                    if text is not None:
                        path.write_text(text, encoding="utf-8")
                with self.assertRaises(UpstreamError) as caught:
                    self.source().access_token()
                self.assertEqual(caught.exception.code, "no_token")
                self.assertNotIn(REFRESH_TOKEN, caught.exception.message)
                self.assertNotIn(str(self.directory), caught.exception.message)
        self.assertEqual(self.transport.requests, [])

    def test_files_that_appear_later_are_used_without_a_new_object(self) -> None:
        source = self.source()
        self.assertFalse(source.files_present())
        with self.assertRaises(UpstreamError):
            source.access_token()
        self.write_client()
        self.write_token()
        self.assertTrue(source.files_present())
        self.assertEqual(source.access_token(), ACCESS_TOKEN)

    def test_token_endpoint_failures_are_readable_and_hold_no_secret(self) -> None:
        self.write_client()
        self.write_token()
        echo = f"bad {REFRESH_TOKEN} {CLIENT_SECRET}"
        cases: list[tuple[Any, int, str]] = [
            ({"error": "invalid_grant", "error_description": echo}, 400, "unauthorized"),
            ({"error": "invalid_client", "error_description": echo}, 401, "unauthorized"),
            ({"error": echo}, 403, "unauthorized"),
            ({"error": echo}, 429, "rate_limited"),
            ({"error": echo}, 503, "http_error"),
            (HttpResponse(200, echo.encode("ascii")), 200, "bad_response"),
            ({"token_type": "Bearer", "note": echo}, 200, "bad_response"),
            ({"access_token": 5}, 200, "bad_response"),
            (["access_token", echo], 200, "bad_response"),
            (UpstreamError("timeout", "The service did not answer in time."), 200, "timeout"),
            (RuntimeError(f"connect failed for {echo}"), 200, "unreachable"),
        ]
        for result, status, code in cases:
            with self.subTest(code=code, status=status):
                self.transport.add("POST", TOKEN_HOST, result, status)
                with self.assertRaises(UpstreamError) as caught:
                    self.source().access_token()
                error = caught.exception
                self.assertEqual(error.code, code)
                for secret in (REFRESH_TOKEN, CLIENT_SECRET):
                    self.assertNotIn(secret, error.message)
                    self.assertNotIn(secret, str(error))
                # Nothing chained either: a traceback must not show the request.
                self.assertIsNone(error.__cause__)
                self.assertTrue(error.__suppress_context__ or error.__context__ is None)

    def test_invalidate_forces_a_new_token(self) -> None:
        self.write_client()
        self.write_token()
        source = self.source()
        source.access_token()
        source.invalidate()
        source.access_token()
        self.assertEqual(len(self.transport.token_requests()), 2)

    def test_secrets_for_redaction_covers_current_and_replaced_values(self) -> None:
        self.write_client()
        self.write_token()
        source = self.source()
        self.assertEqual(source.secrets_for_redaction(), ())
        source.access_token()
        self.assertEqual(
            set(source.secrets_for_redaction()), {CLIENT_SECRET, REFRESH_TOKEN, ACCESS_TOKEN}
        )
        newer = "newer-" + "refresh-" + "n4" * 10
        self.replace_token(newer)
        source.access_token()
        self.assertEqual(
            set(source.secrets_for_redaction()),
            {CLIENT_SECRET, REFRESH_TOKEN, ACCESS_TOKEN, newer, "access-for-" + newer},
        )
        self.assertNotIn(REFRESH_TOKEN, repr(source))
        self.assertNotIn(str(self.directory), repr(source))

    def test_file_secrets_stay_in_the_redaction_list_after_many_refreshes(self) -> None:
        """The history is bounded; the values in use must never fall out of the list."""
        self.write_client()
        self.write_token()
        counter = [0]

        def token(request: Recorded) -> HttpResponse:
            counter[0] += 1
            return reply({"access_token": f"access-number-{counter[0]:04d}", "expires_in": 3600})

        self.transport.add("POST", TOKEN_HOST, token)
        source = self.source()
        for round_number in range(1, 61):
            current = source.access_token()
            self.assertEqual(current, f"access-number-{round_number:04d}")
            listed = source.secrets_for_redaction()
            with self.subTest(refresh=round_number):
                self.assertIn(CLIENT_SECRET, listed)
                self.assertIn(REFRESH_TOKEN, listed)
                self.assertIn(current, listed)
                self.assertEqual(len(listed), len(set(listed)))
            self.clock.advance(3600)
        self.assertEqual(len(self.transport.token_requests()), 60)
        # The history itself stays bounded: old access tokens do drop out.
        self.assertLess(len(source.secrets_for_redaction()), 40)
        self.assertNotIn("access-number-0001", source.secrets_for_redaction())

    def test_redaction_list_and_invalidate_do_not_wait_for_a_refresh_in_flight(self) -> None:
        self.write_client()
        self.write_token()
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def slow_token(request: Recorded) -> HttpResponse:
            entered.set()
            release.wait(10)
            return reply({"access_token": ACCESS_TOKEN, "expires_in": 3600})

        self.transport.add("POST", TOKEN_HOST, slow_token)
        source = self.source()
        refreshing = threading.Thread(target=source.access_token)
        refreshing.start()
        self.addCleanup(refreshing.join, 10)
        self.assertTrue(entered.wait(10))
        listed: list[tuple[str, ...]] = []

        def probe() -> None:
            listed.append(source.secrets_for_redaction())
            source.invalidate()
            listed.append(source.secrets_for_redaction())

        probing = threading.Thread(target=probe)
        probing.start()
        probing.join(2.0)
        finished_while_refreshing = not probing.is_alive() and refreshing.is_alive()
        release.set()
        probing.join(10)
        refreshing.join(10)
        self.assertTrue(finished_while_refreshing)
        self.assertEqual(set(listed[0]), {CLIENT_SECRET, REFRESH_TOKEN})
        # The flag set during the refresh makes the next call fetch a new token.
        source.access_token()
        self.assertEqual(len(self.transport.token_requests()), 2)

    def test_waiting_for_another_refresh_is_bounded_by_the_operation_deadline(self) -> None:
        self.write_client()
        self.write_token()
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def slow_token(request: Recorded) -> HttpResponse:
            entered.set()
            release.wait(10)
            return reply({"access_token": ACCESS_TOKEN, "expires_in": 3600})

        self.transport.add("POST", TOKEN_HOST, slow_token)
        deadline = OperationDeadline()
        source = TokenSource(
            client_path=self.client_path,
            token_path=self.token_path,
            transport=self.transport,
            clock=self.clock,
            deadline=deadline,
        )
        refreshing = threading.Thread(target=source.access_token)
        refreshing.start()
        self.addCleanup(refreshing.join, 10)
        self.assertTrue(entered.wait(10))
        outcome: list[object] = []

        def waiter() -> None:
            try:
                with deadline.running(0.2):
                    outcome.append(source.access_token())
            except UpstreamError as exc:
                outcome.append(exc)

        waiting = threading.Thread(target=waiter)
        waiting.start()
        waiting.join(5.0)
        gave_up_in_time = not waiting.is_alive()
        release.set()
        waiting.join(10)
        self.assertTrue(gave_up_in_time)
        self.assertIsInstance(outcome[0], DeadlineExceeded)
        self.assertEqual(len(self.transport.token_requests()), 1)

    def test_concurrent_callers_share_one_refresh(self) -> None:
        self.write_client()
        self.write_token()
        source = self.source()
        tokens: list[str] = []
        threads = [
            threading.Thread(target=lambda: tokens.append(source.access_token())) for _ in range(20)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(tokens, [ACCESS_TOKEN] * 20)
        self.assertEqual(len(self.transport.token_requests()), 1)


class TokenReplacementTests(TokenFilesTestCase):
    """T-SEC-08 (2): a replaced token file is used by the same broker object, 0 restarts."""

    def setUp(self) -> None:
        super().setUp()
        self.write_client()
        self.write_token()
        self.transport.add("GET", MESSAGES_PATH, {"messages": [{"id": "m1"}]})

    def api_tokens(self) -> list[str]:
        return [
            request.headers["Authorization"]
            for request in self.transport.requests
            if request.path == MESSAGES_PATH
        ]

    def test_replaced_token_file_is_used_on_the_next_call(self) -> None:
        broker = self.broker()
        self.assertTrue(call(broker, "gmail.list_message_ids")["ok"])
        self.assertTrue(call(broker, "gmail.list_message_ids")["ok"])
        self.assertEqual(len(self.transport.token_requests()), 1)

        # Same length as the first value: only the file identity tells them apart.
        newer = REFRESH_TOKEN[::-1]
        self.assertEqual(len(newer), len(REFRESH_TOKEN))
        self.replace_token(newer)
        self.assertTrue(call(broker, "gmail.list_message_ids")["ok"])

        first, second = self.transport.token_requests()
        self.assertEqual(first.form()["refresh_token"], [REFRESH_TOKEN])
        self.assertEqual(second.form()["refresh_token"], [newer])
        self.assertEqual(
            self.api_tokens(),
            [f"Bearer {ACCESS_TOKEN}", f"Bearer {ACCESS_TOKEN}", f"Bearer access-for-{newer}"],
        )

    def test_token_file_rewritten_in_place_is_used_on_the_next_call(self) -> None:
        broker = self.broker()
        call(broker, "gmail.list_message_ids")
        newer = "rewritten-in-place-" + "w5" * 12
        self.write_token(newer)
        call(broker, "gmail.list_message_ids")
        self.assertEqual(self.transport.token_requests()[-1].form()["refresh_token"], [newer])

    def test_replaced_client_file_is_used_on_the_next_call(self) -> None:
        broker = self.broker()
        call(broker, "gmail.list_message_ids")
        newer = "newer-client-secret-" + "s6" * 8
        self.write_client("web", newer)
        call(broker, "gmail.list_message_ids")
        self.assertEqual(self.transport.token_requests()[-1].form()["client_secret"], [newer])

    def test_removed_and_restored_files_degrade_and_recover(self) -> None:
        broker = self.broker()
        self.assertTrue(call(broker, "health")["google_configured"])
        self.token_path.unlink()
        self.assertFalse(call(broker, "health")["google_configured"])
        missing = call(broker, "gmail.list_message_ids")
        self.assertEqual(missing["error"]["code"], "no_token")
        self.write_token()
        self.assertTrue(call(broker, "health")["google_configured"])
        self.assertTrue(call(broker, "gmail.list_message_ids")["ok"])

    def test_a_rejected_access_token_is_refreshed_on_the_next_call(self) -> None:
        broker = self.broker()
        self.transport.add("GET", MESSAGES_PATH, {"error": "expired"}, 401)
        self.assertEqual(call(broker, "gmail.list_message_ids")["error"]["code"], "unauthorized")
        self.transport.add("GET", MESSAGES_PATH, {"messages": []})
        self.assertTrue(call(broker, "gmail.list_message_ids")["ok"])
        self.assertEqual(len(self.transport.token_requests()), 2)

    def test_a_full_send_through_file_credentials(self) -> None:
        broker = self.broker()
        filed = call(broker, "send.request", {**MAIL, "origin_platform": "telegram"})
        sent = call(broker, "send.approve_and_send", {"code": filed["code"], "approver": owner()})
        self.assertTrue(sent["ok"], sent)
        (request,) = self.transport.sends()
        self.assertEqual(request.headers["Authorization"], f"Bearer {ACCESS_TOKEN}")


class TokenFingerprintTests(TokenFilesTestCase):
    """The health field that says which refresh token the broker has loaded.

    ``token_source.refresh_token_fingerprint`` is the first 12 hex characters of the
    SHA-256 of the refresh token held in memory, or "" when none is loaded. It lets
    the holder of a new token file see that the running broker picked it up (row 70
    of the live Google sheet) without the broker giving out anything usable.
    """

    def setUp(self) -> None:
        super().setUp()
        self.write_client()
        self.write_token()
        self.transport.add("GET", MESSAGES_PATH, {"messages": [{"id": "m1"}]})

    def reported(self, broker: Broker) -> Any:
        health = call(broker, "health")
        self.assertTrue(health["ok"])
        self.assertEqual(set(health["token_source"]), {"refresh_token_fingerprint"})
        return health["token_source"]["refresh_token_fingerprint"]

    def test_empty_before_a_load_and_set_after_it(self) -> None:
        self.assertEqual(FINGERPRINT_CHARS, 12)
        source = self.source()
        self.assertEqual(source.fingerprint(), "")
        self.assertEqual(source.access_token(), ACCESS_TOKEN)
        value = source.fingerprint()
        self.assertEqual(value, fingerprint_of(REFRESH_TOKEN))
        self.assertRegex(value, r"\A[0-9a-f]{12}\Z")

    def test_health_reports_it_through_build_broker(self) -> None:
        broker = self.broker()
        # The files are there, but nothing has been loaded yet: the field says so.
        self.assertTrue(call(broker, "health")["google_configured"])
        self.assertEqual(self.reported(broker), "")
        self.assertEqual(self.transport.requests, [])
        self.assertTrue(call(broker, "gmail.list_message_ids")["ok"])
        self.assertEqual(self.reported(broker), fingerprint_of(REFRESH_TOKEN))

    def test_it_changes_when_a_replaced_token_file_is_loaded_and_not_before(self) -> None:
        broker = self.broker()
        self.assertTrue(call(broker, "gmail.list_message_ids")["ok"])
        old = self.reported(broker)
        newer = REFRESH_TOKEN[::-1]
        self.replace_token(newer)
        # What was loaded, not what the file says now: health does not read the file.
        self.assertEqual(self.reported(broker), old)
        self.assertTrue(call(broker, "gmail.list_message_ids")["ok"])
        self.assertEqual(self.reported(broker), fingerprint_of(newer))
        self.assertNotEqual(fingerprint_of(newer), old)
        self.assertEqual(self.transport.token_requests()[-1].form()["refresh_token"], [newer])

    def test_reading_it_opens_no_file_and_makes_no_request(self) -> None:
        source = self.source()
        broker = self.broker()
        source.access_token()
        self.assertTrue(call(broker, "gmail.list_message_ids")["ok"])
        requests_before = len(self.transport.requests)
        self.replace_token(REFRESH_TOKEN[::-1])
        with mock.patch("builtins.open", side_effect=AssertionError("a file was opened")):
            self.assertEqual(source.fingerprint(), fingerprint_of(REFRESH_TOKEN))
            self.assertEqual(self.reported(broker), fingerprint_of(REFRESH_TOKEN))
        self.assertEqual(len(self.transport.requests), requests_before)

    def test_a_reload_that_finds_no_usable_token_empties_it(self) -> None:
        broker = self.broker()
        self.assertTrue(call(broker, "gmail.list_message_ids")["ok"])
        self.assertNotEqual(self.reported(broker), "")
        temporary = self.directory / "token.json.new"
        temporary.write_text(json.dumps({"refresh_token": ""}), encoding="utf-8")
        os.replace(temporary, self.token_path)
        self.assertEqual(call(broker, "gmail.list_message_ids")["error"]["code"], "no_token")
        self.assertEqual(self.reported(broker), "")
        # The broker recovers with the next good file and says which one it holds.
        newer = "restored-" + "t7" * 12
        self.replace_token(newer)
        self.assertTrue(call(broker, "gmail.list_message_ids")["ok"])
        self.assertEqual(self.reported(broker), fingerprint_of(newer))

    def test_a_removed_token_file_keeps_the_fingerprint_of_what_is_still_held(self) -> None:
        """Nothing was loaded in its place, so the answer still names the held token."""
        broker = self.broker()
        self.assertTrue(call(broker, "gmail.list_message_ids")["ok"])
        self.token_path.unlink()
        self.assertEqual(call(broker, "gmail.list_message_ids")["error"]["code"], "no_token")
        health = call(broker, "health")
        self.assertFalse(health["google_configured"])
        self.assertEqual(
            health["token_source"]["refresh_token_fingerprint"], fingerprint_of(REFRESH_TOKEN)
        )

    def test_it_never_contains_the_token_and_the_answer_holds_no_secret(self) -> None:
        tokens = [REFRESH_TOKEN, REFRESH_TOKEN[::-1], "0123456789abcdef" * 4, "f" * 12 + "-tail"]
        seen: set[str] = set()
        for token in tokens:
            with self.subTest(length=len(token)):
                self.write_token(token)
                broker = self.broker()
                self.assertTrue(call(broker, "gmail.list_message_ids")["ok"])
                health = call(broker, "health")
                value = health["token_source"]["refresh_token_fingerprint"]
                self.assertRegex(value, r"\A[0-9a-f]{12}\Z")
                self.assertEqual(value, fingerprint_of(token))
                # A digest, not a piece of the value: no part of the token is repeated.
                self.assertNotIn(value, token)
                self.assertNotEqual(value, token[:12])
                self.assertNotEqual(value, token[-12:])
                text = json.dumps(health)
                for secret in (token, CLIENT_SECRET, BROKER_KEY, ACCESS_TOKEN):
                    self.assertNotIn(secret, text)
                self.assertNotIn(REDACTED, text)
                seen.add(value)
        self.assertEqual(len(seen), len(tokens))

    def test_it_is_written_to_no_log_and_no_stream(self) -> None:
        out, err = io.StringIO(), io.StringIO()
        with (
            self.assertNoLogs(level="DEBUG"),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            source = self.source()
            source.access_token()
            source.fingerprint()
            shown = repr(source) + str(source) + repr(vars(source).keys())
            broker = self.broker()
            call(broker, "gmail.list_message_ids")
            self.replace_token(REFRESH_TOKEN[::-1])
            call(broker, "gmail.list_message_ids")
            call(broker, "health")
        self.assertEqual((out.getvalue(), err.getvalue()), ("", ""))
        for value in (fingerprint_of(REFRESH_TOKEN), fingerprint_of(REFRESH_TOKEN[::-1])):
            self.assertNotIn(value, shown)

    def test_it_answers_while_a_token_refresh_is_in_flight(self) -> None:
        """The state lock only: a slow Google never delays the status answer."""
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        source = self.source()
        source.access_token()
        self.replace_token(REFRESH_TOKEN[::-1])

        def slow_token(request: Recorded) -> HttpResponse:
            entered.set()
            release.wait(10)
            return reply({"access_token": ACCESS_TOKEN, "expires_in": 3600})

        self.transport.add("POST", TOKEN_HOST, slow_token)
        refreshing = threading.Thread(target=source.access_token)
        refreshing.start()
        self.addCleanup(refreshing.join, 10)
        self.assertTrue(entered.wait(10))
        answers: list[str] = []
        probing = threading.Thread(target=lambda: answers.append(source.fingerprint()))
        probing.start()
        probing.join(2.0)
        answered_while_refreshing = not probing.is_alive() and refreshing.is_alive()
        release.set()
        refreshing.join(10)
        self.assertTrue(answered_while_refreshing)
        # The new file was loaded before the token request went out.
        self.assertEqual(answers, [fingerprint_of(REFRESH_TOKEN[::-1])])

    def test_a_broken_or_misshapen_source_reports_empty_and_health_still_answers(self) -> None:
        def broken() -> str:
            raise RuntimeError("no fingerprint")

        good = "0123456789ab"
        self.assertEqual(
            Fixture(token_fingerprint=lambda: good).call("health")["token_source"],
            {"refresh_token_fingerprint": good},
        )
        for source in (
            broken,
            lambda: None,
            lambda: 12,
            lambda: b"0123456789ab",
            lambda: "0123456789AB",
            lambda: "0123456789a",
            lambda: "0123456789abc",
            lambda: "0123456789ag",
            lambda: REFRESH_TOKEN,
            lambda: REFRESH_TOKEN[:12],
        ):
            health = Fixture(token_fingerprint=source).call("health")
            self.assertTrue(health["ok"])
            self.assertEqual(health["token_source"], {"refresh_token_fingerprint": ""})

    def test_a_broker_without_a_usable_key_does_not_report_it(self) -> None:
        """The field is as reachable as the rest of health was, and no further."""
        env = {
            "A3_BROKER_KEY": "too-short",
            "A3_GOOGLE_CLIENT_FILE": str(self.client_path),
            "A3_GOOGLE_TOKEN_FILE": str(self.token_path),
        }
        broker = build_broker(env, transport=self.transport, clock=self.clock)
        answer = call(broker, "health")
        self.assertEqual(answer["error"]["code"], "not_configured")
        self.assertEqual(set(answer), {"ok", "error"})


class OperationDeadlineTests(TokenFilesTestCase):
    """One time limit per broker operation, below what the plugin waits (4 s; 10 s to send)."""

    def setUp(self) -> None:
        super().setUp()
        self.write_client()
        self.write_token()
        self.timer = FakeClock(50.0)
        self.slow = SlowGoogle(self.transport, self.timer)
        self.transport.add("GET", MESSAGES_PATH, {"messages": [{"id": "m1"}]})
        # A token that is usable for 5 s, so a test can make the next
        # operation refresh without letting a filed send request expire.
        self.transport.add("POST", TOKEN_HOST, {"access_token": ACCESS_TOKEN, "expires_in": 65})
        env = {
            "A3_BROKER_KEY": BROKER_KEY,
            "A3_OWNER_TELEGRAM_USER_ID": OWNER_ID,
            "A3_SEND_ALLOWLIST": ALLOWLIST_TEXT,
            "A3_GOOGLE_CLIENT_FILE": str(self.client_path),
            "A3_GOOGLE_TOKEN_FILE": str(self.token_path),
        }
        self.slow_broker = build_broker(
            env, transport=self.slow, clock=self.clock, timer=self.timer
        )

    def timed(self, op: str, args: Mapping[str, Any] | None = None) -> tuple[dict[str, Any], float]:
        started = self.timer.now
        result = call(self.slow_broker, op, args)
        return result, self.timer.now - started

    def expire_token(self) -> None:
        self.clock.advance(10)

    def test_limits_are_below_the_plugin_waits(self) -> None:
        self.assertEqual(OPERATION_SECONDS, 3.5)
        self.assertEqual(SEND_OPERATION_SECONDS, 8.0)
        self.assertEqual(DRAFT_MIN_SECONDS, 1.0)

    def test_send_request_with_a_slow_token_refresh_files_without_a_draft_in_time(self) -> None:
        """The reviewed case: 2.5 s per Google call used to take 5 s and outlive the plugin."""
        for token_seconds in (2.51, 2.8, 3.4):
            with self.subTest(token_seconds=token_seconds):
                self.expire_token()
                self.slow.token_seconds, self.slow.api_seconds = token_seconds, 2.5
                drafts_before = len(self.transport.drafts())
                result, elapsed = self.timed(
                    "send.request", {**MAIL, "origin_platform": "telegram"}
                )
                self.assertTrue(result["ok"], result)
                self.assertLessEqual(elapsed, OPERATION_SECONDS)
                self.assertEqual(result["draft_id"], "")
                self.assertIs(result["draft_saved"], False)
                self.assertIn("No draft was saved", result["draft_note"])
                self.assertIn("too little time", result["draft_note"])
                self.assertEqual(len(self.transport.drafts()), drafts_before)
                self.assertTrue(result["code"])
        self.assertEqual(call(self.slow_broker, "health")["pending"], 3)

    def test_send_request_draft_gets_only_the_time_that_is_left(self) -> None:
        self.slow.token_seconds, self.slow.api_seconds = 2.0, 5.0
        result, elapsed = self.timed("send.request", {**MAIL, "origin_platform": "telegram"})
        self.assertTrue(result["ok"], result)
        self.assertLessEqual(elapsed, OPERATION_SECONDS + 1e-6)
        self.assertEqual(result["draft_id"], "")
        self.assertIs(result["draft_saved"], False)
        self.assertEqual([name for name, _ in self.slow.timeouts], ["token", DRAFTS_PATH])
        self.assertAlmostEqual(self.slow.timeouts[1][1], 1.5)

    def test_send_request_with_a_fast_google_still_saves_the_draft(self) -> None:
        self.slow.token_seconds, self.slow.api_seconds = 1.0, 1.0
        result, elapsed = self.timed("send.request", {**MAIL, "origin_platform": "telegram"})
        self.assertEqual(result["draft_id"], "draft-1")
        self.assertIs(result["draft_saved"], True)
        self.assertLessEqual(elapsed, OPERATION_SECONDS)

    def test_a_read_passes_the_remaining_time_to_each_google_call(self) -> None:
        self.slow.token_seconds, self.slow.api_seconds = 2.0, 1.0
        result, elapsed = self.timed("gmail.list_message_ids")
        self.assertEqual(result, {"ok": True, "ids": ["m1"]})
        self.assertEqual(self.slow.timeouts[0], ("token", 3.5))
        self.assertAlmostEqual(self.slow.timeouts[1][1], 1.5)
        self.assertLessEqual(elapsed, OPERATION_SECONDS)

    def test_a_slow_read_ends_as_a_named_timeout_within_the_limit(self) -> None:
        self.slow.token_seconds, self.slow.api_seconds = 2.5, 2.5
        result, elapsed = self.timed("gmail.list_message_ids")
        self.assertEqual(result["error"]["code"], "timeout")
        self.assertLessEqual(elapsed, OPERATION_SECONDS + 1e-6)

    def test_with_no_time_left_the_google_call_is_not_made(self) -> None:
        self.slow.token_seconds = 3.48
        result, elapsed = self.timed("gmail.list_message_ids")
        self.assertEqual(result["error"]["code"], "timeout")
        self.assertEqual([name for name, _ in self.slow.timeouts], ["token"])
        self.assertLessEqual(elapsed, OPERATION_SECONDS)

    def test_a_token_refresh_slower_than_the_limit_is_a_timeout(self) -> None:
        self.slow.token_seconds = 9.0
        result, elapsed = self.timed("gmail.list_message_ids")
        self.assertEqual(result["error"]["code"], "timeout")
        self.assertLessEqual(elapsed, OPERATION_SECONDS + 1e-6)
        for value in SENTINELS:
            self.assertNotIn(value, json.dumps(result))

    def test_the_owner_send_gets_the_longer_limit(self) -> None:
        filed, _ = self.timed("send.request", {**MAIL, "origin_platform": "telegram"})
        self.expire_token()
        del self.slow.timeouts[:]
        self.slow.token_seconds, self.slow.api_seconds = 3.0, 3.0
        result, elapsed = self.timed(
            "send.approve_and_send", {"code": filed["code"], "approver": owner()}
        )
        self.assertIs(result.get("sent"), True, result)
        self.assertEqual(self.slow.timeouts, [("token", 3.5), (SEND_PATH, 3.5)])
        self.assertLessEqual(elapsed, SEND_OPERATION_SECONDS)
        self.assertGreater(elapsed, OPERATION_SECONDS)

    def test_a_send_that_times_out_stays_within_the_longer_limit(self) -> None:
        filed, _ = self.timed("send.request", {**MAIL, "origin_platform": "telegram"})
        self.expire_token()
        self.slow.token_seconds, self.slow.api_seconds = 3.4, 60.0
        result, elapsed = self.timed(
            "send.approve_and_send", {"code": filed["code"], "approver": owner()}
        )
        self.assertEqual(result["error"]["code"], "send_failed")
        self.assertEqual((result["upstream_code"], result["delivery"]), ("timeout", "unknown"))
        self.assertLessEqual(elapsed, SEND_OPERATION_SECONDS)

    def test_the_limit_is_per_operation_and_per_thread(self) -> None:
        deadline = OperationDeadline(self.timer)
        self.assertIsNone(deadline.remaining())
        with deadline.running(2.0):
            self.timer.advance(0.5)
            self.assertAlmostEqual(deadline.remaining() or 0.0, 1.5)
            seen: list[float | None] = []
            other = threading.Thread(target=lambda: seen.append(deadline.remaining()))
            other.start()
            other.join()
            self.assertEqual(seen, [None])
        self.assertIsNone(deadline.remaining())

    def test_health_and_pending_answer_while_a_token_refresh_is_in_flight(self) -> None:
        """Answers that need no Google must not queue behind a slow token endpoint."""
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def slow_token(request: Recorded) -> HttpResponse:
            entered.set()
            release.wait(10)
            return reply({"access_token": ACCESS_TOKEN, "expires_in": 3600})

        self.transport.add("POST", TOKEN_HOST, slow_token)
        broker = self.broker()
        reading = threading.Thread(target=lambda: call(broker, "gmail.list_message_ids"))
        reading.start()
        self.addCleanup(reading.join, 10)
        self.assertTrue(entered.wait(10))
        answers: list[dict[str, Any]] = []

        def others() -> None:
            answers.append(call(broker, "health"))
            answers.append(call(broker, "send.pending"))
            answers.append(call(broker, "send.cancel", {"code": "ABCDEFGH"}))
            answers.append(call(broker, "send.request", {**MAIL, "origin_platform": "api_server"}))

        probing = threading.Thread(target=others)
        probing.start()
        probing.join(2.0)
        finished_while_refreshing = not probing.is_alive() and reading.is_alive()
        release.set()
        probing.join(10)
        reading.join(10)
        self.assertTrue(finished_while_refreshing)
        self.assertEqual(len(answers), 4)
        self.assertTrue(answers[0]["ok"])
        self.assertTrue(answers[1]["ok"])


class RedactionTests(TokenFilesTestCase):
    """T-SEC-08 (3): no token or secret value in any operation result, error paths included."""

    def setUp(self) -> None:
        super().setUp()
        self.write_client()
        self.write_token()
        self.echo = " | ".join(SENTINELS)

    def echoing_google(self) -> None:
        """A fake upstream that repeats every credential it can in every answer."""
        echo = self.echo
        self.transport.add("GET", MESSAGES_PATH, {"messages": [{"id": "m1"}], "note": echo})
        self.transport.add(
            "GET",
            f"{MESSAGES_PATH}/m1",
            {
                "id": "m1",
                "snippet": echo,
                echo: "key position",
                "payload": {"headers": [{"value": echo}]},
            },
        )
        self.transport.add(
            "GET", EVENTS_PATH, {"items": [{"id": "e1", "summary": echo, "x": [echo]}]}
        )
        self.transport.add("POST", EVENTS_PATH, {"id": "e2", "description": echo})
        self.transport.add("POST", DRAFTS_PATH, {"id": f"draft-{ACCESS_TOKEN}", "note": echo})
        self.transport.add("POST", SEND_PATH, {"id": f"sent-{ACCESS_TOKEN}", "note": echo})

    def all_calls(self, broker: Broker) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []

        def run(op: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
            result = call(broker, op, args)
            results.append(result)
            return result

        run("health")
        run("calendar.list_events", {"calendar_id": "primary", "time_min": "a", "time_max": "b"})
        run("calendar.insert_event", {"calendar_id": "primary", "event": {"summary": "x"}})
        run("gmail.list_message_ids")
        run("gmail.get_message", {"message_id": "m1", "message_format": "full"})
        run("gmail.create_draft", MAIL)
        filed = run("send.request", {**MAIL, "origin_platform": "telegram"})
        run("send.pending")
        if filed["ok"]:
            run("send.describe", {"code": filed["code"]})
            run("send.execute", {**MAIL, "request_id": filed["request_id"], "approval_id": "x"})
            run("send.approve_and_send", {"code": filed["code"], "approver": owner(user_id="1")})
            run("send.approve_and_send", {"code": filed["code"], "approver": owner()})
            run("send.cancel", {"code": filed["code"]})
        # A caller that passes the secrets in gets them back redacted as well.
        run("send.request", {**MAIL, "subject": self.echo, "origin_platform": "telegram"})
        run("send.pending")
        run(BROKER_KEY, {})
        return results

    def assert_clean(
        self, results: list[dict[str, Any]], sentinels: tuple[str, ...] = SENTINELS
    ) -> None:
        for result in results:
            text = json.dumps(result)
            for sentinel in sentinels:
                self.assertNotIn(sentinel, text)

    def test_echoing_upstream_never_gets_a_secret_into_a_result(self) -> None:
        self.echoing_google()
        results = self.all_calls(self.broker())
        self.assertEqual(len(results), 16)
        self.assert_clean(results)
        # The echoes were really there and really replaced, in values and in keys.
        message = results[4]["message"]
        self.assertEqual(message["snippet"], " | ".join([REDACTED] * 4))
        self.assertIn(" | ".join([REDACTED] * 4), message)
        self.assertEqual(results[5]["draft"]["id"], f"draft-{REDACTED}")
        sent = [r for r in results if r.get("sent") is True]
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["message_id"], f"sent-{REDACTED}")
        # Redaction works on the answer only: the mail itself went out unchanged.
        self.assertEqual(len(self.transport.sends()), 1)

    def test_echoes_stay_redacted_after_many_token_refreshes(self) -> None:
        """30 refreshes pass the 24-entry history; the file secrets must still be scrubbed."""
        self.echoing_google()
        counter = [0]

        def token(request: Recorded) -> HttpResponse:
            counter[0] += 1
            return reply({"access_token": f"access-number-{counter[0]:04d}", "expires_in": 3600})

        self.transport.add("POST", TOKEN_HOST, token)
        broker = self.broker()
        for round_number in range(30):
            with self.subTest(refresh=round_number):
                result = call(
                    broker, "gmail.get_message", {"message_id": "m1", "message_format": "full"}
                )
                self.assertTrue(result["ok"], result)
                text = json.dumps(result)
                for sentinel in (BROKER_KEY, REFRESH_TOKEN, CLIENT_SECRET):
                    self.assertNotIn(sentinel, text)
            self.clock.advance(3600)
        self.assertEqual(len(self.transport.token_requests()), 30)

    def test_error_paths_with_echoes_are_clean(self) -> None:
        failures: list[tuple[Any, int]] = [
            ({"error": {"message": self.echo}}, 400),
            ({"error": {"message": self.echo}}, 401),
            ({"error": {"message": self.echo}}, 500),
            (HttpResponse(200, self.echo.encode("ascii")), 200),
            (UpstreamError("http_error", f"upstream said {self.echo}"), 200),
            (UpstreamError(ACCESS_TOKEN, self.echo), 200),
            (RuntimeError(self.echo), 200),
        ]
        for failure, status in failures:
            with self.subTest(failure=type(failure).__name__, status=status):
                self.transport.routes.clear()
                google_routes(self.transport)
                for method, fragment in (
                    ("GET", MESSAGES_PATH),
                    ("GET", EVENTS_PATH),
                    ("POST", EVENTS_PATH),
                    ("POST", DRAFTS_PATH),
                    ("POST", SEND_PATH),
                ):
                    self.transport.add(method, fragment, failure, status)
                results = self.all_calls(self.broker())
                self.assert_clean(results)
                self.assertTrue(any(not result["ok"] for result in results))

    def test_token_endpoint_errors_with_echoes_are_clean(self) -> None:
        for failure, status in (
            ({"error": "invalid_grant", "error_description": self.echo}, 400),
            (UpstreamError("unreachable", f"could not reach {self.echo}"), 200),
            (RuntimeError(self.echo), 200),
        ):
            with self.subTest(failure=type(failure).__name__):
                self.transport.add("POST", TOKEN_HOST, failure, status)
                results = self.all_calls(self.broker())
                # No access token was ever issued here, so that value is not one
                # the broker holds; the three it does hold must be gone.
                self.assert_clean(results, (BROKER_KEY, REFRESH_TOKEN, CLIENT_SECRET))

    def test_a_failing_secret_source_fails_closed(self) -> None:
        def broken() -> tuple[str, ...]:
            raise RuntimeError("no list")

        fx = Fixture(scrub=broken)
        result = fx.call("health")
        self.assertEqual(result["error"]["code"], "internal_error")

    def test_short_values_are_not_treated_as_secrets(self) -> None:
        """A one-letter 'secret' must not turn every answer into redaction marks."""
        fx = Fixture(scrub=lambda: ("", "a", "ok", "12345"))
        self.assertEqual(
            fx.call("send.cancel", {"code": "ABCDEFGH"}), {"ok": True, "cancelled": False}
        )

    def test_overlapping_secrets_are_replaced_whole(self) -> None:
        longer = ACCESS_TOKEN + "-tail-part"
        fx = Fixture(scrub=lambda: (ACCESS_TOKEN, longer))
        fx.transport.add("GET", f"{MESSAGES_PATH}/m1", {"id": "m1", "snippet": f"<{longer}>"})
        result = fx.call("gmail.get_message", {"message_id": "m1"})
        self.assertEqual(result["message"]["snippet"], f"<{REDACTED}>")


class StaticGuardTests(unittest.TestCase):
    """T-SEC-08 (5): one file in the repository can send mail, and it is in the broker."""

    @staticmethod
    def source_files() -> list[Path]:
        files: list[Path] = []
        for top in ("a3_assistant", "src"):
            for path in sorted((ASSIGNMENT_ROOT / top).rglob("*")):
                if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
                    files.append(path)
        return files

    def holders(self, needle: str) -> list[str]:
        return [
            path.relative_to(ASSIGNMENT_ROOT).as_posix()
            for path in self.source_files()
            if needle in path.read_text(encoding="utf-8", errors="replace")
        ]

    def test_the_send_path_is_in_exactly_one_source_file(self) -> None:
        self.assertGreater(len(self.source_files()), 10)
        self.assertEqual(self.holders(SEND_NEEDLE), ["src/a3_broker/google.py"])
        self.assertEqual(self.holders("drafts" + "/send"), [])

    def test_only_the_broker_google_module_knows_the_token_endpoint(self) -> None:
        self.assertEqual(self.holders(TOKEN_HOST), ["src/a3_broker/google.py"])
        self.assertEqual(self.holders("grant" + "_type"), ["src/a3_broker/google.py"])

    def test_send_message_is_called_from_one_place(self) -> None:
        callers = [
            name for name in self.holders("send_message(") if name != "src/a3_broker/google.py"
        ]
        self.assertEqual(callers, ["src/a3_broker/service.py"])
        service = (ASSIGNMENT_ROOT / "src/a3_broker/service.py").read_text(encoding="utf-8")
        self.assertEqual(service.count("send_message("), 1)

    def test_broker_modules_hold_no_way_to_hand_out_a_credential(self) -> None:
        """Only the redaction step of the service reads the secret values."""
        service = (ASSIGNMENT_ROOT / "src/a3_broker/service.py").read_text(encoding="utf-8")
        self.assertEqual(service.count("secrets_for_redaction"), 1)
        self.assertNotIn("access_token()", service)
        for name in ("server.py", "__main__.py"):
            source = (ASSIGNMENT_ROOT / "src/a3_broker" / name).read_text(encoding="utf-8")
            with self.subTest(file=name):
                self.assertNotIn("secrets_for_redaction", source)
                self.assertNotIn("access_token", source)
                self.assertNotIn("refresh_token", source)


if __name__ == "__main__":
    unittest.main()
