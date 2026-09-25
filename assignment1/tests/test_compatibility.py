"""Test evidence boundaries and isolated worker failures without remote services."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import compatibility


class CompatibilityTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="a1-compatibility-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.report: compatibility.ProbeReport = {
            "schema_version": 1,
            "timestamp_utc": "2026-09-25T00:00:00+00:00",
            "milestone": "M1",
            "mode": "offline_compatibility_plumbing",
            "status": "passed",
            "versions": {"python": "3.13.15"},
            "source_sha256": "a" * 64,
            "steps": [compatibility.step("public_fixture", True)],
            "limitations": ["Synthetic unit test report; no protocol evidence."],
        }

    def write_worker(self, source: str) -> None:
        scripts = self.root / "scripts"
        scripts.mkdir()
        (scripts / "__init__.py").write_text("", encoding="ascii")
        (scripts / "compatibility.py").write_text(source, encoding="ascii")

    def test_reports_are_immutable_and_path_confined(self) -> None:
        name = "planning/evidence/m1-offline-test.json"
        compatibility.save_report(self.root, name, self.report)
        original = (self.root / name).read_bytes()
        self.assertEqual(json.loads(original), self.report)
        with self.assertRaises(ValueError):
            compatibility.save_report(self.root, name, self.report)
        self.assertEqual((self.root / name).read_bytes(), original)
        for invalid in (
            "../m1-offline-test.json",
            str(self.root / "outside.json"),
            "planning/../m1-offline-test.json",
            "planning/events/m1-offline-test.json",
            "planning/evidence/other.json",
        ):
            with self.subTest(name=invalid), self.assertRaises(ValueError):
                compatibility.save_report(self.root, invalid, self.report)

    def test_symlinked_evidence_directory_cannot_escape_assignment(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a1-outside-") as outside:
            (self.root / "planning").symlink_to(outside, target_is_directory=True)
            with self.assertRaises(ValueError):
                compatibility.save_report(
                    self.root, "planning/evidence/m1-offline-test.json", self.report
                )
            self.assertEqual(list(Path(outside).iterdir()), [])

    def test_sensitive_or_non_english_evidence_is_rejected_before_writing(self) -> None:
        for forbidden in ("sk-" + "A" * 24, chr(0x4E2D)):
            self.report["steps"][0]["details"]["nested"] = {"value": forbidden}
            with self.assertRaises(ValueError):
                compatibility.save_report(
                    self.root, "planning/evidence/m1-offline-test.json", self.report
                )
            self.assertEqual(list(self.root.iterdir()), [])

    def test_invalid_output_is_rejected_before_worker_start(self) -> None:
        with (
            patch.object(compatibility, "ROOT", self.root),
            patch.object(compatibility, "run_offline") as run,
            contextlib.redirect_stderr(io.StringIO()),
        ):
            status = compatibility.main(["--offline", "--output", "../outside.json"])
        self.assertEqual(status, 2)
        run.assert_not_called()

    def test_probe_exception_text_never_enters_report(self) -> None:
        private = "sk-" + "B" * 32
        with (
            patch.object(compatibility, "probe_mcp", new=lambda root: None),
            patch.object(compatibility.asyncio, "run", side_effect=RuntimeError(private)),
            patch.object(compatibility, "probe_memory", side_effect=ValueError(private)),
        ):
            report = compatibility.worker_report(self.root)
        serialized = json.dumps(report)
        self.assertEqual(report["status"], "failed")
        self.assertNotIn(private, serialized)
        self.assertEqual(report["steps"][0]["details"], {"error_code": "probe_failed"})
        self.assertEqual(report["steps"][1]["details"], {"error_code": "invalid_response"})

    def test_worker_environment_does_not_inherit_credentials_or_tracing(self) -> None:
        with patch.dict(
            os.environ,
            {
                "OPENAI_API_KEY": "private-fixture",
                "TAVILY_API_KEY": "private-fixture",
                "GOOGLE_APPLICATION_CREDENTIALS": "private-fixture",
                "LANGSMITH_API_KEY": "private-fixture",
                "LANGSMITH_TRACING": "true",
                "NODE_OPTIONS": "private-fixture",
                "PYTHONPATH": "private-fixture",
            },
        ):
            environment = compatibility.isolated_environment(str(self.root))
        self.assertEqual(environment["HOME"], str(self.root))
        self.assertEqual(environment["LANGSMITH_TRACING"], "false")
        self.assertEqual(environment["TMPDIR"], str(self.root))
        self.assertNotIn("private-fixture", environment.values())

    def test_timeout_returns_failure_without_worker_output(self) -> None:
        self.write_worker(
            "import time\nprint('private-worker-output', flush=True)\ntime.sleep(60)\n"
        )
        with patch.object(compatibility, "WORKER_TIMEOUT_SECONDS", 0.05):
            report = compatibility.run_offline(self.root)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["steps"][0]["details"], {"error_code": "timeout"})
        self.assertNotIn("private-worker-output", json.dumps(report))

    def test_timeout_kills_descendant_in_a_separate_process_session(self) -> None:
        import psutil

        pid_file = self.root / "child-pid.txt"
        self.write_worker(
            "import pathlib, subprocess, sys, time\n"
            "child = subprocess.Popen(\n"
            "    [sys.executable, '-c', 'import time; time.sleep(60)'],\n"
            "    start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL\n"
            ")\n"
            "pathlib.Path('child-pid.txt').write_text(str(child.pid))\n"
            "time.sleep(60)\n"
        )
        worker = subprocess.Popen(
            [sys.executable, "-m", "scripts.compatibility"],
            cwd=self.root,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        child = None
        try:
            deadline = time.monotonic() + 5
            while not pid_file.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(pid_file.exists(), "The synthetic child did not start.")
            child = psutil.Process(int(pid_file.read_text(encoding="ascii")))
            if os.name == "posix":
                self.assertNotEqual(os.getpgid(worker.pid), os.getpgid(child.pid))
            compatibility.stop_worker(worker)
            deadline = time.monotonic() + 3
            with contextlib.suppress(psutil.NoSuchProcess):
                while child.is_running() and child.status() != psutil.STATUS_ZOMBIE:
                    if time.monotonic() > deadline:
                        self.fail("The task-owned child survived timeout cleanup.")
                    time.sleep(0.01)
            self.assertIsNotNone(worker.poll())
        finally:
            if worker.poll() is None:
                worker.kill()
                worker.communicate(timeout=5)
            if child is not None:
                with contextlib.suppress(psutil.NoSuchProcess):
                    child.kill()

    def test_unavailable_cleanup_support_cannot_start_worker(self) -> None:
        for error in (ImportError, PermissionError):
            with (
                self.subTest(error=error.__name__),
                patch.object(compatibility, "require_cleanup_support", side_effect=error),
                patch.object(compatibility.subprocess, "Popen") as spawn,
                self.assertRaises(error),
            ):
                compatibility.run_offline(self.root)
            spawn.assert_not_called()

    def test_cli_capability_failure_hides_raw_system_diagnostics(self) -> None:
        output = io.StringIO()
        with (
            patch.object(
                compatibility, "require_cleanup_support", side_effect=RuntimeError("private-error")
            ),
            patch.object(compatibility.subprocess, "Popen") as spawn,
            contextlib.redirect_stderr(output),
        ):
            status = compatibility.main(["--offline"])
        self.assertEqual(status, 2)
        spawn.assert_not_called()
        self.assertNotIn("private-error", output.getvalue())
        self.assertNotIn("Traceback", output.getvalue())

    def test_malformed_worker_output_returns_sanitized_failure(self) -> None:
        self.write_worker("print('private-worker-output')\n")
        report = compatibility.run_offline(self.root)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["steps"][0]["details"], {"error_code": "invalid_response"})
        self.assertNotIn("private-worker-output", json.dumps(report))

    def test_failed_report_is_saved_but_cli_returns_nonzero(self) -> None:
        self.report["status"] = "failed"
        self.report["steps"] = [compatibility.step("offline_fixture", False)]
        with (
            patch.object(compatibility, "ROOT", self.root),
            patch.object(compatibility, "run_offline", return_value=self.report),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            status = compatibility.main(
                ["--offline", "--output", "planning/evidence/m1-offline-failed.json"]
            )
        self.assertEqual(status, 1)
        saved = json.loads(
            (self.root / "planning/evidence/m1-offline-failed.json").read_text(encoding="ascii")
        )
        self.assertEqual(saved["status"], "failed")


if __name__ == "__main__":
    unittest.main()
