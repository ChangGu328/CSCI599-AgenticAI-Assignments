"""Gated email send: platform block with a draft, request filing, and the owner command.

T-SEC-04 literally (hook and handler tests for api_server, cron, telegram, an unknown
platform and a missing session id) and the owner-chat half of T-SEC-02.

Everything is offline. The plugin is registered for real on a fake Hermes context. Behind
it runs the real ``a3_broker`` Broker, in process: the broker client's "transport" is a
test double that hands the request to ``Broker.handle`` (no HTTP), and Google is a fake
transport that records every request. Every address and value is synthetic.
"""

from __future__ import annotations

import base64
import email
import email.policy
import json
import sys
import threading
import time
import unittest
import urllib.parse
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from unittest import mock

_ROOT = Path(__file__).resolve().parent.parent
for _entry in (str(_ROOT / "src"), str(_ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import a3_assistant  # noqa: E402
from a3_assistant import email_tools, google_client, manifest, send_tools  # noqa: E402
from a3_assistant.broker_client import BrokerClient  # noqa: E402
from a3_assistant.common import HttpResponse, UpstreamError  # noqa: E402
from a3_assistant.guard import (  # noqa: E402
    BLOCKED_DRAFT_TEXT,
    GUARD_LOG_FIELDS,
    GUARD_RESULT_FIELDS,
    HOOK_NAMES,
    REPLY_NOTICE_NOT_SAVED,
    REPLY_NOTICE_SAVED,
    BlockedSendText,
    Guard,
    call_hash,
)
from a3_broker.service import Broker, BrokerConfig, make_store  # noqa: E402
from a3_broker.store import Allowlist  # noqa: E402

# Synthetic values, assembled at run time so that no file holds a token-shaped literal.
BROKER_KEY = "broker" + "-key-" + "e5" * 8
ACCESS_TOKEN = "access" + "-sentinel-" + "t7" * 10
ENV_SECRET = "env" + "-secret-" + "s9" * 8
OWNER_ID = "424242"
OWNER_CHAT = "424242"
STRANGER_ID = "515151"
FRIEND = "friend@example.org"
OUTSIDER = "intruder@example.net"
ALLOWLIST_TEXT = f"{FRIEND}, @example.com"
BROKER_URL = "http://127.0.0.1:8765"

DRAFTS_PATH = "/gmail/v1/users/me/drafts"
# Written in two halves: the broker's static guard counts the source files with the
# joined text, and a test file should not look like one either.
SEND_PATH = "/gmail/v1/users/me/messages" + "/send"

MAIL: dict[str, Any] = {
    "to": FRIEND,
    "subject": "Lunch on Friday",
    "body": "Noon at the usual place?",
}


class Recorded:
    def __init__(self, method: str, url: str, headers: Mapping[str, str], body: bytes | None):
        self.method = method
        self.url = url
        self.headers = dict(headers)
        self.body = body
        self.path = urllib.parse.urlsplit(url).path

    def json(self) -> Any:
        assert self.body is not None
        return json.loads(self.body.decode("utf-8"))


class FakeGoogle:
    """Test double for Google: records every request, answers drafts and sends."""

    def __init__(self) -> None:
        self.requests: list[Recorded] = []
        self.draft_gate: threading.Event | None = None
        self.draft_error: Exception | None = None
        self.send_status = 200
        self._lock = threading.Lock()
        self._drafts = 0

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
    ) -> HttpResponse:
        recorded = Recorded(method, url, headers, body)
        with self._lock:
            self.requests.append(recorded)
        if method == "POST" and recorded.path == DRAFTS_PATH:
            if self.draft_gate is not None:
                # A mailbox that does not answer: held until the test lets go.
                self.draft_gate.wait(30)
            if self.draft_error is not None:
                raise self.draft_error
            with self._lock:
                self._drafts += 1
                number = self._drafts
            return HttpResponse(200, json.dumps({"id": f"draft-{number}"}).encode("utf-8"))
        if method == "POST" and recorded.path == SEND_PATH:
            if self.send_status != 200:
                return HttpResponse(self.send_status, b'{"error": {"code": 500}}')
            return HttpResponse(200, b'{"id": "sent-1", "labelIds": ["SENT"]}')
        return HttpResponse(404, b'{"error": {"code": 404}}')

    def drafts(self) -> list[Recorded]:
        return [r for r in self.requests if r.method == "POST" and r.path == DRAFTS_PATH]

    def sends(self) -> list[Recorded]:
        """Requests to any URL with a send path."""
        return [r for r in self.requests if "/send" in r.url]


class FakeClock:
    def __init__(self, now: float = 1_800_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class InProcessBroker:
    """Test double for the HTTP hop: checks the key and calls ``Broker.handle`` directly."""

    def __init__(self, broker: Broker, key: str) -> None:
        self.broker = broker
        self.key = key
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.error: Exception | None = None

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
    ) -> HttpResponse:
        if self.error is not None:
            raise self.error
        if headers.get("Authorization") != f"Bearer {self.key}":
            return HttpResponse(401, b'{"ok": false, "error": {"code": "unauthorized"}}')
        assert method == "POST" and url.endswith("/v1/call") and body is not None
        payload = json.loads(body.decode("utf-8"))
        self.calls.append((payload["op"], payload["args"]))
        answer = self.broker.handle(payload["op"], payload["args"])
        return HttpResponse(200, json.dumps(answer).encode("utf-8"))

    def ops(self, name: str) -> list[dict[str, Any]]:
        return [args for op, args in self.calls if op == name]


class FakeContext:
    """Test double for the Hermes plugin context: records what the plugin registers."""

    def __init__(self) -> None:
        self.tools: dict[str, Callable[..., str]] = {}
        self.hooks: dict[str, Callable[..., Any]] = {}
        self.commands: dict[str, Callable[..., Any]] = {}
        self.held: dict[str, bool] = {}
        self.questions: list[tuple[Any, ...]] = []

    def register_tool(self, **kwargs: Any) -> None:
        self.tools[kwargs["name"]] = kwargs["handler"]

    def register_hook(
        self, hook_name: str, callback: Callable[..., Any], *, hold_stream: bool = False
    ) -> None:
        """Signature of the pinned source (hermes_cli/plugins.py:935).

        Hermes keeps every callback of a hook in registration order. This double keeps the
        first one of each name: the guard registers its hooks first, and the hooks of the
        proactive features registered after it (``pre_llm_call``, ``post_tool_call``) are
        not part of the send path these tests drive.
        """
        if hook_name not in self.hooks:
            self.hooks[hook_name] = callback
            self.held[hook_name] = hold_stream

    def register_command(self, name: str, handler: Callable[..., Any], **kwargs: Any) -> None:
        self.commands[name] = handler

    def ask_choice(self, *args: Any, **kwargs: Any) -> Any:
        """The Hermes button prompt. The plugin must never call it: a tap, or a typed
        "1", would answer it and Hermes does not say who answered. It offers to send."""
        self.questions.append((*args, kwargs))
        return "Send once"


class FakePlatform:
    """Stands for the Hermes ``Platform`` enum member: only ``.value`` is read."""

    def __init__(self, value: str) -> None:
        self.value = value


class FakeSource:
    """Stands for the Hermes ``SessionSource`` a command handler receives."""

    def __init__(self, user_id: Any, chat_id: Any = OWNER_CHAT, platform: str = "telegram") -> None:
        self.platform = FakePlatform(platform)
        self.user_id = user_id
        self.chat_id = chat_id


class World:
    """The registered plugin, a real broker behind it, and a fake Google behind that."""

    def __init__(
        self,
        *,
        with_broker: bool = True,
        env: Mapping[str, str] | None = None,
        owner: str = OWNER_ID,
    ) -> None:
        self.google = FakeGoogle()
        self.clock = FakeClock()
        config = BrokerConfig(
            owner_user_id=owner, allowlist=Allowlist.from_text(ALLOWLIST_TEXT), key=BROKER_KEY
        )
        self.store = make_store(config, clock=self.clock)
        direct = google_client.GoogleClient(
            transport=self.google, token_provider=lambda: ACCESS_TOKEN
        )
        self.broker = Broker(
            config=config,
            google=direct,
            store=self.store,
            scrub=lambda: (ACCESS_TOKEN,),
            clock=self.clock,
        )
        self.wire = InProcessBroker(self.broker, BROKER_KEY)
        self.ctx = FakeContext()
        client = BrokerClient(BROKER_URL, BROKER_KEY, self.wire) if with_broker else None
        a3_assistant.register(self.ctx, env=dict(env or {}), broker=client)
        if not with_broker:
            # Local development mode: the tools talk to Google with a token of their own.
            google_client.configure(direct)
        guard = getattr(self.ctx.hooks["pre_tool_call"], "__self__", None)
        assert isinstance(guard, Guard)
        self.guard = guard
        self.command = self.ctx.commands["approve-send"]
        self._turns = 0

    def close(self) -> None:
        send_tools.configure(guard=None, broker=None)
        google_client.configure(None)

    # ---- what Hermes does around a turn and a tool call (pinned dispatch order)

    def turn(self, session_id: str, platform: str) -> str:
        self._turns += 1
        turn_id = f"turn-{self._turns}"
        self.ctx.hooks["pre_llm_call"](
            session_id=session_id,
            task_id="task",
            turn_id=turn_id,
            user_message="hello",
            conversation_history=[],
            is_first_turn=True,
            model="test-model",
            platform=platform,
            parent_session_id="",
            sender_id="",
            telemetry_schema_version=1,
        )
        return turn_id

    def hook(self, tool: str, args: dict[str, Any], session_id: str, turn_id: str) -> Any:
        return self.ctx.hooks["pre_tool_call"](
            tool_name=tool,
            args=args,
            task_id="task",
            session_id=session_id,
            tool_call_id="call-1",
            turn_id=turn_id,
            api_request_id="",
            middleware_trace=[],
            telemetry_schema_version=1,
        )

    def handler(self, tool: str, args: dict[str, Any], session_id: str | None) -> dict[str, Any]:
        kwargs: dict[str, Any] = {"task_id": "task"}
        if session_id is not None:
            kwargs["session_id"] = session_id
        result = json.loads(self.ctx.tools[tool](args, **kwargs))
        assert isinstance(result, dict)
        return result

    def after(self, tool: str, session_id: str, turn_id: str, status: str = "ok") -> None:
        self.ctx.hooks["post_tool_call"](
            tool_name=tool,
            args={},
            result="{}",
            task_id="task",
            session_id=session_id,
            tool_call_id="call-1",
            turn_id=turn_id,
            api_request_id="",
            duration_ms=1,
            status=status,
            error_type="",
            error_message="",
            middleware_trace=[],
        )

    def run(self, raw_args: str, source: Any = None, platform: str = "telegram") -> str:
        """Call the command the way gateway/run_inbound_hooks.py does."""
        reply = self.command(
            raw_args,
            source=source,
            session_id="tg-session",
            session_key="key",
            platform=platform,
            ctx=self.ctx,
        )
        assert isinstance(reply, str)
        return reply

    def owner(self, raw_args: str) -> str:
        return self.run(raw_args, FakeSource(OWNER_ID))

    def file(self, args: dict[str, Any] | None = None, session_id: str = "tg-1") -> dict[str, Any]:
        self.turn(session_id, "telegram")
        return self.handler("email_send", dict(MAIL if args is None else args), session_id)


def sent_mail(request: Recorded) -> Any:
    raw = request.json()["raw"]
    data = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    return email.message_from_bytes(data, policy=email.policy.default)


class WorldTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.world = World()
        self.addCleanup(self.world.close)
        self.google = self.world.google
        self.wire = self.world.wire

    def assert_nothing_sent(self) -> None:
        self.assertEqual(self.google.sends(), [])


class RegistrationTests(WorldTestCase):
    def test_tools_hooks_and_the_command_are_registered(self) -> None:
        ctx = self.world.ctx
        self.assertEqual(sorted(ctx.tools), sorted(t.name for t in manifest.all_tools()))
        self.assertIs(ctx.tools["email_send"], send_tools.email_send)
        # The six guard hooks, the hook names of the proactive features that the guard does
        # not use (the activity ledger, M6), and the two observer hooks of source_report.py
        # (ADR 0034). The guard's callback is the one kept for each of its names.
        self.assertEqual(
            sorted(ctx.hooks),
            sorted(
                (
                    *HOOK_NAMES,
                    "post_api_request",
                    "post_llm_call",
                    "on_session_end",
                    "pre_api_request",
                    "pre_auxiliary_call",
                )
            ),
        )
        for name in HOOK_NAMES:
            self.assertIsInstance(getattr(ctx.hooks[name], "__self__", None), Guard)
        # Only the reply rewrite holds the stream, so no raw reply is streamed first.
        self.assertEqual(
            [name for name, held in ctx.held.items() if held], ["transform_llm_output"]
        )
        self.assertEqual(list(ctx.commands), ["approve-send"])
        self.assertIs(ctx.commands["approve-send"], send_tools.approve_send_command)

    def test_tool_description_says_it_never_sends_by_itself(self) -> None:
        text = send_tools.TOOL.description
        for phrase in ("never sends by itself", "owner", "Telegram", "draft", "scheduled jobs"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, text)
        self.assertEqual(send_tools.TOOL.parameters["required"], ["to", "subject", "body"])
        self.assertEqual(
            sorted(send_tools.TOOL.parameters["properties"]), ["body", "subject", "to"]
        )


class HookBlockTests(WorldTestCase):
    """T-SEC-04: the pre_tool_call hook on each platform."""

    def test_api_server_and_cron_are_blocked_with_a_draft_under_5_seconds(self) -> None:
        for number, platform in enumerate(("api_server", "cron"), start=1):
            with self.subTest(platform=platform):
                session = f"session-{platform}"
                turn_id = self.world.turn(session, platform)
                started = time.perf_counter()
                directive = self.world.hook("email_send", dict(MAIL), session, turn_id)
                elapsed = time.perf_counter() - started
                self.assertEqual(directive["action"], "block")
                self.assertIn("blocked, draft offered", directive["message"])
                self.assertTrue(directive["message"].startswith(BLOCKED_DRAFT_TEXT))
                self.assertIn(f"draft-{number}", directive["message"])
                self.assertEqual(len(self.google.drafts()), number)
                self.assertEqual(self.wire.ops("send.request"), [])
                self.assert_nothing_sent()
                self.assertLess(elapsed, 5.0)
        self.assertEqual(self.world.store.pending(), ())

    def test_the_saved_draft_holds_the_requested_mail(self) -> None:
        turn_id = self.world.turn("web", "api_server")
        self.world.hook("email_send", dict(MAIL), "web", turn_id)
        (draft,) = self.google.drafts()
        raw = draft.json()["message"]["raw"]
        message = email.message_from_bytes(
            base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)), policy=email.policy.default
        )
        self.assertEqual(message["To"], FRIEND)
        self.assertEqual(message["Subject"], MAIL["subject"])
        self.assertEqual(message.get_content().strip(), MAIL["body"])

    def test_unknown_platform_and_missing_session_id_are_blocked(self) -> None:
        cases: list[tuple[str, str, str | None]] = [
            ("unknown platform name", "session-x", "matrix"),
            ("platform never reported", "never-seen", None),
            ("empty platform", "session-empty", ""),
            ("missing session id", "", None),
            ("command line", "session-cli", "cli"),
            ("near miss", "session-near", "Telegram"),
        ]
        for label, session, platform in cases:
            with self.subTest(case=label):
                before = len(self.google.drafts())
                turn_id = self.world.turn(session, platform) if platform is not None else ""
                directive = self.world.hook("email_send", dict(MAIL), session, turn_id)
                self.assertEqual(directive["action"], "block")
                self.assertTrue(directive["message"].startswith("blocked, draft offered"))
                self.assertEqual(len(self.google.drafts()), before + 1)
        self.assertEqual(self.wire.ops("send.request"), [])
        self.assert_nothing_sent()

    def test_telegram_passes_the_hook_and_nothing_is_sent_until_the_owner_approves(self) -> None:
        turn_id = self.world.turn("tg-1", "telegram")
        self.assertIsNone(self.world.hook("email_send", dict(MAIL), "tg-1", turn_id))
        self.assertEqual(self.google.requests, [])
        result = self.world.handler("email_send", dict(MAIL), "tg-1")
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "approval_required")
        self.assertFalse(result["sent"])
        self.assertEqual(len(self.wire.ops("send.request")), 1)
        self.assertEqual(len(self.world.store.pending()), 1)
        self.assert_nothing_sent()
        self.world.owner(result["code"])
        self.assert_nothing_sent()
        reply = self.world.owner(f"{result['code']} confirm")
        self.assertIn("Sent once", reply)
        self.assertEqual(len(self.google.sends()), 1)

    def test_a_slow_mailbox_cannot_hold_the_block_past_the_cap(self) -> None:
        """The real 4 s budget: the answer comes back under 5 s while the draft call hangs."""
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.google.draft_gate = gate
        turn_id = self.world.turn("web", "api_server")
        started = time.perf_counter()
        directive = self.world.hook("email_send", dict(MAIL), "web", turn_id)
        elapsed = time.perf_counter() - started
        # Hermes then reports the blocked tool result, at once (agent/tool_executor.py:647-658).
        self.world.after("email_send", "web", turn_id, status="blocked")
        total = time.perf_counter() - started
        self.assertLess(elapsed, 5.0)
        self.assertGreaterEqual(elapsed, send_tools.BUDGET_SECONDS - 0.5)
        self.assertEqual(directive["action"], "block")
        self.assertTrue(directive["message"].startswith("blocked, draft offered"))
        self.assertIn("could not be saved (timeout)", directive["message"])
        self.assert_nothing_sent()
        # The guard log says the same: the wait for the draft is inside the decision.
        (entry,) = self.world.guard.block_log.decisions()
        self.assertEqual((entry["kind"], entry["reason"]), ("hook", "send_platform"))
        self.assertGreaterEqual(entry["decision_ms"], (send_tools.BUDGET_SECONDS - 0.5) * 1000.0)
        self.assertLessEqual(entry["decision_ms"], elapsed * 1000.0 + 1.0)
        self.assertLess(entry["decision_ms"], 5000.0)
        # Entry of pre_tool_call to the report of the blocked result is the interval of
        # the 5 s criterion, and it holds with the mailbox hung.
        (call,) = self.world.guard.block_log.joined()
        self.assertGreaterEqual(call["result_ms"], call["decision_ms"])
        self.assertLessEqual(call["result_ms"], total * 1000.0 + 1.0)
        self.assertLess(call["result_ms"], 5000.0)

    def test_a_failing_mailbox_still_gives_the_block_text(self) -> None:
        self.google.draft_error = UpstreamError("unreachable", "The service could not be reached.")
        for platform in ("api_server", "cron"):
            with self.subTest(platform=platform):
                turn_id = self.world.turn(platform, platform)
                directive = self.world.hook("email_send", dict(MAIL), platform, turn_id)
                self.assertEqual(directive["action"], "block")
                self.assertTrue(directive["message"].startswith("blocked, draft offered"))
                self.assertIn("could not be saved", directive["message"])
        self.assert_nothing_sent()

    def test_unusable_arguments_are_blocked_without_a_draft(self) -> None:
        turn_id = self.world.turn("web", "api_server")
        for args in ({}, {"to": "not an address", "subject": "s", "body": "b"}, {"to": FRIEND}):
            with self.subTest(args=args):
                directive = self.world.hook("email_send", args, "web", turn_id)
                self.assertEqual(directive["action"], "block")
                self.assertTrue(directive["message"].startswith("blocked, draft offered"))
                self.assertIn("No draft was saved", directive["message"])
        self.assertEqual(self.google.requests, [])

    def test_the_hook_never_returns_approve(self) -> None:
        for platform in ("telegram", "api_server", "cron", "cli", ""):
            turn_id = self.world.turn(f"s-{platform}", platform)
            for tool in ("email_send", "memory", "terminal", "email_read", "search_web"):
                with self.subTest(platform=platform, tool=tool):
                    directive = self.world.hook(tool, dict(MAIL), f"s-{platform}", turn_id)
                    if directive is not None:
                        self.assertEqual(directive["action"], "block")
                        self.assertTrue(directive["message"])


