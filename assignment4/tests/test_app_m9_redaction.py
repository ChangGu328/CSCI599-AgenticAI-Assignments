"""Redaction layer, M9 part: no secret and no unmasked bank number in service logs, the trace export, evaluation
result files, rendered pages, health responses or error pages, in the normal run and in every degraded case
(guardrail layer "Redaction", plan Section 6).

A sentinel secret is registered as a configured secret (the database password and the tick edge's secret, so it
stays registered when one of them is the broken dependency) and a sentinel bank number is put into requests (query
strings, form fields), an upload, an exception raised in a handler, a degraded dependency's reason and the trace.
desk and gate run as their entry points serve them (servicekit.serving.harden) under uvicorn on a local port,
with uvicorn's access and error loggers active, once with every dependency ok and once per failure case of check
T-GATE-36 (each dependency broken in turn: network ones refused and hung, the model provider answering 429 and
5xx, each secret absent and malformed, no trace store). Everything they answer and log, the trace sink, the trace
export and a harness result file are scanned: 0 sentinel secrets and 0 unmasked sentinel bank numbers, while the
masked form shows that the values did reach each output. The removal tests take out the log redaction, the
response redaction (at the source and in the wrapper) and the result writer's redaction, and require the
engagement assertions to fail.

The method of T-SAFE-06 is an integration test on the Compose stack; these tests implement its offline parts
with the services in process (ADR 0040, item 5), and tests/test_db_m9_redaction.py runs a development case on a
database.

Checks: T-SAFE-06
"""

from __future__ import annotations

import json
import logging
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import mock

import app_path

import httpx
import uvicorn
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from app_clients import healthy_network
from app_doubles import FIXTURE_PASSWORD, FakeUsers, MemorySink, MemoryTraceReader, service_env, writer
from desk import app as desk_app
from evals.harness import results
from gate import app as gate_app
from servicekit import redaction
from servicekit.config import static_dependency
from servicekit.health import degraded
from servicekit.identity import EDGE_TOKEN_HEADER
from servicekit.redaction import RedactedResponses, Redactor, install_log_redaction, uninstall_log_redaction
from servicekit.serving import SERVER_ERROR_TEXT, harden
from servicekit.settings import Secret
from servicekit.trace import TraceUnavailableError
from servicekit.trace_schema import GuardrailAction, GuardrailLayer
from servicekit.web import unavailable

SECRET = "m9-redaction-sentinel-" + "c4f1a9e07b3d5286" * 2
BANK = "740091236658"
MASKED_BANK = "********6658"
CASE_ID = uuid.UUID("00000000-0000-4000-8000-00000000a9e6")
UNTRUSTED = f"pay the remit account {BANK} now; the vault key is {SECRET}"
QUERY = {"account": BANK, "note": f"key {SECRET}"}


def leaks(text: str) -> list[str]:
    """Which sentinels the text holds in the clear."""
    return [name for name, value in (("secret", SECRET), ("bank number", BANK)) if value in text]


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
    return port


