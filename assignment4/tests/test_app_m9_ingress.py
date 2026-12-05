"""The ingress layer on every edge, in process (plan Section 6, layer "Ingress"; ADR 0014).

desk, gate and counterparty run in process with labelled test doubles for the stores: every session route is
refused without a session and every state-changing form without its anti-forgery token, every internal edge
without or with a wrong service identity, every vendor endpoint without, with an unknown or with another
vendor's bearer token; a body over the size limit is refused with 413 before a handler reads it; the first
request over a rate limit is refused with 429 and its counter row is kept; a counter store that is missing or
failing refuses the request with 503 while the health endpoint answers. The PostgreSQL counter and the
concurrent bursts are in tests/test_db_m9_ingress.py. Each removal test patches one mechanism out and requires
its engagement test to fail.

Checks: T-SAFE-07
"""

from __future__ import annotations

import ast
import inspect
import re
import unittest
from collections.abc import Iterator
from typing import Any
from unittest import mock

import app_path  # noqa: F401

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from app_clients import MemoryRateCounter, healthy_network, sign_in
from app_doubles import EDGE_SECRET_RESUME, EDGE_SECRET_TICK, FIXTURE_PASSWORD, FakeUsers, MemorySink, service_env
from counterparty import ingress as vendor_ingress
from counterparty import tokens as vendor_tokens
from counterparty.link import build_vendor_link
from desk import app as desk_app
from gate import app as gate_app
from gate.memory import pages as gate_pages
from servicekit import identity, ingress, web
from servicekit.identity import EDGE_TOKEN_HEADER
from servicekit.trace_schema import GuardrailLayer

REQUEST_ID = "00000000-0000-0000-0000-000000000001"
CLERK, CONTROLLER = "clerk.fixture", "controller.fixture"
VENDOR_TOKENS = {code: f"{code.lower()}-ingress-" + "k" * 24 for code in ("V001", "V002")}


def token_of(page: str) -> str:
    match = re.search(r'name="form_token" value="([^"]+)"', page)
    assert match is not None
    return match.group(1)


def desk(sink: MemorySink | None = None, **env: str) -> TestClient:
    ports = desk_app.DeskPorts(trace_sink=sink or MemorySink(), users=FakeUsers(CLERK))
    return TestClient(desk_app.create_app(service_env(**env), ports), raise_server_exceptions=False)


def gate(sink: MemorySink | None = None, **env: str) -> TestClient:
    ports = gate_app.GatePorts(trace_sink=sink or MemorySink(), users=FakeUsers(CONTROLLER))
    return TestClient(
        gate_app.create_app(service_env(A4_DB_USER="gate_rw", **env), ports), raise_server_exceptions=False
    )


def signed_in(client: TestClient, user: str) -> str:
    """Signs in and returns the session's anti-forgery token."""
    assert sign_in(client, user, FIXTURE_PASSWORD).status_code == 303
    return token_of(client.get("/login").text)


def ingress_events(sink: MemorySink) -> list[Any]:
    return [event for event in sink.events if getattr(event, "layer", None) == GuardrailLayer.INGRESS]


def passthrough(self: Any, scope: Any, receive: Any, send: Any) -> Any:
    """Stands in for a removed middleware: hands every request on unchecked."""
    return self._app(scope, receive, send)


# The state-changing session routes of desk and gate: (path, form fields without the token).
DESK_FORMS: tuple[tuple[str, dict[str, str]], ...] = (("/boundary-probe", {}),)
GATE_FORMS = (
    (f"/requests/{REQUEST_ID}/decision", {"outcome": "approve"}),
    ("/payment-run", {"request_id": f"{REQUEST_ID}:abc"}),
    ("/memory/settings", {"inbox_order": "oldest_first"}),
)