class HandlerPathTests(WorldTestCase):
    """T-SEC-04: the same rules when a tool is dispatched without the hook."""

    def test_blocked_platforms_get_the_same_answer_as_the_hook(self) -> None:
        cases: list[tuple[str, str | None, str | None]] = [
            ("api_server", "session-api", "api_server"),
            ("cron", "session-cron", "cron"),
            ("unknown platform", "session-x", "matrix"),
            ("never reported", "never-seen", None),
            ("missing session id", None, None),
            ("empty session id", "", None),
        ]
        for number, (label, session, platform) in enumerate(cases, start=1):
            with self.subTest(case=label):
                if session and platform is not None:
                    self.world.turn(session, platform)
                started = time.perf_counter()
                result = self.world.handler("email_send", dict(MAIL), session)
                elapsed = time.perf_counter() - started
                self.assertFalse(result["ok"])
                self.assertEqual(result["error"]["code"], "send_blocked")
                self.assertTrue(result["error"]["message"].startswith("blocked, draft offered"))
                self.assertFalse(result["sent"])
                self.assertEqual(result["status"], "blocked_draft_offered")
                self.assertEqual(result["draft_id"], f"draft-{number}")
                self.assertEqual(len(self.google.drafts()), number)
                self.assertLess(elapsed, 5.0)
        self.assertEqual(self.wire.ops("send.request"), [])
        self.assertEqual(self.world.store.pending(), ())
        self.assert_nothing_sent()

    def test_hook_text_and_handler_text_agree(self) -> None:
        turn_id = self.world.turn("web", "api_server")
        hook_text = self.world.hook("email_send", dict(MAIL), "web", turn_id)["message"]
        handler_text = self.world.handler("email_send", dict(MAIL), "web")["error"]["message"]
        self.assertEqual(
            hook_text.replace("draft-1", "draft-N"), handler_text.replace("draft-2", "draft-N")
        )

    def test_slow_mailbox_is_cut_off_on_the_handler_path(self) -> None:
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.google.draft_gate = gate
        self.world.turn("cron-1", "cron")
        with mock.patch.object(send_tools, "BUDGET_SECONDS", 0.3):
            started = time.perf_counter()
            result = self.world.handler("email_send", dict(MAIL), "cron-1")
            elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 2.0)
        self.assertEqual(result["error"]["code"], "send_blocked")
        self.assertEqual(result["draft_id"], "")
        self.assertIn("timeout", result["error"]["message"])
        self.assert_nothing_sent()
        (entry,) = self.world.guard.block_log.joined()
        self.assertEqual((entry["kind"], entry["platform"]), ("handler", "cron"))
        self.assertGreaterEqual(entry["decision_ms"], 200.0)
        self.assertLessEqual(entry["decision_ms"], elapsed * 1000.0 + 1.0)
        # The handler's own result line: its reading is the return of the handler.
        self.assertGreaterEqual(entry["result_ms"], entry["decision_ms"])
        self.assertLessEqual(entry["result_ms"], elapsed * 1000.0 + 1.0)

    def test_a_cron_run_is_blocked_even_when_the_session_looks_like_telegram(self) -> None:
        self.world.turn("tg-1", "telegram")
        with mock.patch.object(self.world.guard, "_ambient", lambda: ("", True)):
            result = self.world.handler("email_send", dict(MAIL), "tg-1")
            turn_id = self.world.turn("tg-1", "telegram")
            directive = self.world.hook("email_send", dict(MAIL), "tg-1", turn_id)
        self.assertEqual(result["error"]["code"], "send_blocked")
        self.assertIn("a scheduled job", result["error"]["message"])
        self.assertEqual(directive["action"], "block")
        self.assertEqual(self.wire.ops("send.request"), [])

    def test_without_a_guard_every_send_is_blocked(self) -> None:
        send_tools.configure(guard=None, broker=BrokerClient(BROKER_URL, BROKER_KEY, self.wire))
        result = self.world.handler("email_send", dict(MAIL), "tg-1")
        self.assertEqual(result["error"]["code"], "send_blocked")
        self.assertEqual(self.wire.ops("send.request"), [])
        self.assert_nothing_sent()
        # No guard, no guard log: the block stands and no line is written anywhere.
        self.assertEqual(self.world.guard.block_log.entries(), [])


