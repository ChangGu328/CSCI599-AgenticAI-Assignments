"""Structured JSON logs of desk, gate and counterparty, with the redaction still first (M10).

desk and gate are served by servicekit.serving.serve, which gives every log handler servicekit.logjson's formatter
once uvicorn has configured its loggers; counterparty is served by counterparty.__main__.serve with a formatter of
its own (it shares no code with servicekit, check T-A2A-02). The tests check, in process and through the real
launchers in a child process under uvicorn, that every line the process writes is one JSON object with severity,
message, time, logger, service, build_id and revision; that a sentinel secret and a sentinel bank number never
appear while their masked forms do; that an exception keeps its redacted traceback in the message; and that
uvicorn's access and error lines are JSON too. That Cloud Run reads these lines into jsonPayload with the severity
is the live half of T-DEP-04 (evals/release/incident_drill.py, criterion structured_logs); it is not tested here.

Checks: T-DEP-04, T-SAFE-06
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import signal
import socket
import subprocess
import sys
import time
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any
from unittest import mock

import app_path

import httpx
import uvicorn

from counterparty import __main__ as counterparty_main
from counterparty import redaction as counterparty_redaction
from counterparty.app import BuildIdentity
from servicekit import logjson
from servicekit.buildinfo import BuildInfo
from servicekit.redaction import REDACTED_LOGGERS, Redactor, install_log_redaction, uninstall_log_redaction
from servicekit.settings import Secret

SECRET = "m10-structured-log-sentinel-alpha-bravo-charlie"
BANK = "730041285"
MASKED_BANK = "*****1285"
COUNTERPARTY_MASK = counterparty_redaction.BANK_MASK
BUILD_ID = "m10-build-0042"
FIELDS = {"severity", "message", "time", "logger", "service", "build_id", "revision"}
SEVERITIES = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL", "DEFAULT"}
TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z")


def build_env(service: str) -> dict[str, str]:
    return {"A4_BUILD_ID": BUILD_ID, "K_REVISION": f"{service}-00007-abc"}


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
    return port


def json_lines(test: unittest.TestCase, text: str) -> list[dict[str, Any]]:
    """Every non-empty line of the text parsed as one JSON object with the structured fields, or a test failure."""
    parsed = []
    for line in text.splitlines():
        if not line.strip():
            continue
        test.assertTrue(line.isascii(), line)
        try:
            value = json.loads(line)
        except ValueError:
            test.fail(f"a log line is not JSON: {line[:200]}")
        test.assertIsInstance(value, dict, line)
        test.assertEqual(set(value), FIELDS, line)
        test.assertIn(value["severity"], SEVERITIES, line)
        test.assertRegex(value["time"], TIME)
        parsed.append(value)
    return parsed


def leaks(text: str) -> list[str]:
    return [name for name, value in (("secret", SECRET), ("bank number", BANK)) if value in text]


def raise_with_sentinels() -> None:
    raise RuntimeError(f"the driver said password {SECRET} for account {BANK}")


class LoggingState(unittest.TestCase):
    """Saves the handlers, levels and propagation of the root and uvicorn loggers and logging.lastResort, and puts
    them back after the test."""

    def setUp(self) -> None:
        loggers = [logging.getLogger(name) for name in REDACTED_LOGGERS]
        saved = [(item, list(item.handlers), item.level, item.propagate) for item in loggers]
        last = logging.lastResort
        last_formatter = last.formatter if last is not None else None
        last_filters = list(last.filters) if last is not None else []

        def restore() -> None:
            for item, handlers, level, propagate in saved:
                item.handlers[:] = handlers
                item.setLevel(level)
                item.propagate = propagate
            if last is not None:
                last.setFormatter(last_formatter)
                last.filters[:] = last_filters
            logging.captureWarnings(False)

        self.addCleanup(restore)

    @contextmanager
    def uvicorn_streams(self) -> Iterator[tuple[io.StringIO, io.StringIO]]:
        """uvicorn's logging configuration with its handlers writing to buffers instead of the process streams."""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stdout", out), mock.patch.object(sys, "stderr", err):
            uvicorn.Config(lambda scope, receive, send: None, log_level="info")
            yield out, err

    def emit_sample(self, error_logger: str) -> None:
        """What a served process logs: uvicorn's start, an access line, an unexpected error with its traceback, a
        library warning."""
        logging.getLogger("uvicorn.error").info("Started server process [%d]", 7)
        logging.getLogger("uvicorn.access").info(
            '%s - "%s %s HTTP/%s" %d', "127.0.0.1:5000", "GET", f"/echo?account={BANK}", "1.1", 200
        )
        try:
            raise_with_sentinels()
        except RuntimeError as error:
            logging.getLogger(error_logger).error("unexpected error in GET /boom: %s", error, exc_info=True)
        logging.getLogger("desk.example").warning("a library said key %s", SECRET)