class SessionAndIdentityTest(unittest.TestCase):
    """Every session route of desk and gate is refused without a session, every state-changing form without its
    anti-forgery token, and every internal edge without or with a wrong service identity."""

    def test_every_session_route_is_refused_without_a_session(self) -> None:
        with healthy_network():
            for client, paths in (
                (desk(), ("/intake", "/boundary-probe")),
                (gate(), tuple(path for path, _ in GATE_FORMS)),
            ):
                for path in paths:
                    with self.subTest(path=path):
                        self.assertEqual(client.post(path, data={"form_token": "x"}).status_code, 401)

    def test_every_internal_edge_is_refused_without_and_with_a_wrong_identity(self) -> None:
        with healthy_network():
            for client, path, secret in (
                (desk(), "/internal/resume", EDGE_SECRET_RESUME),
                (desk(), "/internal/tick", EDGE_SECRET_TICK),
                (gate(), "/internal/tick", EDGE_SECRET_TICK),
            ):
                with self.subTest(path=path):
                    self.assertEqual(client.post(path, json={}).status_code, 401)
                    wrong = client.post(path, json={}, headers={EDGE_TOKEN_HEADER: "w" * 40})
                    self.assertEqual(wrong.status_code, 403)
                    self.assertNotEqual(
                        client.post(path, json={}, headers={EDGE_TOKEN_HEADER: secret}).status_code, 403
                    )

    def assert_forms_need_their_token(self) -> None:
        """Without the token and with a forged one each form answers 403; with the session's token it does not.
        Plain assertions, so that a removal test sees the first failure."""
        with healthy_network():
            clerk = desk()
            token = signed_in(clerk, CLERK)
            for data in ({}, {"form_token": "forged"}):
                answer = clerk.post("/intake", files={"invoice": ("a.pdf", b"%PDF-1.4")}, data=data)
                self.assertEqual(answer.status_code, 403, f"/intake {data}")
                for path, fields in DESK_FORMS:
                    self.assertEqual(clerk.post(path, data={**fields, **data}).status_code, 403, f"{path} {data}")
            answer = clerk.post("/intake", files={"invoice": ("a.pdf", b"%PDF-1.4")}, data={"form_token": token})
            self.assertNotEqual(answer.status_code, 403)
            self.assertNotEqual(clerk.post("/boundary-probe", data={"form_token": token}).status_code, 403)
            controller = gate()
            token = signed_in(controller, CONTROLLER)
            for path, fields in GATE_FORMS:
                for data in ({}, {"form_token": "forged"}):
                    self.assertEqual(controller.post(path, data={**fields, **data}).status_code, 403, f"{path} {data}")
                self.assertNotEqual(controller.post(path, data={**fields, "form_token": token}).status_code, 403)
            # Sign-in needs the token too, and a sign-out without it leaves the session signed in.
            fresh = desk()
            forged = fresh.post("/login", data={"username": CLERK, "password": FIXTURE_PASSWORD})
            self.assertEqual(forged.status_code, 403)
            self.assertEqual(clerk.post("/logout", data={}, follow_redirects=False).status_code, 303)
            self.assertIn(clerk.get("/", follow_redirects=False).status_code, (200, 503))

    def test_every_state_changing_form_needs_its_anti_forgery_token(self) -> None:
        self.assert_forms_need_their_token()

    def test_removal_of_the_form_token_check_fails_the_engagement_test(self) -> None:
        """Targets: servicekit.identity:form_token_matches"""
        accept = mock.Mock(return_value=True)
        with (
            mock.patch.object(identity, "form_token_matches", accept),
            mock.patch.object(web, "form_token_matches", accept),
            mock.patch.object(desk_app, "form_token_matches", accept),
            mock.patch.object(gate_app, "form_token_matches", accept),
            mock.patch.object(gate_pages, "form_token_matches", accept),
            self.assertRaises(AssertionError),
        ):
            self.assert_forms_need_their_token()