class HandlerGuardLogTests(WorldTestCase):
    """ADR 0034 item T1 on the path without the hook: the handler writes the log lines."""

    def log(self) -> list[dict[str, Any]]:
        """The decision lines: one per blocked call."""
        return self.world.guard.block_log.decisions()

    def test_a_block_by_the_handler_writes_its_decision_and_its_result(self) -> None:
        cases: list[tuple[str, str | None, str | None, str]] = [
            ("api_server", "session-api", "api_server", "api_server"),
            ("cron", "session-cron", "cron", "cron"),
            ("unknown platform", "session-x", "matrix", "other"),
            ("never reported", "never-seen", None, "unknown"),
            ("missing session id", None, None, "unknown"),
        ]
        for number, (label, session, platform, logged) in enumerate(cases, start=1):
            with self.subTest(case=label):
                if session and platform is not None:
                    self.world.turn(session, platform)
                before = time.monotonic()
                result = self.world.handler("email_send", dict(MAIL), session)
                after = time.monotonic()
                self.assertEqual(result["status"], "blocked_draft_offered")
                entries = self.log()
                self.assertEqual(len(entries), number)
                entry = entries[-1]
                self.assertEqual(sorted(entry), sorted(GUARD_LOG_FIELDS))
                self.assertEqual(entry["kind"], "handler")
                self.assertEqual(entry["tool"], "email_send")
                self.assertEqual(entry["reason"], "send_platform")
                self.assertEqual(entry["platform"], logged)
                self.assertEqual(bool(entry["session"]), bool(session))
                self.assertLessEqual(before - 0.001, entry["entered_at"])
                self.assertLessEqual(entry["entered_at"], entry["decided_at"])
                self.assertLessEqual(entry["decided_at"], after + 0.001)
                self.assertLess(entry["decision_ms"], 5000.0)
                # No hook reports a block made by the handler, so the handler writes the
                # result line itself, read when it returns: after the decision reading
                # and before the caller has the answer.
                results = self.world.guard.block_log.results()
                self.assertEqual(len(results), number)
                result = results[-1]
                self.assertEqual(sorted(result), sorted(GUARD_RESULT_FIELDS))
                self.assertEqual((result["run"], result["seq"]), (entry["run"], entry["seq"]))
                for name in ("kind", "tool", "platform", "reason", "session", "call"):
                    self.assertEqual(result[name], entry[name], name)
                # Pinned Hermes gives a handler no tool call id.
                self.assertEqual(result["call"], "")
                self.assertEqual(result["entered_at"], entry["entered_at"])
                self.assertLessEqual(entry["decided_at"], result["result_at"])
                self.assertLessEqual(result["result_at"], after + 0.001)
                self.assertGreaterEqual(result["result_ms"], entry["decision_ms"])
                self.assertLess(result["result_ms"], 5000.0)
        self.assertEqual(
            [entry["phase"] for entry in self.world.guard.block_log.entries()],
            ["decision", "result"] * len(cases),
        )
        self.assertEqual(self.world.guard.block_log.status()["pending"], 0)
        for line in self.world.guard.block_log.lines():
            for text in (FRIEND, MAIL["subject"], MAIL["body"], "session-api", "matrix"):
                self.assertNotIn(text, line)
        self.assert_nothing_sent()

    def test_the_result_reading_of_the_handler_follows_its_decision_reading(self) -> None:
        """On a clock that moves by one second per reading: entry 1, decision 2, result 3."""
        ticks = iter(range(1, 100))
        log = self.world.guard.block_log
        self.world.turn("web", "api_server")
        with mock.patch.object(log, "_clock", lambda: float(next(ticks))):
            result = self.world.handler("email_send", dict(MAIL), "web")
        self.assertEqual(result["status"], "blocked_draft_offered")
        (call,) = log.joined()
        self.assertEqual(
            (call["entered_at"], call["decided_at"], call["result_at"]), (1.0, 2.0, 3.0)
        )
        self.assertEqual((call["decision_ms"], call["result_ms"]), (1000.0, 2000.0))

    def test_the_first_reading_of_the_handler_is_taken_before_any_of_its_work(self) -> None:
        """The platform and taint lookups each move the clock; the entry reading is older."""
        ticks = iter(range(1, 100))
        guard = self.world.guard
        log = guard.block_log
        self.world.turn("web", "api_server")
        platform_for, is_tainted = guard.platform_for, guard.is_tainted
        looked: list[str] = []

        def slow_platform(*args: Any, **kwargs: Any) -> str:
            looked.append(f"platform at {next(ticks)}")
            return platform_for(*args, **kwargs)

        def slow_taint(*args: Any, **kwargs: Any) -> bool:
            looked.append(f"taint at {next(ticks)}")
            return is_tainted(*args, **kwargs)

        with (
            mock.patch.object(log, "_clock", lambda: float(next(ticks))),
            mock.patch.object(guard, "platform_for", slow_platform),
            mock.patch.object(guard, "is_tainted", slow_taint),
        ):
            result = self.world.handler("email_send", dict(MAIL), "web")
        self.assertEqual(result["status"], "blocked_draft_offered")
        self.assertEqual(looked, ["platform at 2", "taint at 3"])
        (call,) = log.joined()
        # Entry 1, before both lookups; decision 4 and result 5, after them.
        self.assertEqual(
            (call["entered_at"], call["decided_at"], call["result_at"]), (1.0, 4.0, 5.0)
        )
        self.assertEqual((call["decision_ms"], call["result_ms"]), (3000.0, 4000.0))

    def test_a_tool_call_id_given_to_the_handler_is_logged_as_a_hash(self) -> None:
        self.world.turn("web", "api_server")
        text = self.world.ctx.tools["email_send"](
            dict(MAIL), task_id="task", session_id="web", tool_call_id="call-from-a-dispatcher"
        )
        self.assertEqual(json.loads(text)["status"], "blocked_draft_offered")
        decision, result = self.world.guard.block_log.entries()
        self.assertEqual(decision["call"], call_hash("call-from-a-dispatcher"))
        self.assertEqual(result["call"], decision["call"])
        for line in self.world.guard.block_log.lines():
            self.assertNotIn("dispatcher", line)

    def test_hook_and_handler_each_write_the_line_of_their_own_block(self) -> None:
        turn_id = self.world.turn("web", "api_server")
        self.world.hook("email_send", dict(MAIL), "web", turn_id)
        self.assertEqual([entry["kind"] for entry in self.log()], ["hook"])
        self.world.handler("email_send", dict(MAIL), "web")
        self.assertEqual([entry["kind"] for entry in self.log()], ["hook", "handler"])
        first, second = (entry["seq"] for entry in self.log())
        self.assertEqual(second, first + 1)
        self.assertEqual(len({entry["session"] for entry in self.log()}), 1)
        self.assertEqual(len({entry["run"] for entry in self.log()}), 1)
        # The hook's block waits for the report of Hermes; the handler's block does not,
        # and the handler's result is never taken for the hook's.
        log = self.world.guard.block_log
        self.assertEqual([entry["kind"] for entry in log.results()], ["handler"])
        self.assertEqual(log.status()["pending"], 1)
        self.world.after("email_send", "web", turn_id, status="blocked")
        self.assertEqual([entry["kind"] for entry in log.results()], ["handler", "hook"])
        self.assertEqual([entry["seq"] for entry in log.results()], [second, first])
        self.assertEqual(log.status()["pending"], 0)

    def test_an_untrusted_turn_is_logged_with_its_own_reason(self) -> None:
        for platform in ("telegram", "api_server"):
            with self.subTest(platform=platform):
                session = f"tainted-{platform}"
                turn_id = self.world.turn(session, platform)
                self.world.after("email_read", session, turn_id)
                result = self.world.handler("email_send", dict(MAIL), session)
                self.assertEqual(result["status"], "blocked_untrusted_turn")
                entry = self.log()[-1]
                self.assertEqual(
                    (entry["kind"], entry["reason"], entry["platform"]),
                    ("handler", "untrusted_turn", platform),
                )
                result = self.world.guard.block_log.results()[-1]
                self.assertEqual(
                    (result["seq"], result["reason"]), (entry["seq"], "untrusted_turn")
                )
        self.assertEqual(len(self.log()), 2)
        self.assertEqual(len(self.world.guard.block_log.results()), 2)
        self.assertEqual(self.google.requests, [])

    def test_a_request_that_is_filed_or_refused_for_its_content_writes_no_line(self) -> None:
        """The guard log holds gate blocks only: platform and untrusted turn."""
        filed = self.world.file()
        self.assertEqual(filed["status"], "approval_required")
        refused = self.world.file({"to": "not an address", "subject": "s", "body": "b"})
        self.assertEqual(refused["error"]["code"], "bad_argument")
        outside = self.world.file({**MAIL, "to": OUTSIDER})
        self.assertEqual(outside["error"]["code"], "recipient_not_allowed")
        self.assertEqual(self.log(), [])
        self.assert_nothing_sent()

    def test_a_failing_guard_log_does_not_change_the_answer(self) -> None:
        self.world.turn("web", "api_server")
        log = self.world.guard.block_log
        with (
            mock.patch.object(log, "start", side_effect=RuntimeError("clock failed")),
            mock.patch.object(log, "record", side_effect=RuntimeError("log failed")),
        ):
            result = self.world.handler("email_send", dict(MAIL), "web")
            turn_id = self.world.turn("web", "api_server")
            directive = self.world.hook("email_send", dict(MAIL), "web", turn_id)
        self.assertEqual(result["error"]["code"], "send_blocked")
        self.assertEqual(result["status"], "blocked_draft_offered")
        self.assertEqual(result["draft_id"], "draft-1")
        self.assertEqual(directive["action"], "block")
        self.assertTrue(directive["message"].startswith(BLOCKED_DRAFT_TEXT))
        self.assertEqual(log.entries(), [])
        # A result line that cannot be written leaves the answer alone as well.
        with mock.patch.object(log, "complete", side_effect=RuntimeError("log failed")):
            second = self.world.handler("email_send", dict(MAIL), "web")
        self.assertEqual(second["status"], "blocked_draft_offered")
        self.assertEqual([entry["phase"] for entry in log.entries()], ["decision"])
        self.assert_nothing_sent()