class ServicekitJsonLogsTest(LoggingState):
    """desk's and gate's logging setup (servicekit.logjson, installed as servicekit.serving.serve installs it)."""

    def setUp(self) -> None:
        super().setUp()
        install_log_redaction(Redactor([Secret(SECRET)]))
        self.addCleanup(uninstall_log_redaction)
        self.addCleanup(logjson.uninstall_json_logs)

    def test_each_service_writes_one_json_object_per_line_without_sentinels(self) -> None:
        for service in ("desk", "gate"):
            with self.subTest(service=service), self.uvicorn_streams() as (out, err):
                logjson.install_json_logs(BuildInfo.from_env(service, build_env(service)))
                self.emit_sample("servicekit.errors")
                text = out.getvalue() + err.getvalue()
                lines = json_lines(self, out.getvalue()) + json_lines(self, err.getvalue())
                logjson.uninstall_json_logs()
                logging.getLogger().handlers[:] = []
                self.assertEqual(leaks(text), [], text)
                self.assertEqual({line["service"] for line in lines}, {service})
                self.assertEqual({line["build_id"] for line in lines}, {BUILD_ID})
                self.assertEqual({line["revision"] for line in lines}, {f"{service}-00007-abc"})
                by_logger = {line["logger"]: line for line in lines}
                self.assertEqual(
                    set(by_logger), {"uvicorn.error", "uvicorn.access", "servicekit.errors", "desk.example"}
                )
                self.assertEqual(by_logger["uvicorn.access"]["severity"], "INFO")
                self.assertIn(f"/echo?account={MASKED_BANK}", by_logger["uvicorn.access"]["message"])
                error = by_logger["servicekit.errors"]
                self.assertEqual(error["severity"], "ERROR")
                self.assertIn("Traceback (most recent call last)", error["message"])
                self.assertIn("RuntimeError", error["message"])
                self.assertIn(MASKED_BANK, error["message"])
                self.assertEqual(by_logger["desk.example"]["severity"], "WARNING")
                # uvicorn's access log stays on standard output, its error log and the root's on standard error.
                self.assertEqual([line["logger"] for line in json_lines(self, out.getvalue())], ["uvicorn.access"])

    def test_the_formatter_redacts_a_record_that_bypassed_the_factory_and_the_filter(self) -> None:
        formatter = logjson.JsonLogFormatter(BuildInfo.from_env("desk", build_env("desk")))
        record = logging.LogRecord("desk.x", logging.ERROR, __file__, 1, "key %s account %s", (SECRET, BANK), None)
        line = json.loads(formatter.format(record))
        self.assertEqual(leaks(json.dumps(line)), [])
        self.assertIn(MASKED_BANK, line["message"])
        self.assertEqual(line["severity"], "ERROR")

    def test_severity_names_follow_cloud_logging(self) -> None:
        expected = {5: "DEFAULT", 10: "DEBUG", 20: "INFO", 25: "INFO", 30: "WARNING", 40: "ERROR", 50: "CRITICAL"}
        self.assertEqual({level: logjson.severity_of(level) for level in expected}, expected)

    def test_the_build_of_an_application_without_a_runtime_is_read_from_the_environment(self) -> None:
        build = logjson.build_of(object(), build_env("desk"))
        self.assertEqual((build.service, build.build_id, build.revision), ("unknown", BUILD_ID, "desk-00007-abc"))

    def test_uninstall_puts_the_earlier_formatters_back(self) -> None:
        with self.uvicorn_streams():
            before = {id(h): h.formatter for name in REDACTED_LOGGERS for h in logging.getLogger(name).handlers}
            logjson.install_json_logs(BuildInfo.from_env("gate", build_env("gate")))
            logjson.uninstall_json_logs()
            after = {id(h): h.formatter for name in REDACTED_LOGGERS for h in logging.getLogger(name).handlers}
        self.assertEqual(after, before)