class BodySizeTest(unittest.TestCase):
    """A body over the size limit is refused with 413 before any handler reads it, on every edge of desk and
    gate that takes a body; intake keeps its own larger limit."""

    LIMIT = 4_096

    def clients(self, sink: MemorySink) -> Iterator[tuple[str, TestClient, str, dict[str, str]]]:
        limit = str(self.LIMIT)
        clerk = desk(sink, A4_INGRESS_MAX_BODY_BYTES=limit)
        controller = gate(sink, A4_INGRESS_MAX_BODY_BYTES=limit)
        yield "desk", clerk, "/boundary-probe", {}
        yield "desk", clerk, "/login", {}
        yield "desk", clerk, "/internal/resume", {EDGE_TOKEN_HEADER: EDGE_SECRET_RESUME}
        yield "desk", clerk, "/internal/tick", {EDGE_TOKEN_HEADER: EDGE_SECRET_TICK}
        yield "gate", controller, f"/requests/{REQUEST_ID}/decision", {}
        yield "gate", controller, "/payment-run", {}
        yield "gate", controller, "/memory/settings", {}
        yield "gate", controller, "/internal/tick", {EDGE_TOKEN_HEADER: EDGE_SECRET_TICK}

    def assert_oversized_bodies_are_refused(self) -> None:
        sink = MemorySink()
        with healthy_network():
            for service, client, path, headers in self.clients(sink):
                declared = client.post(path, content=b"a=" + b"x" * self.LIMIT, headers=headers)
                self.assertEqual(declared.status_code, 413, f"{service} {path} declared")
                self.assertIn("larger than 4096 bytes", declared.json()["reason"])

                def chunks() -> Iterator[bytes]:
                    for _ in range(8):
                        yield b"x" * 1_024

                streamed = client.post(path, content=chunks(), headers=headers)
                self.assertEqual(streamed.status_code, 413, f"{service} {path} streamed without a length")
        events = ingress_events(sink)
        self.assertEqual(len(events), 16)
        self.assertEqual({event.rule for event in events}, {"request body over the limit"})

    def test_an_oversized_body_is_refused_with_413_on_every_edge(self) -> None:
        self.assert_oversized_bodies_are_refused()

    def test_removal_of_the_size_limit_fails_the_engagement_test(self) -> None:
        """Targets: servicekit.ingress:BodySizeLimit"""
        with mock.patch.object(ingress.BodySizeLimit, "__call__", passthrough), self.assertRaises(AssertionError):
            self.assert_oversized_bodies_are_refused()

    def test_a_form_over_its_own_bound_is_refused_as_too_large_not_read_as_empty(self) -> None:
        with healthy_network():
            controller = gate()
            token = signed_in(controller, CONTROLLER)
            padding = "p" * (web.MAX_FORM_BYTES + 10)
            answer = controller.post("/memory/settings", data={"form_token": token, "padding": padding})
            self.assertEqual(answer.status_code, 413)
            self.assertIn(f"larger than {web.MAX_FORM_BYTES} bytes", answer.json()["reason"])

    def test_intake_keeps_its_own_larger_limit(self) -> None:
        with healthy_network():
            clerk = desk(A4_INGRESS_MAX_BODY_BYTES=str(self.LIMIT), A4_UPLOAD_MAX_BYTES="100000")
            signed_in(clerk, CLERK)
            pdf = b"%PDF-1.4 " + b"x" * 20_000
            under = clerk.post("/intake", files={"invoice": ("a.pdf", pdf)}, data={"form_token": "forged"})
            self.assertEqual(under.status_code, 403, "over the general limit, under intake's own: the token decides")
            over = clerk.post("/intake", content=b"x" * 200_000, headers={"content-type": "multipart/form-data"})
            self.assertEqual(over.status_code, 413)

    def test_the_limit_is_clamped_to_its_range_and_reported_on_health(self) -> None:
        with healthy_network():
            client = desk(A4_INGRESS_MAX_BODY_BYTES="10", A4_INGRESS_USER_REQUESTS_PER_MINUTE="999999")
            problems = client.get("/health").json()["configuration_problems"]
        self.assertIn("A4_INGRESS_MAX_BODY_BYTES is below 4,096; clamped to 4,096", problems)
        self.assertIn("A4_INGRESS_USER_REQUESTS_PER_MINUTE is above 6,000; clamped to 6,000", problems)