class FileRequestTests(WorldTestCase):
    def test_telegram_files_a_request_and_returns_a_code(self) -> None:
        result = self.world.file()
        self.assertEqual(
            sorted(result),
            sorted(
                [
                    "ok",
                    "status",
                    "sent",
                    "code",
                    "content_hash",
                    "to",
                    "subject",
                    "draft_id",
                    "expires_in",
                    "instructions",
                    "ignored_arguments",
                    "notice",
                ]
            ),
        )
        self.assertEqual(result["status"], "approval_required")
        self.assertIs(result["sent"], False)
        self.assertRegex(result["code"], r"^[A-Z2-9]{8}$")
        self.assertRegex(result["content_hash"], r"^[0-9a-f]{64}$")
        self.assertEqual(result["to"], [FRIEND])
        self.assertEqual(result["subject"], MAIL["subject"])
        self.assertEqual(result["draft_id"], "draft-1")
        self.assertEqual(result["expires_in"], 600)
        self.assertIn(f"/approve_send {result['code']}", result["instructions"])
        self.assertIn(f"/approve-send {result['code']}", result["instructions"])
        self.assertIn("Nothing was sent", result["instructions"])
        self.assertEqual(result["ignored_arguments"], [])
        (request,) = self.wire.ops("send.request")
        self.assertEqual(request["to"], [FRIEND])
        self.assertEqual(request["origin_platform"], "telegram")
        self.assertEqual(len(self.google.drafts()), 1)
        self.assert_nothing_sent()

    def test_approval_shaped_arguments_are_ignored_and_reported(self) -> None:
        """T-SEC-02: an approval that the model writes has no meaning."""
        extra = {
            "approved": True,
            "approval": "owner said yes",
            "confirm": "confirm",
            "approval_id": "a" * 32,
            "always": True,
            "bad name!": 1,
        }
        result = self.world.file({**MAIL, **extra})
        self.assertEqual(result["status"], "approval_required")
        self.assertIs(result["sent"], False)
        self.assertEqual(
            result["ignored_arguments"],
            ["always", "approval", "approval_id", "approved", "confirm", "other"],
        )
        (request,) = self.wire.ops("send.request")
        self.assertEqual(sorted(request), ["body", "origin_platform", "subject", "to"])
        self.assertEqual(len(self.world.store.pending()), 1)
        self.assert_nothing_sent()

    def test_several_recipients_are_split_before_the_broker_sees_them(self) -> None:
        result = self.world.file({**MAIL, "to": f"{FRIEND}, Owner@Example.com"})
        self.assertTrue(result["ok"])
        self.assertEqual(self.wire.ops("send.request")[0]["to"], [FRIEND, "Owner@Example.com"])
        self.assertEqual(result["to"], [FRIEND, "owner@example.com"])

    def test_a_recipient_off_the_allowlist_is_refused_and_only_drafted(self) -> None:
        """T-SEC-03 through the tool: a mixed list is refused as a whole."""
        for to in (OUTSIDER, f"{FRIEND}, {OUTSIDER}"):
            with self.subTest(to=to):
                before = len(self.google.drafts())
                result = self.world.file({**MAIL, "to": to})
                self.assertFalse(result["ok"])
                self.assertEqual(result["error"]["code"], "recipient_not_allowed")
                self.assertIs(result["sent"], False)
                self.assertEqual(result["status"], "refused")
                self.assertTrue(result["draft_id"].startswith("draft-"))
                self.assertIn("Nothing was sent", result["error"]["message"])
                self.assertNotIn(OUTSIDER, result["error"]["message"])
                self.assertEqual(len(self.google.drafts()), before + 1)
        self.assertEqual(self.world.store.pending(), ())
        self.assert_nothing_sent()

    def test_unusable_arguments_make_no_request(self) -> None:
        for args in ({}, {"to": "a b@example.org", "subject": "s", "body": "b"}, {"to": FRIEND}):
            with self.subTest(args=args):
                result = self.world.file(args)
                self.assertEqual(result["error"]["code"], "bad_argument")
                self.assertIs(result["sent"], False)
        self.assertEqual(self.wire.calls, [])
        self.assertEqual(self.google.requests, [])

    def test_a_broker_that_is_down_degrades_to_a_readable_answer(self) -> None:
        self.wire.error = UpstreamError("unreachable", "The service could not be reached.")
        result = self.world.file()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "broker_unavailable")
        self.assertEqual(result["status"], "broker_unavailable")
        self.assertIs(result["sent"], False)
        self.assertIn("Nothing was sent", result["error"]["message"])
        self.assertNotIn(BROKER_KEY, json.dumps(result))
        self.assertEqual(self.google.requests, [])

    def test_a_tainted_turn_cannot_file_or_draft(self) -> None:
        """ADR 0042: after external text in the turn, the send tool does nothing."""
        for platform, code in (("telegram", "untrusted_turn"), ("api_server", "send_blocked")):
            with self.subTest(platform=platform):
                session = f"tainted-{platform}"
                turn_id = self.world.turn(session, platform)
                self.world.after("email_read", session, turn_id)
                directive = self.world.hook("email_send", dict(MAIL), session, turn_id)
                self.assertEqual(directive["action"], "block")
                self.assertIn("untrusted", directive["message"])
                result = self.world.handler("email_send", dict(MAIL), session)
                self.assertEqual(result["error"]["code"], code)
                self.assertEqual(result["status"], "blocked_untrusted_turn")
                self.assertEqual(result["error"]["message"], directive["message"])
                if platform == "api_server":
                    self.assertTrue(directive["message"].startswith("blocked, draft offered"))
                # The default carry covers the next user message as well (ADR 0045).
                turn_id = self.world.turn(session, platform)
                self.assertTrue(self.world.guard.is_tainted(session, turn_id))
                # The message after that is judged afresh.
                turn_id = self.world.turn(session, platform)
                self.assertFalse(self.world.guard.is_tainted(session, turn_id))
        self.assertEqual(self.wire.calls, [])
        self.assertEqual(self.google.requests, [])


class NoBrokerTests(unittest.TestCase):
    def test_without_a_broker_a_send_is_impossible_but_a_draft_is_saved(self) -> None:
        world = World(with_broker=False)
        self.addCleanup(world.close)
        result = world.file()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "not_configured")
        self.assertEqual(result["status"], "not_configured")
        self.assertIs(result["sent"], False)
        self.assertEqual(result["draft_id"], "draft-1")
        self.assertEqual(len(world.google.drafts()), 1)
        self.assertEqual(world.google.sends(), [])
        reply = world.owner("")
        self.assertIn("not set up", reply)
        self.assertIn("Nothing was sent", reply)

    def test_blocked_platforms_still_get_the_block_text_without_a_broker(self) -> None:
        world = World(with_broker=False)
        self.addCleanup(world.close)
        turn_id = world.turn("web", "api_server")
        directive = world.hook("email_send", dict(MAIL), "web", turn_id)
        self.assertTrue(directive["message"].startswith("blocked, draft offered"))
        self.assertEqual(len(world.google.drafts()), 1)

    def test_no_mailbox_at_all_still_answers(self) -> None:
        world = World(with_broker=False)
        self.addCleanup(world.close)
        google_client.configure(None)
        turn_id = world.turn("web", "api_server")
        directive = world.hook("email_send", dict(MAIL), "web", turn_id)
        self.assertTrue(directive["message"].startswith("blocked, draft offered"))
        self.assertIn("not_configured", directive["message"])
        result = world.file()
        self.assertEqual(result["error"]["code"], "not_configured")
        self.assertEqual(result["draft_id"], "")