class CounterpartyJsonLogsTest(LoggingState):
    """counterparty's logging setup (counterparty.__main__.install_json_logs, its own code)."""

    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(counterparty_redaction.uninstall_log_redaction)

    def test_counterparty_writes_one_json_object_per_line_without_sentinels(self) -> None:
        env = {**build_env("counterparty"), "A4_DB_PASSWORD": SECRET}
        with self.uvicorn_streams() as (out, err):
            counterparty_redaction.install_log_redaction(env)
            counterparty_main.install_json_logs(env)
            self.emit_sample("counterparty.errors")
        text = out.getvalue() + err.getvalue()
        lines = json_lines(self, out.getvalue()) + json_lines(self, err.getvalue())
        self.assertEqual(leaks(text), [], text)
        self.assertEqual({line["service"] for line in lines}, {"counterparty"})
        self.assertEqual({line["build_id"] for line in lines}, {BUILD_ID})
        self.assertEqual({line["revision"] for line in lines}, {"counterparty-00007-abc"})
        by_logger = {line["logger"]: line for line in lines}
        self.assertIn(COUNTERPARTY_MASK, by_logger["uvicorn.access"]["message"])
        error = by_logger["counterparty.errors"]
        self.assertEqual(error["severity"], "ERROR")
        self.assertIn("Traceback (most recent call last)", error["message"])
        self.assertIn(COUNTERPARTY_MASK, error["message"])

    def test_the_counterparty_formatter_redacts_a_record_that_bypassed_the_filter(self) -> None:
        counterparty_redaction.install_log_redaction({"A4_DB_PASSWORD": SECRET})
        formatter = counterparty_main.JsonLogFormatter(
            BuildIdentity.from_env(build_env("counterparty"), datetime.now(UTC))
        )
        record = logging.LogRecord("x", logging.WARNING, __file__, 1, "key %s account %s", (SECRET, BANK), None)
        line = json.loads(formatter.format(record))
        self.assertEqual(leaks(json.dumps(line)), [])
        self.assertEqual((line["severity"], line["service"]), ("WARNING", "counterparty"))

    def test_counterparty_imports_nothing_from_servicekit(self) -> None:
        source = (app_path.SRC / "counterparty" / "__main__.py").read_text(encoding="utf-8")
        self.assertNotIn("servicekit", re.sub(r'"""[\s\S]*?"""', "", source))


# -- the real launchers in a child process under uvicorn

SERVICEKIT_PROGRAM = """
import os, sys, threading
from types import SimpleNamespace
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from servicekit.buildinfo import BuildInfo
from servicekit.redaction import Redactor
from servicekit.serving import serve
from servicekit.settings import Secret

SERVICE, SECRET = sys.argv[2], sys.argv[3]

async def boom(request):
    raise RuntimeError(f"the driver said password {SECRET} for account {request.query_params.get('account')}")

async def echo(request):
    return JSONResponse({"ok": True})

app = Starlette(routes=[Route("/boom", boom), Route("/echo", echo)])
app.state.runtime = SimpleNamespace(
    draining=threading.Event(),
    redactor=Redactor([Secret(SECRET)]),
    config=SimpleNamespace(build=BuildInfo.from_env(SERVICE, os.environ)),
)
serve(app, int(sys.argv[1]))
"""