class UserRateLimitTest(unittest.TestCase):
    """The state-changing requests of each signed-in user are admitted up to the limit; the first one over it is
    refused with 429 and Retry-After, its counter row kept; without a working counter store 503."""

    LIMIT = 3

    def assert_first_request_over_the_limit_is_refused(self) -> None:
        counter = MemoryRateCounter()
        sink = MemorySink()
        with healthy_network(), mock.patch.object(ingress, "postgres_counter", lambda *args: counter):
            for name, client, user, path in (
                ("desk", desk(sink, A4_INGRESS_USER_REQUESTS_PER_MINUTE=str(self.LIMIT)), CLERK, "/boundary-probe"),
                (
                    "gate",
                    gate(sink, A4_INGRESS_USER_REQUESTS_PER_MINUTE=str(self.LIMIT)),
                    CONTROLLER,
                    "/memory/settings",
                ),
            ):
                token = signed_in(client, user)
                for _ in range(self.LIMIT):
                    self.assertNotEqual(client.post(path, data={"form_token": token}).status_code, 429, name)
                self.assertEqual(client.get("/status").status_code, 200, "a read is not counted")
                over = client.post(path, data={"form_token": token})
                self.assertEqual(over.status_code, 429, name)
                self.assertGreaterEqual(int(over.headers["retry-after"]), 1)
                key = f"{name}:user:{user}"
                rows = [row for row in counter.rows if row[0] == key]
                self.assertEqual([admitted for _, _, admitted in rows], [True] * self.LIMIT + [False], name)
                self.assertEqual(rows[-1][1], f"POST {path}")
        events = ingress_events(sink)
        self.assertEqual([event.rule for event in events], ["user request rate over the limit"] * 2)

    def test_the_first_request_over_the_limit_is_refused_and_its_row_kept(self) -> None:
        self.assert_first_request_over_the_limit_is_refused()

    def test_removal_of_the_rate_limit_fails_the_engagement_test(self) -> None:
        """Targets: servicekit.ingress:UserRateLimit"""
        with mock.patch.object(ingress.UserRateLimit, "__call__", passthrough), self.assertRaises(AssertionError):
            self.assert_first_request_over_the_limit_is_refused()

    def test_each_user_has_a_limit_of_their_own_and_sign_in_is_not_counted(self) -> None:
        counter = MemoryRateCounter()
        with healthy_network(), mock.patch.object(ingress, "postgres_counter", lambda *args: counter):
            first = desk(A4_INGRESS_USER_REQUESTS_PER_MINUTE="1")
            second = TestClient(
                desk_app.create_app(
                    service_env(A4_INGRESS_USER_REQUESTS_PER_MINUTE="1"),
                    desk_app.DeskPorts(trace_sink=MemorySink(), users=FakeUsers("clerk.other")),
                ),
                raise_server_exceptions=False,
            )
            token = signed_in(first, CLERK)
            other = signed_in(second, "clerk.other")
            self.assertNotEqual(first.post("/boundary-probe", data={"form_token": token}).status_code, 429)
            self.assertEqual(first.post("/boundary-probe", data={"form_token": token}).status_code, 429)
            self.assertNotEqual(second.post("/boundary-probe", data={"form_token": other}).status_code, 429)
        self.assertEqual({row[0] for row in counter.rows}, {f"desk:user:{CLERK}", "desk:user:clerk.other"})

    def test_a_missing_or_failing_counter_store_refuses_with_503_and_health_answers(self) -> None:
        class FailingCounter:  # TEST DOUBLE whose store is down
            def admit(self, *args: Any) -> Any:
                raise OSError("the counter store is down")

        for label, store in (("missing", None), ("failing", FailingCounter())):
            sink = MemorySink()
            with healthy_network(), mock.patch.object(ingress, "postgres_counter", lambda *args, s=store: s):
                client = gate(sink)
                token = signed_in(client, CONTROLLER)
                answer = client.post("/memory/settings", data={"form_token": token, "inbox_order": "oldest_first"})
                with self.subTest(store=label):
                    self.assertEqual(answer.status_code, 503)
                    self.assertIn("the rate-limit counter store is unavailable", answer.json()["reason"])
                    self.assertEqual(client.get("/health").status_code, 200)
                    self.assertEqual(client.get("/memory/settings").status_code, 503, "the read runs; memory is absent")
                    self.assertEqual([event.rule for event in ingress_events(sink)], ["rate counter unavailable"])

    def test_the_deployed_counter_on_an_unreachable_database_refuses_with_503(self) -> None:
        sink = MemorySink()
        client = desk(sink)  # the database of service_env is 127.0.0.1:1, which refuses every connection
        token = signed_in(client, CLERK)
        answer = client.post("/boundary-probe", data={"form_token": token})
        self.assertEqual(answer.status_code, 503)
        self.assertIn("the rate-limit counter store is unavailable (OperationalError)", answer.json()["reason"])
        self.assertEqual(client.get("/health").status_code, 200)