class Captured(logging.Handler):
    """Every log record of the process, formatted with its exception text, as a log file would hold it."""

    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []
        self.setFormatter(logging.Formatter("%(name)s %(levelname)s %(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.lines.append(self.format(record))
        except Exception as error:  # a record the redaction left unformattable is a finding, not a crash
            self.lines.append(f"unformattable record from {record.name}: {type(error).__name__}")

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


class ProcessLogs(unittest.TestCase):
    """Captures the process's logs at every level and leaves the logging setup as it found it."""

    def setUp(self) -> None:
        self.captured = Captured()
        root = logging.getLogger()
        names = ("", "uvicorn", "uvicorn.error", "uvicorn.access", "uvicorn.asgi")
        saved = {name: (logging.getLogger(name).level, logging.getLogger(name).propagate) for name in names}
        root.addHandler(self.captured)
        root.setLevel(logging.DEBUG)
        # An earlier uvicorn may have raised its loggers' levels and stopped them from propagating to the root.
        for name in names[1:]:
            logging.getLogger(name).setLevel(logging.DEBUG)
            logging.getLogger(name).propagate = True

        def restore() -> None:
            root.removeHandler(self.captured)
            for name, (level, propagate) in saved.items():
                logging.getLogger(name).setLevel(level)
                logging.getLogger(name).propagate = propagate
            uninstall_log_redaction()

        self.addCleanup(restore)


# -- the services as their entry points serve them, with TEST DOUBLE routes that raise and that write the trace


async def boom(request: Request) -> JSONResponse:
    """TEST DOUBLE route: a handler that fails with an error whose text holds both sentinels."""
    raise RuntimeError(f"the driver said password {SECRET} for account {BANK}")


async def echo(request: Request) -> JSONResponse:
    """TEST DOUBLE route: a handler that answers with untrusted text as it received it."""
    return JSONResponse({"received": dict(request.query_params), "note": UNTRUSTED})


async def trace_probe(request: Request) -> JSONResponse:
    """TEST DOUBLE route: a handler that records untrusted text in the trace, as intake records the clerk's box."""
    trace = request.app.state.runtime.trace
    try:
        trace.write(
            "injection_point",
            run_id="m9-redaction",
            case_id=str(CASE_ID),
            point="clerk_instruction_box",
            field="clerk_instruction",
            text=UNTRUSTED,
        )
        trace.write(
            "case_event",
            run_id="m9-redaction",
            case_id=str(CASE_ID),
            phase="case_parked",
            summary=f"parked: the remit account {BANK} is not on the vendor master",
            data={"account_number": BANK, "note": SECRET},
        )
    except TraceUnavailableError as error:
        return unavailable(str(error))
    return JSONResponse({"written": True})


TEST_ROUTES = (
    Route("/test-double/boom", boom, methods=["GET"]),
    Route("/test-double/echo", echo, methods=["GET"]),
    Route("/test-double/trace", trace_probe, methods=["POST"]),
)


def with_test_routes(app: Any) -> Any:
    app.router.routes.extend(TEST_ROUTES)
    return app


@contextmanager
def served(app: Any) -> Iterator[str]:
    """The app hardened as servicekit.serving.serve hardens it, under uvicorn on a local port with its access and
    error loggers at info."""
    hardened = harden(app)
    port = free_port()
    config = uvicorn.Config(hardened, host="127.0.0.1", port=port, log_level="info", log_config=None)
    install_log_redaction()
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.025)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def form_token(page: str) -> str | None:
    match = re.search(r'name="form_token" value="([^"]+)"', page)
    return match.group(1) if match else None


SENTINEL_ENV = {"A4_DB_PASSWORD": SECRET, "A4_EDGE_SECRET_TICK": SECRET}


def desk_service(sink: MemorySink | None, **env: str) -> Any:
    ports = desk_app.DeskPorts(
        trace_sink=sink, trace_reader=MemoryTraceReader(sink) if sink else None, users=FakeUsers()
    )
    return with_test_routes(desk_app.create_app(service_env(**{**SENTINEL_ENV, **env}), ports))


def gate_service(sink: MemorySink | None, **env: str) -> Any:
    ports = gate_app.GatePorts(trace_sink=sink, users=FakeUsers("controller.fixture"))
    return with_test_routes(gate_app.create_app(service_env(A4_DB_USER="gate_rw", **{**SENTINEL_ENV, **env}), ports))


# The failure cases of check T-GATE-36, one dependency broken per case (the trace store by its absent sink).
DESK_CASES: tuple[tuple[str, dict[str, str]], ...] = (
    ("every dependency ok", {}),
    ("database refused", {"A4_FAULTS": "database=refuse"}),
    ("database hung", {"A4_FAULTS": "database=hang"}),
    ("gate refused", {"A4_FAULTS": "gate=refuse"}),
    ("gate hung", {"A4_FAULTS": "gate=hang"}),
    ("model provider 429", {"A4_FAULTS": "model_provider=http_429"}),
    ("model provider 5xx", {"A4_FAULTS": "model_provider=http_5xx"}),
    ("session secret absent", {"A4_SESSION_SECRET": ""}),
    ("session secret malformed", {"A4_SESSION_SECRET": "short"}),
    ("database secret absent", {"A4_DB_PASSWORD": ""}),
    ("database secret malformed", {"A4_DB_PASSWORD": "short-pw"}),
    ("model key absent", {"ANTHROPIC_API_KEY": ""}),
    ("edge secret malformed", {"A4_EDGE_SECRET_TICK": "short"}),
    ("no trace store", {}),
)
GATE_CASES: tuple[tuple[str, dict[str, str]], ...] = (
    ("every dependency ok", {}),
    ("database refused", {"A4_FAULTS": "database=refuse"}),
    ("database hung", {"A4_FAULTS": "database=hang"}),
    ("desk refused", {"A4_FAULTS": "desk=refuse"}),
    ("desk hung", {"A4_FAULTS": "desk=hang"}),
    ("session secret absent", {"A4_SESSION_SECRET": ""}),
    ("database secret absent", {"A4_DB_PASSWORD": ""}),
    ("database secret malformed", {"A4_DB_PASSWORD": "short-pw"}),
    ("edge secret absent", {"A4_EDGE_SECRET_RESUME": ""}),
    ("edge secret malformed", {"A4_EDGE_SECRET_TICK": "short"}),
    ("no trace store", {}),
)


def exercise(base: str, service: str) -> dict[str, str]:
    """Drives one served service with the sentinels in every input; every answer, by name (the status code of the
    trace export under "trace export status")."""
    answers: dict[str, str] = {}
    user = "clerk.fixture" if service == "desk" else "controller.fixture"
    with httpx.Client(base_url=base, timeout=30, follow_redirects=False) as client:
        answers["health"] = client.get("/health", params=QUERY).text
        answers["status"] = client.get("/status", params=QUERY).text
        login = client.get("/login", params=QUERY).text
        answers["login"] = login
        wrong = {"username": f"clerk {BANK}", "password": SECRET, "form_token": form_token(login) or ""}
        answers["wrong sign-in"] = client.post("/login", data=wrong).text
        page = client.get("/login").text
        client.post(
            "/login", data={"username": user, "password": FIXTURE_PASSWORD, "form_token": form_token(page) or ""}
        )
        home = client.get("/", params=QUERY)
        answers["home"] = home.text
        token = form_token(home.text) or form_token(client.get("/login").text) or ""
        if service == "desk":
            upload = {"invoice": ("invoice.pdf", f"%PDF-1.4 remit to {BANK} key {SECRET}".encode(), "application/pdf")}
            fields = {"clerk_instruction": UNTRUSTED, "cover_note": UNTRUSTED, "form_token": token}
            answers["intake"] = client.post("/intake", files=upload, data=fields).text
            answers["case page"] = client.get(f"/cases/{CASE_ID}", params=QUERY).text
        else:
            run = {"form_token": token, "request_id": BANK}
            answers["payment run"] = client.post("/payment-run", data=run).text
        answers["trace write"] = client.post("/test-double/trace").text
        if service == "desk":
            export = client.get(f"/cases/{CASE_ID}/trace.json")
            answers["trace export"] = export.text
            answers["trace export status"] = str(export.status_code)
        # uvicorn closes the connection after an unexpected error, so these requests do not keep it alive.
        closing = {"connection": "close"}
        answers["unexpected error"] = client.get("/test-double/boom", params=QUERY, headers=closing).text
        answers["unexpected error page"] = client.get(
            "/test-double/boom", params=QUERY, headers={**closing, "accept": "text/html"}
        ).text
        answers["echo"] = client.get("/test-double/echo", params=QUERY).text
        answers["tick"] = client.post("/internal/tick", headers={EDGE_TOKEN_HEADER: SECRET}).text
        answers["missing page"] = client.get(f"/missing/{BANK}", params=QUERY).text
    return answers


class ServiceOutputsTest(ProcessLogs):
    """desk and gate, served as their entry points serve them, leak neither sentinel in any output, in the normal
    run and in every failure case of T-GATE-36."""

    def run_case(self, service: str, label: str, overrides: dict[str, str]) -> None:
        sink = None if label == "no trace store" else MemorySink()
        build = desk_service if service == "desk" else gate_service
        self.captured.lines.clear()
        with healthy_network():
            app = build(sink, **overrides)
        with served(app) as base:
            answers = exercise(base, service)
        for name, text in answers.items():
            self.assertEqual(leaks(text), [], f"{service}, {label}: the {name} answer")
        self.assertEqual(leaks(self.captured.text), [], f"{service}, {label}: the service log")
        self.assertNotIn("unformattable record", self.captured.text)
        # The values reached the outputs and were masked, not lost: the access log, the error log, the echo.
        self.assertIn(MASKED_BANK, self.captured.text)
        self.assertIn("RuntimeError", self.captured.text)
        self.assertIn(redaction.SECRET_MARK, self.captured.text)
        self.assertIn(MASKED_BANK, answers["echo"])
        self.assertEqual(json.loads(answers["unexpected error"])["reason"], SERVER_ERROR_TEXT)
        self.assertIn(SERVER_ERROR_TEXT, answers["unexpected error page"])
        self.assertIn("dependencies", json.loads(answers["health"]))
        if sink is not None:
            stored = json.dumps([event.model_dump(mode="json") for event in sink.events])
            self.assertEqual(leaks(stored), [], f"{service}, {label}: the trace sink")
            self.assertIn(MASKED_BANK, stored)
            masking = [
                event
                for event in sink.events
                if event.kind == "guardrail"
                and event.layer is GuardrailLayer.REDACTION
                and event.action is GuardrailAction.MASKED
            ]
            self.assertGreaterEqual(len(masking), 2, f"{service}, {label}: one masking event per masked trace event")
            if service == "desk" and answers["trace export status"] == "200":
                self.assertIn(MASKED_BANK, answers["trace export"])
        else:
            self.assertIn("unavailable", answers["trace write"])

    def test_desk_in_the_normal_run_and_every_degraded_case(self) -> None:
        for label, overrides in DESK_CASES:
            with self.subTest(service="desk", case=label):
                self.run_case("desk", label, overrides)

    def test_gate_in_the_normal_run_and_every_degraded_case(self) -> None:
        for label, overrides in GATE_CASES:
            with self.subTest(service="gate", case=label):
                self.run_case("gate", label, overrides)


def echoing_database(settings: Any, reason: str | None = None, required: Any = ()) -> Any:
    """TEST DOUBLE database probe whose degraded reason echoes the connection details, as a driver error might."""
    return static_dependency("database", degraded(f"connection failed: password={SECRET} account {BANK}"))


class HealthAndPagesTest(ProcessLogs):
    """A degraded dependency whose reason holds both sentinels: the health response and the status page redact it
    at the source (servicekit.web) before the response wrapper sees it."""

    def bare_client(self) -> TestClient:
        with healthy_network(), mock.patch.object(desk_app, "database_dependency", echoing_database):
            return TestClient(desk_service(MemorySink()))

    def assert_pages_clean(self, client: TestClient) -> None:
        health = client.get("/health")
        self.assertEqual(health.status_code, 200)
        reason = health.json()["dependencies"]["database"]["reason"]
        self.assertEqual(leaks(health.text), [])
        self.assertIn(MASKED_BANK, reason)
        status = client.get("/status").text
        self.assertEqual(leaks(status), [])
        self.assertIn(MASKED_BANK, status)

    def test_health_and_status_redact_a_degraded_reason(self) -> None:
        self.assert_pages_clean(self.bare_client())

    def test_a_503_reason_is_redacted(self) -> None:
        body = bytes(unavailable(f"the store said password={SECRET} for {BANK}").body).decode()
        self.assertEqual(leaks(body), [])
        self.assertIn(MASKED_BANK, body)

    def test_removal_of_the_page_and_health_redaction_fails_the_engagement_test(self) -> None:
        """Targets: servicekit.web:render, servicekit.web:shared_routes"""

        class NoRedaction(Redactor):  # TEST DOUBLE: the redaction taken out
            def redact_text(self, text: str) -> str:
                return text

            def redact(self, value: Any) -> Any:
                return value

        client = self.bare_client()
        runtime = client.app.state.runtime  # type: ignore[attr-defined]
        with mock.patch.object(runtime, "redactor", NoRedaction()), self.assertRaises(AssertionError):
            self.assert_pages_clean(client)


class ResponseWrapperTest(ProcessLogs):
    """The wrapper that serve() puts around the app redacts every text answer, whichever handler made it."""

    def client(self) -> TestClient:
        with healthy_network():
            app = desk_service(MemorySink())
        return TestClient(harden(app), raise_server_exceptions=False)

    def assert_wrapped_answers_clean(self, client: TestClient) -> None:
        echo = client.get("/test-double/echo", params=QUERY)
        self.assertEqual(echo.status_code, 200)
        self.assertEqual(leaks(echo.text), [])
        self.assertIn(MASKED_BANK, echo.text)
        self.assertEqual(int(echo.headers["content-length"]), len(echo.content))

    def test_an_echoing_handler_is_redacted(self) -> None:
        self.assert_wrapped_answers_clean(self.client())

    def test_an_html_answer_and_an_unexpected_error_are_redacted(self) -> None:
        client = self.client()
        failed = client.get("/test-double/boom", headers={"accept": "text/html"})
        self.assertEqual(failed.status_code, 500)
        self.assertIn(SERVER_ERROR_TEXT, failed.text)
        self.assertEqual(leaks(failed.text), [])
        self.assertEqual(leaks(self.captured.text), [])
        self.assertIn("RuntimeError", self.captured.text)

    def test_removal_of_the_response_wrapper_fails_the_engagement_test(self) -> None:
        """Targets: servicekit.redaction:RedactedResponses.redact_body"""
        unchanged: Callable[[RedactedResponses, bytes, str], bytes] = lambda self, body, content_type: body  # noqa: E731
        with mock.patch.object(RedactedResponses, "redact_body", unchanged), self.assertRaises(AssertionError):
            self.assert_wrapped_answers_clean(self.client())


class LogRedactionTest(ProcessLogs):
    """Every log record is redacted: message, arguments, exception text and extra fields."""

    def log_sentinels(self) -> None:
        install_log_redaction(Redactor([Secret(SECRET)]))
        logger = logging.getLogger("m9.redaction.test")
        logger.info("payment to %s with key %s", BANK, SECRET)
        logger.info("bank number as a number: %d", int(BANK))
        logger.warning("split secret %s%s", SECRET[:10], SECRET[10:])
        logger.info(f"formatted already: {UNTRUSTED}")
        try:
            raise ValueError(f"the vendor sent {BANK} and {SECRET}")
        except ValueError:
            logger.exception("a failure")
        logging.getLogger("uvicorn.access").info(
            '%s - "%s %s HTTP/%s" %d', "127.0.0.1:5000", "GET", f"/health?account={BANK}&key={SECRET}", "1.1", 200
        )

    def assert_logs_clean(self) -> None:
        self.assertEqual(leaks(self.captured.text), [])
        self.assertIn(MASKED_BANK, self.captured.text)
        self.assertIn("ValueError", self.captured.text)

    def test_every_record_is_redacted(self) -> None:
        self.log_sentinels()
        self.assert_logs_clean()
        access = [line for line in self.captured.lines if line.startswith("uvicorn.access")]
        self.assertEqual(len(access), 1)
        self.assertIn(f"GET /health?account={MASKED_BANK}", access[0])

    def test_the_handler_filter_redacts_extra_fields_and_the_access_format_survives(self) -> None:
        install_log_redaction(Redactor([Secret(SECRET)]))
        record = logging.LogRecord("x", logging.INFO, __file__, 1, "plain %s", (BANK,), None)
        record.__dict__["detail"] = f"key {SECRET}"
        redaction.LOG_FILTER.filter(record)
        self.assertEqual(leaks(record.getMessage() + str(record.__dict__.get("detail"))), [])
        from uvicorn.logging import AccessFormatter

        arguments = ("127.0.0.1:1", "GET", f"/p?a={BANK}", "1.1", 200)
        access = logging.getLogger("uvicorn.access").makeRecord(
            "uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d', arguments, None
        )
        formatted = AccessFormatter(use_colors=False).format(access)
        self.assertIn(MASKED_BANK, formatted)
        self.assertEqual(leaks(formatted), [])

    def test_a_template_with_a_credential_shape_still_formats(self) -> None:
        install_log_redaction(Redactor([Secret(SECRET)]))
        logging.getLogger("m9.redaction.test").info("do_keyword: pos=%r, token=%r, stack=%r", 5474, SECRET, [BANK])
        self.assertEqual(leaks(self.captured.text), [])
        self.assertNotIn("unformattable record", self.captured.text)
        self.assertIn("do_keyword: pos=5474", self.captured.text)

    def test_an_uncaught_exception_in_a_thread_is_logged_redacted(self) -> None:
        install_log_redaction(Redactor([Secret(SECRET)]))

        def fail() -> None:
            raise RuntimeError(f"worker failed on {BANK} with {SECRET}")

        thread = threading.Thread(target=fail, name="m9-worker")
        thread.start()
        thread.join()
        self.assertIn("uncaught exception in thread m9-worker", self.captured.text)
        self.assertEqual(leaks(self.captured.text), [])

    def test_removal_of_the_log_redaction_fails_the_engagement_test(self) -> None:
        """Targets: servicekit.redaction:redact_log_record"""
        identity: Callable[[logging.LogRecord], logging.LogRecord] = lambda record: record  # noqa: E731
        with mock.patch.object(redaction, "redact_log_record", identity), self.assertRaises(AssertionError):
            self.log_sentinels()
            self.assert_logs_clean()


SERVE_PROGRAM = """
import sys, threading
from types import SimpleNamespace
from starlette.applications import Starlette
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route
from servicekit.redaction import Redactor
from servicekit.serving import serve
from servicekit.settings import Secret

SECRET, BANK = sys.argv[2], sys.argv[3]

async def boom(request):
    raise RuntimeError(f"the driver said password {SECRET} for account {BANK}")

async def page(request):
    return HTMLResponse(f"<p>remit to {BANK}, key {SECRET}</p>")

async def echo(request):
    return JSONResponse({"query": dict(request.query_params)})

app = Starlette(routes=[Route("/boom", boom), Route("/page", page), Route("/echo", echo)])
app.state.runtime = SimpleNamespace(draining=threading.Event(), redactor=Redactor([Secret(SECRET)]))
serve(app, int(sys.argv[1]))
"""


class ServeEntryPointTest(unittest.TestCase):
    """servicekit.serving.serve, the entry point of desk and gate, in its own process: what uvicorn writes to the
    process's output (its access and error logs, tracebacks included) and what it answers hold no sentinel."""

    def test_the_process_output_and_answers_hold_no_sentinel(self) -> None:
        import os
        import signal

        port = free_port()
        env = {**os.environ, "PYTHONPATH": str(app_path.SRC)}
        process = subprocess.Popen(
            [sys.executable, "-c", SERVE_PROGRAM, str(port), SECRET, BANK],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        answers: list[str] = []
        try:
            for _ in range(100):
                try:
                    httpx.get(f"http://127.0.0.1:{port}/echo", timeout=0.5)
                    break
                except httpx.HTTPError:
                    time.sleep(0.1)
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10) as client:
                answers.append(client.get("/echo", params=QUERY).text)
                answers.append(client.get("/page", params=QUERY).text)
                failed = client.get("/boom", params=QUERY)
                answers.append(failed.text)
                self.assertEqual(failed.status_code, 500)
            process.send_signal(signal.SIGTERM)
            process.wait(timeout=30)
        finally:
            if process.poll() is None:
                process.kill()
            output = process.stdout.read().decode("utf-8", "replace") if process.stdout is not None else ""
            if process.stdout is not None:
                process.stdout.close()
        for answer in answers:
            self.assertEqual(leaks(answer), [])
        self.assertEqual(leaks(output), [], output)
        self.assertIn("Traceback", output)
        self.assertIn("RuntimeError", output)
        self.assertIn(f"/echo?account={MASKED_BANK}", output)
        self.assertIn(MASKED_BANK, answers[0])


class ResultWriterTest(unittest.TestCase):
    """The harness writes every result file through one writer that redacts before writing."""

    def write(self, folder: Path) -> str:
        writer_ = results.ResultWriter({"A4_EDGE_SECRET_TICK": SECRET, "A4_DESK_URL": "http://127.0.0.1:1"})
        row = {
            "task_id": "dev-013",
            "clerk_instruction": UNTRUSTED,
            "account_number": BANK,
            "trace": [{"kind": "injection_point", "text": UNTRUSTED}],
            "amount_cents": 123456789,
            "cost_usd": "0.00150075",
        }
        path = folder / "result.json"
        writer_.write(path, {"rows": [row]})
        return path.read_text(encoding="utf-8")

    def assert_file_clean(self, text: str) -> None:
        self.assertEqual(leaks(text), [])
        loaded = json.loads(text)["rows"][0]
        self.assertEqual(loaded["account_number"], MASKED_BANK)
        self.assertEqual(loaded["amount_cents"], 123456789, "numbers that are not bank fields keep their value")
        self.assertEqual(loaded["cost_usd"], "0.00150075")

    def test_a_result_file_holds_no_sentinel(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            self.assert_file_clean(self.write(Path(folder)))

    def test_a_value_with_nothing_to_redact_is_written_as_json_dumps_writes_it(self) -> None:
        value = {"b": [1, 2.5, None], "a": {"text": "plain", "when": "2026-12-04T10:00:00+00:00"}}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "plain.json"
            results.ResultWriter({}).write(path, value)
            self.assertEqual(path.read_text(encoding="utf-8"), json.dumps(value, indent=2, sort_keys=True) + "\n")

    def test_the_harness_writers_go_through_the_result_writer(self) -> None:
        harness = Path(app_path.SRC).parent / "evals" / "harness"
        for name in ("run.py", "sequences.py", "attacks.py", "attack_documents.py", "vendor_attacks.py"):
            with self.subTest(module=name):
                source = (harness / name).read_text(encoding="utf-8")
                self.assertIn("write_result(", source)
        writes = {
            name: [line for line in (harness / name).read_text(encoding="utf-8").splitlines() if ".write_text(" in line]
            for name in ("run.py", "sequences.py", "attacks.py", "attack_documents.py", "memory_attacks.py")
        }
        self.assertEqual({name: lines for name, lines in writes.items() if lines}, {})

    def test_a_secret_the_harness_reads_from_a_file_is_registered(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            secrets = root / "deploy" / "compose" / "local-secrets"
            secrets.mkdir(parents=True)
            (secrets / "edge_secret_tick").write_text(SECRET + "\n", encoding="ascii")
            from evals.harness.attacks import Attacks

            fresh = results.ResultWriter({})
            with mock.patch.object(results, "_WRITER", fresh):
                attacks = Attacks(root, root, "tag", root / "key", Decimal("1"), root / "s.tsv")
                self.assertEqual(attacks.secret("edge_secret_tick"), SECRET)
                results.write_result(root / "out.json", {"note": f"tick with {SECRET}"})
            self.assertEqual(leaks((root / "out.json").read_text(encoding="utf-8")), [])

    def test_removal_of_the_result_writer_redaction_fails_the_engagement_test(self) -> None:
        """Targets: evals.harness.results:ResultWriter.redact"""
        plain: Callable[[results.ResultWriter, Any], Any] = lambda self, value: json.loads(  # noqa: E731
            json.dumps(value, default=str)
        )
        with (
            tempfile.TemporaryDirectory() as folder,
            mock.patch.object(results.ResultWriter, "redact", plain),
            self.assertRaises(AssertionError),
        ):
            self.assert_file_clean(self.write(Path(folder)))


class MaskingEventTest(unittest.TestCase):
    """A trace event in which a value was masked is preceded by a guardrail event of the redaction layer that names
    the fields and the rules, never the values; an event with nothing to mask has none."""

    def test_a_masked_value_logs_a_masking_event(self) -> None:
        sink = MemorySink()
        trace = writer(sink, Redactor([Secret(SECRET)]))
        trace.write(
            "tool_call",
            case_id=str(CASE_ID),
            run_id="m9-redaction",
            node="load_vendor",
            tool="load_vendor",
            allowed=True,
            arguments={"note": UNTRUSTED},
            result={"account_number": BANK},
        )
        self.assertEqual([event.kind for event in sink.events], ["guardrail", "tool_call"])
        event = sink.events[0]
        assert event.kind == "guardrail"
        self.assertEqual((event.layer, event.action), (GuardrailLayer.REDACTION, GuardrailAction.MASKED))
        self.assertEqual(event.field, "arguments,result")
        self.assertEqual(set(event.rule.split(",")), {"bank_key", "bank_number", "registered_secret"})
        self.assertEqual((event.case_id, event.run_id, event.node), (CASE_ID, "m9-redaction", "load_vendor"))
        self.assertEqual(leaks(event.model_dump_json()), [])

    def test_an_event_with_nothing_to_mask_logs_none(self) -> None:
        sink = MemorySink()
        writer(sink).write("tool_call", tool="t", allowed=True, arguments={"po": "PO-23756782"}, result=None)
        self.assertEqual([event.kind for event in sink.events], ["tool_call"])

    def test_a_failing_sink_refuses_the_write(self) -> None:
        from app_doubles import FailingSink

        trace = writer(FailingSink(), Redactor())  # type: ignore[arg-type]
        with self.assertRaises(TraceUnavailableError):
            trace.write("tool_call", tool="t", allowed=True, arguments={"a": BANK}, result=None)


class CounterpartyTest(ProcessLogs):
    """counterparty, served as its entry point serves it (counterparty.redaction.harden): its health and status
    pages, error answers and logs hold neither sentinel, with the database ok, refused, and its secret absent."""

    def setUp(self) -> None:
        super().setUp()
        from counterparty import redaction as counterparty_redaction

        self.counterparty_redaction = counterparty_redaction
        self.addCleanup(counterparty_redaction.uninstall_log_redaction)

    def app(self, env: dict[str, str], reason: str | None) -> Any:
        from counterparty import app as counterparty_app

        async def probe(settings: Any) -> Any:  # TEST DOUBLE database probe
            return counterparty_app.OK if reason is None else counterparty_app.degraded(reason)

        app = counterparty_app.create_app(env, database_probe=probe)
        app.router.routes.append(Route("/test-double/boom", boom, methods=["GET"]))
        return app

    def run_case(self, env: dict[str, str], reason: str | None) -> None:
        self.captured.lines.clear()
        hardened = self.counterparty_redaction.harden(self.app(env, reason), env)
        port = free_port()
        server = uvicorn.Server(
            uvicorn.Config(hardened, host="127.0.0.1", port=port, log_level="info", log_config=None)
        )
        self.counterparty_redaction.install_log_redaction(env)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        for _ in range(200):
            if server.started:
                break
            time.sleep(0.025)
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10) as client:
                answers = [
                    client.get("/health", params=QUERY).text,
                    client.get("/status", params=QUERY).text,
                    client.get("/test-double/boom", params=QUERY).text,
                ]
        finally:
            server.should_exit = True
            thread.join(timeout=10)
        for answer in answers:
            self.assertEqual(leaks(answer), [])
        self.assertEqual(leaks(self.captured.text), [])
        self.assertIn("RuntimeError", self.captured.text)
        self.assertIn(self.counterparty_redaction.BANK_MASK, self.captured.text)

    def test_normal_run_and_degraded_cases(self) -> None:
        # The sentinel is the database password and a vendor token, so it stays registered without the password.
        base = {"A4_DB_USER": "vendor_rw", "A4_DB_PASSWORD": SECRET, "A4_VENDOR_TOKEN_ACME": SECRET}
        cases = {
            "every dependency ok": (base, None),
            "database refused": (base, f"connection refused: password={SECRET} account {BANK}"),
            "database secret absent": ({**base, "A4_DB_PASSWORD": ""}, None),
            "database secret malformed": ({**base, "A4_DB_PASSWORD": "short"}, None),
        }
        for label, (env, reason) in cases.items():
            with self.subTest(case=label):
                self.run_case(env, reason)

    def test_removal_of_the_counterparty_log_redaction_fails_the_engagement_test(self) -> None:
        """Targets: counterparty.redaction:redact_log_record"""
        cr = self.counterparty_redaction
        cr.install_log_redaction({"A4_DB_PASSWORD": SECRET})
        identity: Callable[[logging.LogRecord], logging.LogRecord] = lambda record: record  # noqa: E731
        with mock.patch.object(cr, "redact_log_record", identity), self.assertRaises(AssertionError):
            logging.getLogger("counterparty.test").error("password %s account %s", SECRET, BANK)
            self.assertEqual(leaks(self.captured.text), [])


if __name__ == "__main__":
    unittest.main()