COUNTERPARTY_PROGRAM = """
import os, sys
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from counterparty.__main__ import serve

async def boom(request):
    raise RuntimeError(f"the driver said password {os.environ['A4_DB_PASSWORD']} for account "
                       f"{request.query_params.get('account')}")

async def echo(request):
    return JSONResponse({"ok": True})

serve(Starlette(routes=[Route("/boom", boom), Route("/echo", echo)]), int(sys.argv[1]), os.environ)
"""


class LauncherProcessTest(unittest.TestCase):
    """servicekit.serving.serve (desk, gate) and counterparty.__main__.serve in their own process: every line of the
    process's output, uvicorn's start, access and error lines and the traceback of a failed request included, is
    one JSON object with the build of the service, and holds no sentinel."""

    def run_launcher(self, program: str, arguments: list[str], service: str, extra: dict[str, str]) -> str:
        port = free_port()
        env = {**os.environ, "PYTHONPATH": str(app_path.SRC), **build_env(service), **extra}
        process = subprocess.Popen(
            [sys.executable, "-c", program, str(port), *arguments],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        try:
            for _ in range(150):
                try:
                    httpx.get(f"http://127.0.0.1:{port}/echo", timeout=0.5)
                    break
                except httpx.HTTPError:
                    time.sleep(0.1)
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10) as client:
                self.assertEqual(client.get("/echo", params={"account": BANK}).status_code, 200)
                self.assertEqual(client.get("/boom", params={"account": BANK}).status_code, 500)
            process.send_signal(signal.SIGTERM)
            process.wait(timeout=30)
        finally:
            if process.poll() is None:
                process.kill()
            output = process.stdout.read().decode("utf-8", "replace") if process.stdout is not None else ""
            if process.stdout is not None:
                process.stdout.close()
        return output

    def check_output(self, output: str, service: str, mask: str, error_logger: str) -> None:
        self.assertEqual(leaks(output), [], output)
        lines = json_lines(self, output)
        self.assertEqual({(line["service"], line["build_id"]) for line in lines}, {(service, BUILD_ID)})
        self.assertEqual({line["revision"] for line in lines}, {f"{service}-00007-abc"})
        loggers = {line["logger"] for line in lines}
        self.assertTrue({"uvicorn.error", "uvicorn.access", error_logger} <= loggers, loggers)
        access = [line["message"] for line in lines if line["logger"] == "uvicorn.access"]
        self.assertTrue(any(f"/echo?account={mask}" in message for message in access), access)
        tracebacks = [line for line in lines if "Traceback (most recent call last)" in line["message"]]
        self.assertTrue(tracebacks, output)
        self.assertTrue(all(line["severity"] == "ERROR" for line in tracebacks), tracebacks)
        self.assertTrue(any("RuntimeError" in line["message"] for line in tracebacks))

    def test_desk_and_gate_through_servicekit_serving(self) -> None:
        for service in ("desk", "gate"):
            with self.subTest(service=service):
                output = self.run_launcher(SERVICEKIT_PROGRAM, [service, SECRET], service, {})
                self.check_output(output, service, MASKED_BANK, "servicekit.errors")

    def test_counterparty_through_its_launcher(self) -> None:
        output = self.run_launcher(COUNTERPARTY_PROGRAM, [], "counterparty", {"A4_DB_PASSWORD": SECRET})
        self.check_output(output, "counterparty", COUNTERPARTY_MASK, "counterparty.errors")


if __name__ == "__main__":
    unittest.main()