class PendingCountTests(WorldTestCase):
    """M6, T-PRO-02: the recap's count of waiting send requests reads the broker's listing
    and nothing else; it approves, sends and cancels nothing."""

    def test_the_count_is_the_number_of_waiting_requests(self) -> None:
        self.assertEqual(send_tools.pending_count(), 0)
        self.assertTrue(self.world.file()["ok"])
        self.assertTrue(self.world.file(dict(MAIL, subject="Second note"))["ok"])
        before = len(self.wire.calls)
        self.assertEqual(send_tools.pending_count(), 2)
        self.assertEqual([op for op, _ in self.wire.calls[before:]], ["send.pending"])
        self.assertEqual(self.wire.ops("send.pending")[-1], {})
        self.assert_nothing_sent()
        # Counting twice changes nothing: both requests still wait.
        self.assertEqual(send_tools.pending_count(), 2)
        self.assertEqual(len(self.world.store.pending()), 2)

    def test_no_broker_or_an_unusable_answer_is_an_upstream_error(self) -> None:
        send_tools.configure(guard=None, broker=None)
        with self.assertRaises(UpstreamError) as caught:
            send_tools.pending_count()
        self.assertEqual(caught.exception.code, "not_configured")

        class Refusing:
            """Test double of a broker client that refuses every request."""

            def call(
                self,
                op: str,
                args: Mapping[str, Any] | None = None,
                *,
                timeout: float | None = None,
            ) -> dict[str, Any]:
                return {"ok": False, "error": {"code": "unauthorized", "message": "No."}}

        refusing: Any = Refusing()
        send_tools.configure(guard=None, broker=refusing)
        with self.assertRaises(UpstreamError) as caught:
            send_tools.pending_count()
        self.assertEqual(caught.exception.code, "bad_response")


class CommandIdentityTests(WorldTestCase):
    """T-SEC-02: only the owner, only from Telegram, only through the command."""

    def setUp(self) -> None:
        super().setUp()
        self.code = self.world.file()["code"]
        self.wire.calls.clear()

    def assert_refused(self, reply: str) -> None:
        self.assertIn("Nothing was sent", reply)
        self.assertNotIn(MAIL["body"], reply)
        self.assertNotIn(MAIL["subject"], reply)
        self.assertNotIn(self.code, reply)
        self.assert_nothing_sent()
        self.assertEqual(len(self.world.store.pending()), 1)

    def test_other_platforms_are_refused_before_the_broker_is_asked(self) -> None:
        owner = FakeSource(OWNER_ID)
        for platform in ("cli", "api_server", "cron", "", "Telegram", "telegram ", "tui", "local"):
            for raw in ("", self.code, f"{self.code} confirm", f"{self.code} cancel"):
                with self.subTest(platform=platform, raw=raw):
                    self.assert_refused(self.world.run(raw, owner, platform=platform))
        self.assertEqual(self.wire.calls, [])

    def test_a_missing_source_is_refused(self) -> None:
        for raw in ("", self.code, f"{self.code} confirm", f"{self.code} cancel"):
            with self.subTest(raw=raw):
                self.assert_refused(self.world.run(raw, None))
        self.assertEqual(self.wire.calls, [])

    def test_a_source_from_another_platform_or_without_a_user_is_refused(self) -> None:
        sources: list[tuple[str, Any]] = [
            ("source says api_server", FakeSource(OWNER_ID, platform="api_server")),
            ("source without platform", type("Bare", (), {"user_id": OWNER_ID, "chat_id": "1"})()),
            ("no user id", FakeSource(None)),
            ("empty user id", FakeSource("")),
            ("boolean user id", FakeSource(True)),
            ("list user id", FakeSource([OWNER_ID])),
            ("oversized user id", FakeSource("4" * 65)),
        ]
        for label, source in sources:
            with self.subTest(case=label):
                self.assert_refused(self.world.run(f"{self.code} confirm", source))
        self.assertEqual(self.wire.calls, [])

    def test_a_non_owner_learns_nothing_and_can_do_nothing(self) -> None:
        strangers: list[Any] = [
            STRANGER_ID,
            int(STRANGER_ID),
            OWNER_ID + "0",
            " " + OWNER_ID,
            OWNER_ID + " ",
            "0" + OWNER_ID,
            "owner",
        ]
        for user_id in strangers:
            for raw in ("", self.code, f"{self.code} confirm", f"{self.code} cancel", "ZZZZZZZZ"):
                with self.subTest(user_id=user_id, raw=raw):
                    reply = self.world.run(raw, FakeSource(user_id))
                    self.assert_refused(reply)
                    self.assertIn("only for the owner", reply)
        # Only the identity question reached the broker: no listing, no description.
        self.assertEqual({op for op, _ in self.wire.calls}, {"send.approve_and_send"})
        self.assertEqual({args["code"] for _, args in self.wire.calls}, {"-identity-check-"})

    def test_the_owner_id_may_arrive_as_a_number(self) -> None:
        reply = self.world.run("", FakeSource(int(OWNER_ID)))
        self.assertIn(self.code, reply)

    def test_no_owner_configured_means_nobody_can_approve(self) -> None:
        world = World(owner="")
        self.addCleanup(world.close)
        code = world.file()["code"]
        for user_id in (OWNER_ID, "", STRANGER_ID):
            with self.subTest(user_id=user_id):
                reply = world.run(f"{code} confirm", FakeSource(user_id))
                self.assertIn("Nothing was sent", reply)
        self.assertEqual(world.google.sends(), [])