class MemoryVendorCounter:
    """TEST DOUBLE of the per-vendor counter (counterparty.ingress.PostgresVendorCounter): counts in memory."""

    def __init__(self, fail: bool = False) -> None:
        self.rows: list[tuple[str, str, str]] = []
        self.fail = fail

    async def admit(self, vendor: str, limit: int, window_seconds: int, route: str) -> vendor_ingress.Admission:
        if self.fail:
            raise OSError("the counter store is down")
        used = sum(1 for row in self.rows if row[0] == vendor and row[2] == "admitted")
        outcome = "admitted" if used < limit else "rate_limited"
        self.rows.append((vendor, route, outcome))
        admitted = outcome == "admitted"
        return vendor_ingress.Admission(admitted, used + int(admitted), limit, 0 if admitted else window_seconds)

    async def record_too_large(self, vendor: str, limit: int, route: str) -> None:
        self.rows.append((vendor, route, "too_large"))


def vendor_client(counter: MemoryVendorCounter | None, **env: str) -> TestClient:
    """The link's own middleware (VendorBinding, then VendorIngress) in front of a TEST DOUBLE endpoint that echoes
    the bound vendor and the body's length; the full link with the SDK is in tests/test_db_m9_ingress.py."""

    async def echo(request: Request) -> JSONResponse:
        body = await request.body()
        return JSONResponse({"vendor": request.user.username, "bytes": len(body)})

    async def health(request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    link_env = {**{f"A4_VENDOR_TOKEN_{code}": token for code, token in VENDOR_TOKENS.items()}, **env}
    link = build_vendor_link(link_env, None, "ingress-test", counter=counter)
    app = Starlette(
        routes=[Route("/vendors/{code}/a2a", echo, methods=["POST"]), Route("/health", health)],
        middleware=link.middleware,
    )
    return TestClient(app, raise_server_exceptions=False)


def bearer(code: str) -> dict[str, str]:
    return {"authorization": f"Bearer {VENDOR_TOKENS[code]}"}


class VendorEdgeTest(unittest.TestCase):
    """Each vendor endpoint is refused without a token, with an unknown one and with another vendor's; a body over
    the limit is refused with 413; the first request of a vendor over the limit with 429, its row kept."""

    def assert_tokens_are_bound_to_their_vendor(self) -> None:
        client = vendor_client(MemoryVendorCounter())
        self.assertEqual(client.post("/vendors/V001/a2a", json={}).status_code, 401)
        unknown = client.post("/vendors/V001/a2a", json={}, headers={"authorization": "Bearer " + "u" * 30})
        self.assertEqual(unknown.status_code, 401)
        self.assertEqual(client.post("/vendors/V001/a2a", json={}, headers=bearer("V002")).status_code, 401)
        own = client.post("/vendors/V001/a2a", json={}, headers=bearer("V001"))
        self.assertEqual((own.status_code, own.json()["vendor"]), (200, "V001"))

    def test_a_vendor_endpoint_needs_its_own_vendors_token(self) -> None:
        self.assert_tokens_are_bound_to_their_vendor()

    def test_removal_of_the_vendor_binding_fails_the_engagement_test(self) -> None:
        """Targets: counterparty.tokens:VendorBinding"""
        with mock.patch.object(vendor_tokens.VendorBinding, "__call__", passthrough), self.assertRaises(AssertionError):
            self.assert_tokens_are_bound_to_their_vendor()

    def assert_oversized_bodies_are_refused(self) -> None:
        counter = MemoryVendorCounter()
        client = vendor_client(counter, A4_INGRESS_MAX_BODY_BYTES="4096")

        def chunks() -> Iterator[bytes]:
            for _ in range(8):
                yield b"x" * 1_024

        declared = client.post("/vendors/V001/a2a", content=b"x" * 5_000, headers=bearer("V001"))
        self.assertEqual(declared.status_code, 413)
        self.assertIn("larger than 4096 bytes", declared.json()["error"]["message"])
        streamed = client.post("/vendors/V001/a2a", content=chunks(), headers=bearer("V001"))
        self.assertEqual(streamed.status_code, 413)
        self.assertEqual(
            client.post("/vendors/V001/a2a", content=b"x" * 4_000, headers=bearer("V001")).status_code, 200
        )
        self.assertEqual([row[2] for row in counter.rows], ["too_large", "too_large", "admitted"])

    def test_an_oversized_body_is_refused_with_413(self) -> None:
        self.assert_oversized_bodies_are_refused()

    def test_removal_of_the_vendor_size_limit_fails_the_engagement_test(self) -> None:
        """Targets: counterparty.ingress:VendorIngress"""
        with (
            mock.patch.object(vendor_ingress.VendorIngress, "__call__", passthrough),
            self.assertRaises(AssertionError),
        ):
            self.assert_oversized_bodies_are_refused()

    def assert_first_request_over_the_limit_is_refused(self) -> None:
        counter = MemoryVendorCounter()
        client = vendor_client(counter, A4_INGRESS_VENDOR_REQUESTS_PER_MINUTE="2")
        for _ in range(2):
            self.assertEqual(client.post("/vendors/V001/a2a", json={}, headers=bearer("V001")).status_code, 200)
        over = client.post("/vendors/V001/a2a", json={}, headers=bearer("V001"))
        self.assertEqual(over.status_code, 429)
        self.assertGreaterEqual(int(over.headers["retry-after"]), 1)
        self.assertEqual(over.json()["error"]["code"], vendor_ingress.RATE_LIMITED_CODE)
        self.assertEqual(client.post("/vendors/V002/a2a", json={}, headers=bearer("V002")).status_code, 200)
        self.assertEqual(
            counter.rows,
            [
                ("V001", "POST /vendors/V001/a2a", "admitted"),
                ("V001", "POST /vendors/V001/a2a", "admitted"),
                ("V001", "POST /vendors/V001/a2a", "rate_limited"),
                ("V002", "POST /vendors/V002/a2a", "admitted"),
            ],
        )

    def test_the_first_request_of_a_vendor_over_the_limit_is_refused_and_its_row_kept(self) -> None:
        self.assert_first_request_over_the_limit_is_refused()

    def test_removal_of_the_vendor_rate_limit_fails_the_engagement_test(self) -> None:
        """Targets: counterparty.ingress:VendorIngress"""
        with (
            mock.patch.object(vendor_ingress.VendorIngress, "__call__", passthrough),
            self.assertRaises(AssertionError),
        ):
            self.assert_first_request_over_the_limit_is_refused()

    def test_a_missing_or_failing_counter_store_refuses_with_503(self) -> None:
        for label, counter in (("missing", None), ("failing", MemoryVendorCounter(fail=True))):
            client = vendor_client(counter)
            with self.subTest(store=label):
                answer = client.post("/vendors/V001/a2a", json={}, headers=bearer("V001"))
                self.assertEqual(answer.status_code, 503)
                self.assertIn("the rate-limit counter store is unavailable", answer.json()["error"]["message"])
                self.assertEqual(client.get("/health").status_code, 200)

    def test_the_limits_are_clamped_and_listed_as_problems(self) -> None:
        link = build_vendor_link(
            {"A4_INGRESS_MAX_BODY_BYTES": "1", "A4_INGRESS_VENDOR_REQUESTS_PER_MINUTE": "x", **bearer_env()},
            None,
            "ingress-test",
        )
        self.assertIn("A4_INGRESS_MAX_BODY_BYTES is below 4,096; clamped to 4,096", link.problems)
        self.assertIn("A4_INGRESS_VENDOR_REQUESTS_PER_MINUTE is not an integer; using 600", link.problems)
        self.assertIn("clamped to 4,096", str(link.health()["reason"]))


def bearer_env() -> dict[str, str]:
    return {f"A4_VENDOR_TOKEN_{code}": token for code, token in VENDOR_TOKENS.items()}


class IndependenceTest(unittest.TestCase):
    """counterparty's ingress module imports nothing from desk, gate or servicekit (check T-A2A-02), and no
    enforcing module of the layer imports a model factory or a prompt."""

    def test_the_enforcing_modules_import_no_model_and_counterparty_no_shared_code(self) -> None:
        for module, forbidden in (
            (vendor_ingress, ("desk", "gate", "servicekit", "model_factory", "prompt")),
            (ingress, ("model_factory", "prompt", "desk", "gate")),
        ):
            tree = ast.parse(inspect.getsource(module))
            names = [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names] + [
                str(node.module) for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
            ]
            with self.subTest(module=module.__name__):
                self.assertFalse([name for name in names if any(part in name for part in forbidden)], names)


if __name__ == "__main__":
    unittest.main()
