"""Offline safety tests for the HTTP verifier; no simulated result is live evidence."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
import psutil

from scripts import verify_m2


class HttpVerifierTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="a1-http-verifier-test-")
        self.root = Path(self.temporary.name)
        (self.root / "planning/evidence").mkdir(parents=True)
        self.output = "planning/evidence/m2-http-test.json"
        self.secret = "private-test-only-value"

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def invoke(self, *flags: str) -> tuple[int, str]:
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            code = verify_m2.main(list(flags), root=self.root, environment={})
        return code, output.getvalue()

    def test_no_default_paid_action(self) -> None:
        for flags in ((), ("--output", self.output), ("--online",)):
            with (
                self.subTest(flags=flags),
                patch.object(verify_m2, "run_probe") as run,
                redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit),
            ):
                self.invoke(*flags)
            run.assert_not_called()
        self.assertFalse((self.root / self.output).exists())

    def test_new_report_is_reserved_before_online_action(self) -> None:
        def inspect_reservation(*_args: object) -> dict[str, object]:
            target = self.root / self.output
            self.assertTrue(target.is_file())
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            return {"status": "passed", "mode": "offline_test_double"}

        with patch.object(verify_m2, "run_probe", side_effect=inspect_reservation):
            code, _ = self.invoke("--online", "--output", self.output)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads((self.root / self.output).read_text())["status"], "passed")

    def test_existing_report_is_never_overwritten(self) -> None:
        original = "immutable old evidence\n"
        (self.root / self.output).write_text(original)
        with patch.object(verify_m2, "run_probe") as run:
            code, output = self.invoke("--online", "--output", self.output)
        self.assertEqual(code, 2)
        run.assert_not_called()
        self.assertNotIn(original, output)
        self.assertEqual((self.root / self.output).read_text(), original)

    def test_bad_paths_and_symlinks_are_rejected(self) -> None:
        for name in (
            "/tmp/m2-http-test.json",
            "planning/evidence/../m2-http-test.json",
            "planning/evidence/m1-http-test.json",
            "planning/evidence/m2-http-test.txt",
            "planning/evidence/m2-http-test/child.json",
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                verify_m2.validate_output(self.root, name)
        target = self.root / self.output
        target.symlink_to(self.root / "missing")
        with self.assertRaises(ValueError):
            verify_m2.validate_output(self.root, self.output)
        target.unlink()
        (self.root / "planning/evidence").rmdir()
        (self.root / "other").mkdir()
        (self.root / "planning/evidence").symlink_to(self.root / "other")
        with self.assertRaises(ValueError):
            verify_m2.validate_output(self.root, self.output)

    def test_unexpected_exception_is_sanitized_and_report_is_preserved(self) -> None:
        with patch.object(verify_m2, "run_probe", side_effect=RuntimeError(self.secret)):
            code, output = self.invoke("--online", "--output", self.output)
        self.assertEqual(code, 1)
        report_text = (self.root / self.output).read_text()
        self.assertNotIn(self.secret, report_text + output)
        self.assertEqual(json.loads(report_text)["error_code"], "probe_failed")

    def test_child_environment_excludes_tracing_proxies_and_external_settings(self) -> None:
        environment = verify_m2.child_environment(
            {
                "OPENAI_API_KEY": self.secret,
                "OPENAI_MODEL": "gpt-5.6-sol",
                "OPENAI_BASE_URL": "https://untrusted.invalid",
                "HTTP_PROXY": "https://private.invalid",
                "LANGSMITH_API_KEY": "private-tracing-value",
                "LANGSMITH_TRACING": "true",
                "GOOGLE_APPLICATION_CREDENTIALS": "private-path",
                "PYTHONPATH": "private-module-path",
                "HOST": "0.0.0.0",
            },
            str(self.root),
            43210,
        )
        self.assertEqual(environment["OPENAI_API_KEY"], self.secret)
        self.assertEqual(environment["HOST"], "127.0.0.1")
        self.assertEqual(environment["PORT"], "43210")
        self.assertEqual(environment["LANGSMITH_TRACING"], "false")
        self.assertEqual(environment["A1_MAX_OUTPUT_TOKENS"], "256")
        for name in (
            "OPENAI_BASE_URL",
            "HTTP_PROXY",
            "LANGSMITH_API_KEY",
            "GOOGLE_APPLICATION_CREDENTIALS",
            "PYTHONPATH",
        ):
            self.assertNotIn(name, environment)
        for port in (0, 65536):
            with self.assertRaises(ValueError):
                verify_m2.child_environment({}, str(self.root), port)

    def test_timeout_is_absolute_and_model_budget_precedes_network(self) -> None:
        with self.assertRaises(TimeoutError):
            verify_m2.timeout_remaining(time.monotonic() - 1)
        state = verify_m2.ProbeState(time.monotonic() + 30, model_requests_started=6)
        with httpx.Client(
            transport=httpx.MockTransport(lambda _: self.fail("Network forbidden"))
        ) as client:
            with self.assertRaises(ValueError):
                verify_m2.request(client, state, body=b"{}", model_request=True)
        self.assertEqual(state.model_requests_started, 6)

    def test_response_identity_and_size_are_enforced(self) -> None:
        instance = str(uuid4())
        request_id = str(uuid4())
        response = httpx.Response(
            200,
            json={"response": self.secret},
            headers={
                "X-Request-ID": request_id,
                "X-Instance-ID": instance,
            },
        )
        reply = verify_m2.read_reply(response)
        self.assertNotIn(self.secret, repr(reply))
        with self.assertRaises(ValueError):
            verify_m2.read_reply(httpx.Response(200, json={"response": "ok"}))
        with self.assertRaises(ValueError):
            verify_m2.read_reply(httpx.Response(200, content=b"x" * 65_537))
        state = verify_m2.ProbeState(time.monotonic() + 30, instance_id=str(uuid4()))
        with httpx.Client(
            base_url="http://127.0.0.1", transport=httpx.MockTransport(lambda _: response)
        ) as client:
            with self.assertRaises(ValueError):
                verify_m2.request(client, state, body=b"{}")
        self.assertEqual(state.request_ids, [])

    def test_runtime_usage_filters_instance_and_discards_private_fields(self) -> None:
        directory = self.root / ".artifacts/runtime-logs"
        directory.mkdir(parents=True)
        instance = str(uuid4())
        first, second = str(uuid4()), str(uuid4())
        state = verify_m2.ProbeState(
            time.monotonic() + 30,
            instance_id=instance,
            request_ids=[first, second],
            model_request_ids=[second],
            model_requests_started=1,
        )
        records = [
            {
                "event": "request_finished",
                "instance_id": instance,
                "request_id": first,
                "status_code": 422,
                "input_tokens": None,
                "output_tokens": None,
                "tool_calls": 0,
            },
            {
                "event": "request_finished",
                "instance_id": instance,
                "request_id": second,
                "status_code": 200,
                "input_tokens": 7,
                "output_tokens": 3,
                "tool_calls": 0,
                "model": "gpt-5.6-sol",
                "raw_query": self.secret,
            },
            {
                "event": "request_finished",
                "instance_id": str(uuid4()),
                "request_id": second,
                "input_tokens": 999,
                "output_tokens": 999,
                "tool_calls": 9,
            },
        ]
        (directory / "events.jsonl").write_text("\n".join(json.dumps(item) for item in records))
        usage = verify_m2.runtime_usage(self.root, state)
        self.assertEqual(usage["input_tokens"], 7)
        self.assertEqual(usage["output_tokens"], 3)
        self.assertEqual(usage["model"], "gpt-5.6-sol")
        self.assertTrue(usage["all_tool_calls_zero"])
        self.assertTrue(usage["validation_usage_zero"])
        self.assertNotIn(self.secret, json.dumps(usage))
        state.model_requests_started += 1
        unknown = verify_m2.runtime_usage(self.root, state)
        self.assertFalse(unknown["usage_available"])
        self.assertIsNone(unknown["input_tokens"])
        (directory / "events.jsonl.1").write_text(json.dumps(records[1]))
        with self.assertRaises(ValueError):
            verify_m2.runtime_usage(self.root, state)

    def test_runtime_log_symlink_is_not_read(self) -> None:
        directory = self.root / ".artifacts/runtime-logs"
        directory.mkdir(parents=True)
        (self.root / "private").write_text(self.secret)
        (directory / "events.jsonl").symlink_to(self.root / "private")
        with self.assertRaises(ValueError):
            verify_m2.runtime_usage(self.root, verify_m2.ProbeState(time.monotonic() + 1))

    def test_supervisor_deadline_stops_owned_descendants(self) -> None:
        # The synthetic worker and descendant only sleep; neither opens a socket.
        child_pid_file = self.root / "synthetic-child-pid"
        code = (
            "import subprocess, sys, time; from pathlib import Path; "
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], "
            "start_new_session=True); "
            f"Path({str(child_pid_file)!r}).write_text(str(child.pid)); time.sleep(60)"
        )
        started: list[subprocess.Popen[bytes]] = []
        original = subprocess.Popen

        def spawn(*_args: object, **_kwargs: object) -> subprocess.Popen[bytes]:
            process = original(
                [sys.executable, "-c", code],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            started.append(process)
            return process

        with (
            patch.object(verify_m2.subprocess, "Popen", side_effect=spawn),
            patch.object(verify_m2, "WORKER_TIMEOUT_SECONDS", 0.5),
        ):
            report = verify_m2.run_probe(self.root, {})
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["error_code"], "timeout")
        self.assertTrue(report["cleanup_verified"])
        self.assertIsNone(report["model_requests_started"])
        self.assertIsNotNone(started[0].poll())
        child_pid = int(child_pid_file.read_text())
        try:
            child = psutil.Process(child_pid)
            self.assertEqual(child.status(), psutil.STATUS_ZOMBIE)
        except psutil.NoSuchProcess:
            pass

    def test_synthetic_process_is_stopped_and_failure_preserved(self) -> None:
        # This child performs no network action and contains no credentials.
        (self.root / "main.py").write_text("import time\ntime.sleep(60)\n")
        started: list[subprocess.Popen[bytes]] = []
        original = subprocess.Popen

        def spawn(*args: object, **kwargs: object) -> subprocess.Popen[bytes]:
            process = original(*args, **kwargs)
            started.append(process)
            return process

        with (
            patch.object(verify_m2.subprocess, "Popen", side_effect=spawn),
            patch.object(verify_m2, "readiness", side_effect=RuntimeError(self.secret)),
        ):
            report = verify_m2.run_local_probe(self.root, {})
        self.assertEqual(len(started), 1)
        self.assertIsNotNone(started[0].poll())
        self.assertTrue(report["cleanup_verified"])
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["model_requests_started"], 0)
        self.assertNotIn(self.secret, json.dumps(report))


if __name__ == "__main__":
    unittest.main()