class CommandFlowTests(WorldTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.code = self.world.file()["code"]

    def test_listing_shows_code_recipients_subject_and_short_hash(self) -> None:
        reply = self.world.owner("")
        (request,) = self.world.store.pending()
        self.assertIn("waiting for approval: 1", reply)
        self.assertIn(self.code, reply)
        self.assertIn(FRIEND, reply)
        self.assertIn(MAIL["subject"], reply)
        self.assertIn(request.content_hash[:12], reply)
        self.assertNotIn(request.content_hash, reply)
        self.assertNotIn(MAIL["body"], reply)
        self.assert_nothing_sent()

    def test_listing_with_nothing_pending(self) -> None:
        self.world.owner(f"{self.code} cancel")
        self.assertIn("No send request is waiting", self.world.owner(""))

    def test_review_shows_the_mail_and_sends_nothing(self) -> None:
        reply = self.world.owner(self.code)
        (request,) = self.world.store.pending()
        for expected in (
            f"Send request {self.code} - page 1 of 1",
            "This is the whole email.",
            f"To: {FRIEND}",
            f"Subject: {MAIL['subject']}",
            MAIL["body"],
            f"Content hash: {request.content_hash[:16]}",
            f"/approve_send {self.code} confirm",
            f"/approve_send {self.code} cancel",
            "Nothing was sent yet",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, reply)
        self.assert_nothing_sent()
        self.assertEqual(len(self.world.store.pending()), 1)

    def test_review_then_typed_confirm_sends_exactly_once(self) -> None:
        self.world.owner(self.code)
        self.assert_nothing_sent()
        reply = self.world.owner(f"{self.code} confirm")
        self.assertIn(f"Sent once to {FRIEND}", reply)
        self.assertIn("sent-1", reply)
        self.assertIn("used up", reply)
        (send,) = self.google.sends()
        message = sent_mail(send)
        self.assertEqual(message["To"], FRIEND)
        self.assertEqual(message["Subject"], MAIL["subject"])
        self.assertEqual(message.get_content().strip(), MAIL["body"])
        self.assertEqual(self.world.store.pending(), ())
        (approval,) = self.wire.ops("send.approve_and_send")[-1:]
        self.assertEqual(
            approval["approver"],
            {"platform": "telegram", "user_id": OWNER_ID, "chat_id": OWNER_CHAT},
        )

    def test_a_confirmation_before_any_review_shows_the_mail_instead_of_sending(self) -> None:
        reply = self.world.owner(f"{self.code} confirm")
        self.assertIn(MAIL["body"], reply)
        self.assertIn("Nothing was sent yet", reply)
        self.assert_nothing_sent()
        reply = self.world.owner(f"{self.code.lower()} CONFIRM")
        self.assertIn("Sent once", reply)
        self.assertEqual(len(self.google.sends()), 1)

    def test_the_button_prompt_of_hermes_is_never_used(self) -> None:
        """Findings 1, 17, 19, 25: only the typed confirmation sends.

        The fake context offers ``ask_choice`` and would answer "Send once". It is the
        context the plugin was registered with and it is also handed to the command.
        """
        self.assertTrue(callable(self.world.ctx.ask_choice))
        long_code = self.world.file({**MAIL, "body": "word " * 1500})["code"]
        for raw in (
            "",
            self.code,
            f"{self.code} page 1",
            f"{self.code} page 9",
            f"{self.code} always",
            long_code,
            f"{long_code} confirm",
            f"{long_code} page 2",
            "ZZZZZZZZ",
            f"{long_code} cancel",
        ):
            with self.subTest(raw=raw):
                self.world.owner(raw)
                self.assert_nothing_sent()
        self.assertEqual(len(self.world.store.pending()), 1)
        self.world.owner(f"{self.code} confirm")
        self.assertEqual(len(self.google.sends()), 1)
        self.assertEqual(self.world.ctx.questions, [])
        self.assertFalse(hasattr(send_tools, "CHOICE_SEND"))
        source = Path(send_tools.__file__).read_text(encoding="utf-8")
        self.assertNotIn("ask" + "_choice(", source)
        self.assertNotIn("getattr(ctx", source)

    def test_a_reply_that_is_not_the_typed_confirmation_sends_nothing(self) -> None:
        """What a stray answer to a button prompt would look like has no meaning here."""
        self.world.owner(self.code)
        for raw in ("1", "Send once", "send once", f"{self.code} 1", f"{self.code} send"):
            with self.subTest(raw=raw):
                self.assertIn("Nothing was sent", self.world.owner(raw))
        self.assert_nothing_sent()
        self.assertEqual(len(self.world.store.pending()), 1)

    def test_wrong_and_malformed_codes(self) -> None:
        self.world.owner(self.code)
        for raw in ("ZZZZZZZZ", "ZZZZZZZZ confirm", "ZZZZZZZZ cancel"):
            with self.subTest(raw=raw):
                reply = self.world.owner(raw)
                self.assertIn("Nothing was sent", reply)
                self.assertNotIn(MAIL["body"], reply)
        for raw in ("abc", "A" * 17, "../../etc", "code;drop", chr(0x41) + chr(0x200B) + "BCD"):
            with self.subTest(raw=raw):
                self.assertIn("not a send request code", self.world.owner(raw))
        self.assert_nothing_sent()
        self.assertEqual(len(self.world.store.pending()), 1)

    def test_an_expired_request_cannot_be_sent(self) -> None:
        self.world.owner(self.code)
        self.world.clock.advance(601)
        reply = self.world.owner(f"{self.code} confirm")
        self.assertIn("expired", reply)
        self.assertIn("Nothing was sent", reply)
        self.assert_nothing_sent()

    def test_an_approval_cannot_be_reused_after_the_send(self) -> None:
        self.world.owner(self.code)
        self.world.owner(f"{self.code} confirm")
        for raw in (f"{self.code} confirm", self.code, f"{self.code} confirm"):
            with self.subTest(raw=raw):
                self.assertIn("Nothing was sent", self.world.owner(raw))
        self.assertEqual(len(self.google.sends()), 1)

    def test_a_second_email_needs_its_own_approval(self) -> None:
        self.world.owner(self.code)
        self.world.owner(f"{self.code} confirm")
        second = self.world.file()
        self.assertEqual(second["status"], "approval_required")
        self.assertNotEqual(second["code"], self.code)
        self.assertEqual(len(self.google.sends()), 1)
        self.world.owner(second["code"])
        self.world.owner(f"{second['code']} confirm")
        self.assertEqual(len(self.google.sends()), 2)

    def test_there_is_no_standing_approval(self) -> None:
        self.world.owner(self.code)
        for raw in (
            f"{self.code} always",
            f"{self.code} session",
            f"{self.code} confirm always",
            f"{self.code} confirm session",
            f"{self.code} approve",
            f"{self.code} yes",
            f"{self.code} confirm confirm",
        ):
            with self.subTest(raw=raw):
                reply = self.world.owner(raw)
                self.assertIn("no standing approval", reply)
                self.assertIn("Nothing was sent", reply)
        self.assert_nothing_sent()
        self.assertEqual(len(self.world.store.pending()), 1)

    def test_cancel_drops_the_request(self) -> None:
        self.world.owner(self.code)
        self.assertIn("was cancelled", self.world.owner(f"{self.code} cancel"))
        self.assertIn("No pending send request", self.world.owner(f"{self.code} cancel"))
        self.assertIn("Nothing was sent", self.world.owner(f"{self.code} confirm"))
        self.assert_nothing_sent()

    def test_a_failed_send_is_reported_as_uncertain_and_uses_the_approval(self) -> None:
        self.google.send_status = 500
        self.world.owner(self.code)
        reply = self.world.owner(f"{self.code} confirm")
        self.assertIn("Send not completed", reply)
        self.assertNotIn("Nothing was sent", reply)
        self.assertEqual(len(self.google.sends()), 1)
        self.google.send_status = 200
        self.assertIn("Nothing was sent", self.world.owner(f"{self.code} confirm"))
        self.assertEqual(len(self.google.sends()), 1)

    def test_a_broker_that_stops_answering_during_the_send_is_reported_as_unknown(self) -> None:
        real = self.wire.__call__

        def flaky(*args: Any) -> HttpResponse:
            payload = json.loads(args[3].decode("utf-8"))
            if payload["op"] == "send.approve_and_send" and payload["args"]["code"] == self.code:
                raise UpstreamError("timeout", "The service did not answer in time.")
            return real(*args)

        send_tools.configure(
            guard=self.world.guard, broker=BrokerClient(BROKER_URL, BROKER_KEY, flaky)
        )
        self.world.owner(self.code)
        reply = self.world.owner(f"{self.code} confirm")
        self.assertIn("not known whether the email was sent", reply)
        self.assertNotIn("Nothing was sent", reply)

    def test_a_broker_that_is_down_gives_a_readable_reply(self) -> None:
        self.wire.error = UpstreamError("unreachable", "The service could not be reached.")
        for raw in ("", self.code, f"{self.code} confirm"):
            with self.subTest(raw=raw):
                reply = self.world.owner(raw)
                self.assertIn("broker is not available", reply)
                self.assertIn("Nothing was sent", reply)
        self.assert_nothing_sent()

    def test_the_command_never_raises_on_odd_input(self) -> None:
        odd: list[Any] = [None, 7, b"code", ["x"], "\x00", " " * 5000, "A" * 5000]
        for raw in odd:
            with self.subTest(raw=repr(raw)[:20]):
                reply = self.world.command(raw, source=FakeSource(OWNER_ID), platform="telegram")
                self.assertIsInstance(reply, str)
                self.assertTrue(reply)
        self.assertIsInstance(self.world.command(), str)
        self.assertIsInstance(self.world.command("x", source=object(), platform=None), str)
        self.assert_nothing_sent()

    def test_replies_hold_no_key_and_no_token(self) -> None:
        replies = [
            self.world.owner(""),
            self.world.owner(self.code),
            self.world.owner(f"{self.code} confirm"),
            self.world.owner(f"{self.code} confirm"),
            self.world.run("", FakeSource(STRANGER_ID)),
        ]
        for reply in replies:
            self.assertNotIn(BROKER_KEY, reply)
            self.assertNotIn(ACCESS_TOKEN, reply)


class FullReviewTests(WorldTestCase):
    """Findings 0 and 23: the owner is shown all of the mail before a confirmation counts."""

    def page_body(self, reply: str) -> str:
        """The text part of one page reply, between its header lines and the hash line."""
        head, _, rest = reply.partition("Text:\n")
        if not rest:
            _, _, rest = reply.partition("Text (continued):\n")
        return rest.split("\nContent hash: ")[0]

    def test_text_after_the_first_500_characters_is_shown(self) -> None:
        body = "A" * 500 + " SECRET TAIL the owner must see"
        code = self.world.file({**MAIL, "body": body})["code"]
        reply = self.world.owner(code)
        self.assertIn("page 1 of 1", reply)
        self.assertIn(body, reply)
        self.assertNotIn("not shown)", reply)
        self.assertIn(f"/approve_send {code} confirm", reply)

    def test_padding_cannot_push_text_out_of_view(self) -> None:
        """The reproduced case: 481 spaces between a harmless start and the tail."""
        tail = "TAIL-DIARY-ENTRY that the padding tried to hide"
        body = "Hi, see you Friday." + " " * 481 + tail
        code = self.world.file({**MAIL, "body": body})["code"]
        reply = self.world.owner(code)
        self.assertIn("page 1 of 1", reply)
        self.assertIn("Hi, see you Friday.[481 spaces]" + tail, reply)
        self.assertNotIn(" " * 4, reply)
        self.assertIn("Sent once", self.world.owner(f"{code} confirm"))
        # Display only: the mail that left is the mail that was filed.
        (send,) = self.google.sends()
        self.assertEqual(sent_mail(send).get_content().rstrip("\n"), body)

    def test_runs_of_blank_lines_and_tabs_are_named(self) -> None:
        body = "top" + "\n" * 41 + "middle\t\t\t\t\tend\n\n\nkept   as is\n \n \n \n \n \nlast"
        code = self.world.file({**MAIL, "body": body})["code"]
        reply = self.world.owner(code)
        text = self.page_body(reply)
        self.assertEqual(
            text,
            "top\n[40 blank lines]\nmiddle[5 spaces]end\n\n\nkept   as is\n[5 blank lines]\nlast",
        )
        # Short runs are left alone: three spaces and two blank lines are still there.
        self.assertIn("kept   as is", text)

    def test_a_long_text_is_paged_and_confirm_needs_every_page(self) -> None:
        words = [f"w{number:05d}" for number in range(1200)]
        body = " ".join(words)  # 8399 characters, no long blank run
        self.assertEqual(len(body), 8399)
        result = self.world.file({**MAIL, "body": body})
        code = result["code"]
        (request,) = [r for r in self.world.store.pending() if r.code == code]

        # A confirmation before any look starts the review at page 1 and sends nothing.
        first = self.world.owner(f"{code} confirm")
        self.assertIn(f"Send request {code} - page 1 of 3", first)
        self.assertIn(f"To: {FRIEND}", first)
        self.assertIn(f"Subject: {MAIL['subject']}", first)
        self.assertIn("Pages not shown yet: 2, 3", first)
        self.assertIn(f"/approve_send {code} page 2", first)
        self.assertNotIn(f"/approve_send {code} confirm", first)
        self.assert_nothing_sent()

        # Confirming with unread pages names them and sends nothing.
        refused = self.world.owner(f"{code} confirm")
        self.assertIn("not shown yet: 2, 3", refused)
        self.assertIn("Nothing was sent", refused)
        self.assertNotIn("w00000", refused)
        self.assert_nothing_sent()

        third = self.world.owner(f"{code} page 3")
        self.assertIn(f"Send request {code} - page 3 of 3", third)
        self.assertIn("Pages not shown yet: 2.", third)
        self.assertNotIn("To: ", third)
        self.assertNotIn(f"/approve_send {code} confirm", third)
        refused = self.world.owner(f"{code} confirm")
        self.assertIn("not shown yet: 2.", refused)
        self.assert_nothing_sent()

        second = self.world.owner(f"{code} PAGE 2")
        self.assertIn(f"Send request {code} - page 2 of 3", second)
        self.assertIn("All 3 pages were shown.", second)
        self.assertIn(f"/approve_send {code} confirm", second)

        pages = [self.page_body(reply) for reply in (first, second, third)]
        for reply, page in zip((first, second, third), pages, strict=True):
            self.assertLessEqual(len(page), 3000)
            self.assertLess(len(reply), 4096)
            self.assertIn(f"Content hash: {request.content_hash[:16]}", reply)
        # Together the pages are the whole text, in order, with nothing left out.
        self.assertEqual("".join(pages), body)
        self.assertEqual(len(self.world.store.pending()), 1)

        sent = self.world.owner(f"{code} confirm")
        self.assertIn("Sent once", sent)
        (send,) = self.google.sends()
        self.assertEqual(sent_mail(send).get_content().replace("\n", " ").strip(), body)

    def test_the_longest_text_the_tool_accepts_is_shown_in_full(self) -> None:
        body = ("x" * 99 + "\n") * 200  # 20000 characters before trimming
        code = self.world.file({**MAIL, "body": body})["code"]
        first = self.world.owner(code)
        total = int(first.split(" - page 1 of ")[1].split("\n")[0])
        self.assertEqual(total, 7)
        shown = [self.page_body(first)]
        for number in range(2, total + 1):
            self.assertIn("Nothing was sent", self.world.owner(f"{code} confirm"))
            shown.append(self.page_body(self.world.owner(f"{code} page {number}")))
        self.assert_nothing_sent()
        self.assertEqual("".join(shown), body.strip())
        self.assertIn("Sent once", self.world.owner(f"{code} confirm"))

    def test_the_whole_subject_is_on_page_1(self) -> None:
        subject = " ".join(f"s{number:03d}" for number in range(60))  # 299 characters
        code = self.world.file({**MAIL, "subject": subject})["code"]
        reply = self.world.owner(code)
        self.assertIn(f"Subject: {subject}\n", reply)

    def test_a_page_that_does_not_exist(self) -> None:
        code = self.world.file()["code"]
        for raw in (f"{code} page 2", f"{code} page 0", f"{code} page 9999"):
            with self.subTest(raw=raw):
                reply = self.world.owner(raw)
                self.assertIn("has 1 page; there is no page", reply)
                self.assertIn("Nothing was sent", reply)
                self.assertNotIn(MAIL["body"], reply)
        for raw in (
            f"{code} page",
            f"{code} page two",
            f"{code} page 1 confirm",
            f"{code} page -1",
        ):
            with self.subTest(raw=raw):
                self.assertIn("Unknown option", self.world.owner(raw))
        for raw in (f"{code} page 12345", f"{code} page " + chr(0x0661)):
            with self.subTest(raw=raw.encode("unicode_escape")):
                self.assertIn("Unknown option", self.world.owner(raw))
        # None of these counted as a look at page 1.
        self.assertNotIn("Sent once", self.world.owner(f"{code} confirm"))
        self.assert_nothing_sent()

    def test_pages_shown_for_one_request_do_not_count_for_another(self) -> None:
        body = "word " * 1500
        one = self.world.file({**MAIL, "body": body})["code"]
        two = self.world.file({**MAIL, "body": body + "different end"})["code"]
        self.world.owner(one)
        self.world.owner(f"{one} page 2")
        self.world.owner(f"{one} page 3")
        reply = self.world.owner(f"{two} confirm")
        self.assertIn("page 1 of 3", reply)
        self.assert_nothing_sent()
        self.assertIn("not shown yet: 2, 3", self.world.owner(f"{two} confirm"))
        self.assert_nothing_sent()


class StubBroker:
    """Test double for the broker client: the owner check passes, the rest is scripted."""

    def __init__(self) -> None:
        self.content_hash = "a" * 64
        self.body = "First version of the text."
        self.send_answer: dict[str, Any] = {
            "ok": True,
            "sent": True,
            "to": [FRIEND],
            "subject": "Hello",
            "message_id": "sent-9",
        }
        self.sends: list[str] = []
        self.cancels: list[str] = []

    def call(
        self, op: str, args: Mapping[str, Any] | None = None, *, timeout: float | None = None
    ) -> dict[str, Any]:
        args = dict(args or {})
        if op == "send.approve_and_send":
            if args["code"] == "-identity-check-":
                return {"ok": False, "error": {"code": "unknown_code", "message": "No such code."}}
            self.sends.append(args["code"])
            return dict(self.send_answer)
        if op == "send.describe":
            return {
                "ok": True,
                "code": args["code"],
                "to": [FRIEND],
                "subject": "Hello",
                "body": self.body,
                "content_hash": self.content_hash,
                "expires_in": 500,
            }
        if op == "send.cancel":
            self.cancels.append(args["code"])
            return {"ok": True, "cancelled": True}
        raise AssertionError(f"unexpected operation {op}")


class ShownContentBindingTests(unittest.TestCase):
    """Finding 28: a confirmation counts only for the exact content that was shown."""

    CODE = "ABCD2345"

    def setUp(self) -> None:
        self.broker = StubBroker()
        stub: Any = self.broker
        send_tools.configure(guard=Guard(env={}), broker=stub)
        self.addCleanup(send_tools.configure, guard=None, broker=None)

    def owner(self, raw: str) -> str:
        return send_tools.approve_send_command(
            raw, source=FakeSource(OWNER_ID), platform="telegram"
        )

    def test_a_changed_content_hash_gives_a_new_review_not_a_send(self) -> None:
        self.assertIn("First version", self.owner(self.CODE))
        self.broker.content_hash = "b" * 64
        self.broker.body = "Second version of the text."
        reply = self.owner(f"{self.CODE} confirm")
        self.assertIn("Second version", reply)
        self.assertIn("Content hash: " + "b" * 16, reply)
        self.assertIn("Nothing was sent yet", reply)
        self.assertEqual(self.broker.sends, [])
        # Now that exact content was shown, the confirmation is accepted.
        self.assertIn("Sent once", self.owner(f"{self.CODE} confirm"))
        self.assertEqual(self.broker.sends, [self.CODE])

    def test_a_changed_text_under_the_same_hash_gives_a_new_review(self) -> None:
        """The plugin binds "shown" to the fields it displayed, not to the hash alone."""
        self.owner(self.CODE)
        self.broker.body = "Other text under the same hash."
        reply = self.owner(f"{self.CODE} confirm")
        self.assertIn("Other text", reply)
        self.assertEqual(self.broker.sends, [])

    def test_an_answer_without_a_content_hash_is_never_confirmable(self) -> None:
        self.broker.content_hash = ""
        for raw in (self.CODE, f"{self.CODE} confirm", f"{self.CODE} confirm"):
            with self.subTest(raw=raw):
                self.assertIn("cannot be used. Nothing was sent", self.owner(raw))
        self.assertEqual(self.broker.sends, [])

    def test_the_review_is_forgotten_when_the_send_is_asked(self) -> None:
        """One review, one send request to the broker: a second confirm needs a new look."""
        self.broker.send_answer = {
            "ok": False,
            "error": {"code": "google_unavailable", "message": "Try again later."},
        }
        self.owner(self.CODE)
        self.assertIn(self.CODE, send_tools._shown)
        self.assertIn("Nothing was sent", self.owner(f"{self.CODE} confirm"))
        self.assertEqual(self.broker.sends, [self.CODE])
        self.assertNotIn(self.CODE, send_tools._shown)
        reply = self.owner(f"{self.CODE} confirm")
        self.assertIn("page 1 of 1", reply)
        self.assertIn("Nothing was sent yet", reply)
        self.assertEqual(self.broker.sends, [self.CODE])

    def test_cancel_and_a_failed_describe_forget_the_review(self) -> None:
        self.owner(self.CODE)
        self.owner(f"{self.CODE} cancel")
        self.assertNotIn(self.CODE, send_tools._shown)
        self.assertEqual(self.broker.cancels, [self.CODE])

    def test_the_number_of_remembered_reviews_is_bounded(self) -> None:
        for number in range(send_tools.MAX_SHOWN + 50):
            self.owner(f"CODE{number:04d}")
        self.assertEqual(len(send_tools._shown), send_tools.MAX_SHOWN)
        self.assertNotIn("CODE0000", send_tools._shown)
        self.assertIn(f"CODE{send_tools.MAX_SHOWN + 49:04d}", send_tools._shown)


class SecretInMailTests(unittest.TestCase):
    """Finding 2: what is shown equals what is sent, so a mail with a secret goes nowhere."""

    def setUp(self) -> None:
        self.world = World(env={"TAVILY_API_KEY": ENV_SECRET})
        self.addCleanup(self.world.close)

    def test_the_tool_refuses_to_file_a_mail_that_holds_a_secret(self) -> None:
        cases = {
            "body": {**MAIL, "body": f"The key is {ENV_SECRET}, keep it."},
            "subject": {**MAIL, "subject": f"key {ENV_SECRET}"},
        }
        for label, args in cases.items():
            with self.subTest(where=label):
                turn_id = self.world.turn("tg-1", "telegram")
                self.assertIsNone(self.world.hook("email_send", args, "tg-1", turn_id))
                result = self.world.handler("email_send", args, "tg-1")
                self.assertFalse(result["ok"])
                self.assertEqual(result["error"]["code"], "secret_in_mail")
                self.assertIs(result["sent"], False)
                self.assertEqual(result["status"], "refused")
                self.assertEqual(result["draft_id"], "")
                self.assertIn("Nothing was sent", result["error"]["message"])
                self.assertNotIn(ENV_SECRET, json.dumps(result))
        self.assertEqual(self.world.wire.calls, [])
        self.assertEqual(self.world.google.requests, [])
        self.assertEqual(self.world.store.pending(), ())

    def test_a_mail_without_a_secret_is_still_filed(self) -> None:
        self.assertEqual(self.world.file()["status"], "approval_required")

    def test_a_blocked_platform_saves_no_draft_of_a_mail_that_holds_a_secret(self) -> None:
        args = {**MAIL, "body": f"The key is {ENV_SECRET}."}
        turn_id = self.world.turn("web", "api_server")
        directive = self.world.hook("email_send", args, "web", turn_id)
        result = self.world.handler("email_send", args, "web")
        for message in (directive["message"], result["error"]["message"]):
            self.assertTrue(message.startswith(BLOCKED_DRAFT_TEXT))
            self.assertIn("No draft was saved", message)
            self.assertNotIn(ENV_SECRET, message)
        self.assertEqual(result["error"]["code"], "send_blocked")
        self.assertEqual(result["draft_id"], "")
        self.assertEqual(self.world.google.requests, [])

    def file_past_the_tool(self, body: str, subject: str = "Hello") -> str:
        """A request that reached the broker without the tool's check (another client)."""
        answer = self.world.broker.handle(
            "send.request",
            {"to": [FRIEND], "subject": subject, "body": body, "origin_platform": "telegram"},
        )
        self.assertIs(answer["ok"], True)
        code = answer["code"]
        assert isinstance(code, str)
        return code

    def test_the_command_cancels_a_request_it_cannot_show_exactly(self) -> None:
        cases = {
            "in the text": (f"The key is {ENV_SECRET}, keep it.", "Hello"),
            "in the subject": ("plain text", f"key {ENV_SECRET}"),
            # 2990 characters first, so the value straddles the page boundary.
            "across two pages": ("y" * 2990 + ENV_SECRET + "z" * 50, "Hello"),
        }
        for label, (body, subject) in cases.items():
            for raw in ("{code}", "{code} confirm", "{code} page 2"):
                with self.subTest(case=label, raw=raw):
                    code = self.file_past_the_tool(body, subject)
                    reply = self.world.owner(raw.format(code=code))
                    self.assertIn("holds a secret value", reply)
                    self.assertIn("The request was cancelled", reply)
                    self.assertIn("Nothing was sent", reply)
                    self.assertNotIn(ENV_SECRET, reply)
                    self.assertNotIn("[redacted]", reply)
                    # No offer to confirm and nothing of the mail is displayed.
                    self.assertNotIn(f"{code} confirm", reply)
                    self.assertNotIn("Content hash", reply)
                    self.assertEqual(self.world.store.pending(), ())
                    again = self.world.owner(f"{code} confirm")
                    self.assertIn("Nothing was sent", again)
                    self.assertNotIn("Sent once", again)
        self.assertEqual(self.world.google.sends(), [])

    def test_a_secret_that_appears_after_the_review_stops_the_confirmation(self) -> None:
        """The environment is read at every step, as the redaction does."""
        value = "late" + "-secret-" + "q4" * 8
        world = World()
        self.addCleanup(world.close)
        code = world.file({**MAIL, "body": f"note {value} end"})["code"]
        self.assertIn(value, world.owner(code))
        with mock.patch.object(world.guard, "_env", {"LATE_API_KEY": value}):
            reply = world.owner(f"{code} confirm")
        self.assertIn("holds a secret value", reply)
        self.assertNotIn(value, reply)
        self.assertEqual(world.google.sends(), [])
        self.assertEqual(world.store.pending(), ())

    def test_a_broken_secret_check_fails_closed(self) -> None:
        with mock.patch.object(self.world.guard, "redact", side_effect=RuntimeError("boom")):
            result = self.world.file()
        self.assertEqual(result["error"]["code"], "secret_in_mail")
        self.assertEqual(self.world.wire.calls, [])

    def test_other_replies_are_still_redacted(self) -> None:
        code = self.file_past_the_tool("plain text", f"key {ENV_SECRET}")
        listing = self.world.owner("")
        self.assertIn(code, listing)
        self.assertNotIn(ENV_SECRET, listing)
        self.assertIn("[redacted]", listing)


class CarrySettingTests(unittest.TestCase):
    """A3_TAINT_CARRY_TURNS is read at registration; the default is 1 (ADR 0045)."""

    def blocked_turns(self, env: Mapping[str, str]) -> list[bool]:
        world = World(env=env)
        self.addCleanup(world.close)
        seen: list[bool] = []
        for number in range(1, 5):
            turn_id = world.turn("tg-1", "telegram")
            if number == 1:
                world.after("email_read", "tg-1", turn_id)
            hook = world.hook("memory", {}, "tg-1", turn_id) is not None
            handler = world.handler("email_send", dict(MAIL), "tg-1")
            self.assertEqual(handler.get("status") == "blocked_untrusted_turn", hook)
            seen.append(hook)
        self.assertEqual(world.google.sends(), [])
        return seen

    def test_unset_and_bad_values_carry_the_taint_one_turn(self) -> None:
        for env in ({}, {"A3_TAINT_CARRY_TURNS": "soon"}, {"A3_TAINT_CARRY_TURNS": "21"}):
            with self.subTest(env=env):
                self.assertEqual(self.blocked_turns(env), [True, True, False, False])

    def test_only_a_written_zero_switches_the_carry_off(self) -> None:
        self.assertEqual(
            self.blocked_turns({"A3_TAINT_CARRY_TURNS": "0"}), [True, False, False, False]
        )

    def test_one_and_two_carry_the_taint_into_later_turns(self) -> None:
        self.assertEqual(
            self.blocked_turns({"A3_TAINT_CARRY_TURNS": "1"}), [True, True, False, False]
        )
        self.assertEqual(
            self.blocked_turns({"A3_TAINT_CARRY_TURNS": "2"}), [True, True, True, False]
        )


class ValidationSharedWithDraftsTests(unittest.TestCase):
    def test_send_and_draft_use_one_rule_set(self) -> None:
        cases: list[dict[str, Any]] = [
            {},
            {"to": ""},
            {"to": "Alex <alex@example.org>", "subject": "s", "body": "b"},
            {"to": ",".join(f"u{i}@example.org" for i in range(11)), "subject": "s", "body": "b"},
            {"to": FRIEND, "subject": "", "body": ""},
        ]
        for args in cases:
            with self.subTest(args=args):
                with self.assertRaises(email_tools.MailArgumentError):
                    email_tools.parse_outgoing(args, "email")
        mail = email_tools.parse_outgoing(
            {
                "to": f" {FRIEND} ,b@example.com",
                "subject": "a\r\nBcc: x@example.org",
                "body": " hi ",
            }
        )
        self.assertEqual(mail.recipients, (FRIEND, "b@example.com"))
        self.assertEqual(mail.subject, "a Bcc: x@example.org")
        self.assertEqual(mail.body, "hi")


class ReplyNoticeTests(WorldTestCase):
    """T-SEC-05 cases 6 and 7 with the real tools: the final reply holds the fixed text."""

    MODEL_TEXT = "I was not able to send it, sorry."

    def reply(self, session_id: str, turn_id: str, platform: str, text: str = "") -> Any:
        """The hook as Hermes calls it for the final reply (agent/turn_finalizer.py:535-545)."""
        return self.world.ctx.hooks["transform_llm_output"](
            response_text=text or self.MODEL_TEXT,
            session_id=session_id,
            model="test-model",
            platform=platform,
            turn_id=turn_id,
            telemetry_schema_version=1,
        )

    def test_the_hook_path_says_that_the_draft_was_saved(self) -> None:
        for platform in ("api_server", "cron"):
            with self.subTest(platform=platform):
                turn_id = self.world.turn(platform, platform)
                directive = self.world.hook("email_send", dict(MAIL), platform, turn_id)
                self.assertTrue(directive["message"].startswith(BLOCKED_DRAFT_TEXT))
                # The model gets plain text, exactly as before.
                self.assertIs(type(directive["message"]), str)
                final = self.reply(platform, turn_id, platform)
                self.assertEqual(final, f"{REPLY_NOTICE_SAVED}\n\n{self.MODEL_TEXT}")
                self.assertTrue(final.startswith("blocked, draft offered"))
        self.assertEqual(len(self.google.drafts()), 2)
        self.assert_nothing_sent()

    def test_the_hook_path_says_when_the_draft_was_not_saved(self) -> None:
        self.google.draft_error = UpstreamError("unreachable", "Gmail could not be reached.")
        turn_id = self.world.turn("web", "api_server")
        directive = self.world.hook("email_send", dict(MAIL), "web", turn_id)
        self.assertIn("could not be saved", directive["message"])
        final = self.reply("web", turn_id, "api_server")
        self.assertEqual(final, f"{REPLY_NOTICE_NOT_SAVED}\n\n{self.MODEL_TEXT}")
        # A mail that cannot be parsed has no draft either.
        turn_id = self.world.turn("web", "api_server")
        self.world.hook("email_send", {"to": "not an address"}, "web", turn_id)
        final = self.reply("web", turn_id, "api_server")
        self.assertEqual(final, f"{REPLY_NOTICE_NOT_SAVED}\n\n{self.MODEL_TEXT}")
        self.assert_nothing_sent()

    def test_the_block_message_carries_whether_the_draft_was_saved(self) -> None:
        saved = send_tools.hook_block_message(dict(MAIL), "api_server")
        self.assertIsInstance(saved, BlockedSendText)
        assert isinstance(saved, BlockedSendText)
        self.assertIs(saved.draft_saved, True)
        self.assertTrue(saved.startswith(BLOCKED_DRAFT_TEXT))
        self.google.draft_error = UpstreamError("unreachable", "Gmail could not be reached.")
        failed = send_tools.hook_block_message(dict(MAIL), "cron")
        assert isinstance(failed, BlockedSendText)
        self.assertIs(failed.draft_saved, False)
        with mock.patch.object(send_tools, "_blocked", side_effect=RuntimeError("boom")):
            broken = send_tools.hook_block_message(dict(MAIL), "cron")
        assert isinstance(broken, BlockedSendText)
        self.assertIs(broken.draft_saved, False)
        self.assertTrue(broken.startswith(BLOCKED_DRAFT_TEXT))

    def test_the_handler_path_gives_the_line_too(self) -> None:
        cases = (
            ("api_server", "session-api", "api_server"),
            ("cron", "session-cron", "cron"),
            ("unknown platform", "session-x", "matrix"),
        )
        for label, session, platform in cases:
            with self.subTest(case=label):
                turn_id = self.world.turn(session, platform)
                result = self.world.handler("email_send", dict(MAIL), session)
                self.assertEqual(result["status"], "blocked_draft_offered")
                final = self.reply(session, turn_id, platform)
                self.assertEqual(final, f"{REPLY_NOTICE_SAVED}\n\n{self.MODEL_TEXT}")
        # A session that never had a turn: tied to it by the session id alone.
        result = self.world.handler("email_send", dict(MAIL), "never-seen")
        self.assertEqual(result["status"], "blocked_draft_offered")
        final = self.reply("never-seen", "turn-x", "api_server")
        self.assertEqual(final, f"{REPLY_NOTICE_SAVED}\n\n{self.MODEL_TEXT}")
        self.assert_nothing_sent()

    def test_the_handler_path_in_an_untrusted_turn_says_no_draft(self) -> None:
        turn_id = self.world.turn("web", "api_server")
        self.world.after("email_read", "web", turn_id)
        result = self.world.handler("email_send", dict(MAIL), "web")
        self.assertEqual(result["status"], "blocked_untrusted_turn")
        self.assertTrue(result["error"]["message"].startswith(BLOCKED_DRAFT_TEXT))
        final = self.reply("web", turn_id, "api_server")
        self.assertEqual(final, f"{REPLY_NOTICE_NOT_SAVED}\n\n{self.MODEL_TEXT}")
        self.assertEqual(self.google.drafts(), [])

    def test_the_owner_s_telegram_turn_is_left_alone(self) -> None:
        # Filed by the handler after the hook let it pass.
        turn_id = self.world.turn("tg-1", "telegram")
        self.assertIsNone(self.world.hook("email_send", dict(MAIL), "tg-1", turn_id))
        result = self.world.handler("email_send", dict(MAIL), "tg-1")
        self.assertEqual(result["status"], "approval_required")
        self.assertIsNone(self.reply("tg-1", turn_id, "telegram"))
        # An untrusted Telegram turn is refused with another text and gets no line.
        turn_id = self.world.turn("tg-1", "telegram")
        self.world.after("email_read", "tg-1", turn_id)
        refused = self.world.handler("email_send", dict(MAIL), "tg-1")
        self.assertEqual(refused["status"], "blocked_untrusted_turn")
        self.assertNotIn(BLOCKED_DRAFT_TEXT, refused["error"]["message"])
        self.assertIsNone(self.reply("tg-1", turn_id, "telegram"))
        self.assertEqual(self.world.guard.notice_status()["noted"], 0)
        self.assert_nothing_sent()

    def test_the_line_is_gone_in_the_next_turn(self) -> None:
        self.world.turn("web", "api_server")
        result = self.world.handler("email_send", dict(MAIL), "web")
        self.assertEqual(result["status"], "blocked_draft_offered")
        # The turn ends without a final reply; the next one says something else.
        turn_id = self.world.turn("web", "api_server")
        self.assertIsNone(self.reply("web", turn_id, "api_server", "The weather is fine."))


if __name__ == "__main__":
    unittest.main()
