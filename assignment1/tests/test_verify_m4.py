"""Credential-free M4 verifier boundary tests; no doubles count as live evidence."""

from __future__ import annotations

import hashlib
import io
import json
import tempfile
import unittest
from contextlib import asynccontextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from langchain_core.messages import AIMessage
from pydantic import SecretStr

from app.settings import Settings
from scripts import verify_m4


class M4VerifierTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="a1-m4-verifier-test-")
        self.root = Path(self.temporary.name)
        (self.root / "planning/evidence").mkdir(parents=True)
        self.output = "planning/evidence/m4-behavior-test-20260930.json"
        self.private = "private-only-test-content"

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def invoke(self, *flags: str) -> tuple[int, str]:
        stream = io.StringIO()
        with redirect_stdout(stream), redirect_stderr(stream):
            code = verify_m4.main(list(flags), root=self.root, environment={})
        return code, stream.getvalue()

    def test_no_mode_split_or_ambiguous_mode_never_runs(self) -> None:
        for flags in (
            (),
            ("--offline",),
            ("--online", "--output", self.output),
            ("--online", "--offline", "--suite", "development", "--output", self.output),
        ):
            with self.subTest(flags=flags), patch.object(verify_m4, "run_probe") as run:
                with self.assertRaises(SystemExit):
                    self.invoke(*flags)
                run.assert_not_called()
        self.assertFalse((self.root / self.output).exists())

    def test_reserves_private_evidence_before_any_probe(self) -> None:
        for mode in ("offline", "online"):
            output = self.output.replace("-test-", "-" + mode + "-")

            def probe(root, environment, selected_mode, suite, output=output, mode=mode):
                target = root / output
                self.assertTrue(target.is_file())
                self.assertEqual(target.stat().st_mode & 0o777, 0o600)
                self.assertEqual((selected_mode, suite), (mode, "development"))
                report = verify_m4.base_report(selected_mode, suite)
                report["status"] = "passed"
                return report

            with patch.object(verify_m4, "run_probe", side_effect=probe):
                code, _ = self.invoke("--" + mode, "--suite", "development", "--output", output)
            self.assertEqual(code, 0)

    def test_immutable_evidence_and_unsafe_paths_prevent_any_probe(self) -> None:
        (self.root / self.output).write_text("Immutable evidence.\n")
        with patch.object(verify_m4, "run_probe") as run:
            code, _ = self.invoke("--online", "--suite", "development", "--output", self.output)
        self.assertEqual(code, 2)
        run.assert_not_called()
        self.assertEqual((self.root / self.output).read_text(), "Immutable evidence.\n")
        for name in (
            "/tmp/report.json",
            "planning/evidence/m4-behavior-no-date.json",
            "planning/evidence/../m4-behavior-test-20260930.json",
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                verify_m4.validate_output(self.root, name)

    def test_symlink_directory_and_target_rejected(self) -> None:
        target = self.root / self.output
        target.symlink_to(self.root / "missing")
        with self.assertRaises(ValueError):
            verify_m4.reserve_output(self.root, self.output)
        target.unlink()
        (self.root / "planning/evidence").rmdir()
        (self.root / "elsewhere").mkdir()
        (self.root / "planning/evidence").symlink_to(self.root / "elsewhere")
        with self.assertRaises(ValueError):
            verify_m4.reserve_output(self.root, self.output)

    def test_bad_suite_rejected_before_worker_or_provider(self) -> None:
        with (
            patch.object(verify_m4, "load_suite", side_effect=ValueError(self.private)),
            patch.object(verify_m4.subprocess, "Popen") as spawn,
        ):
            code, output = self.invoke(
                "--online", "--suite", "development", "--output", self.output
            )
        self.assertEqual(code, 1)
        spawn.assert_not_called()
        self.assertNotIn(self.private, output + (self.root / self.output).read_text())

    def test_environment_removes_ambient_control_and_fixes_budgets(self) -> None:
        ambient = {
            "OPENAI_API_KEY": self.private,
            "TAVILY_API_KEY": self.private,
            "OPENAI_BASE_URL": "https://untrusted.invalid",
            "HTTPS_PROXY": "https://proxy.invalid",
            "LANGSMITH_API_KEY": self.private,
            "LANGSMITH_TRACING": "true",
            "NODE_OPTIONS": "--inspect",
            "A1_MAX_MODEL_CALLS": "99",
            "OPEN_METEO_FORECAST_URL": "https://untrusted.invalid",
        }
        for mode in ("online", "offline"):
            child = verify_m4.child_environment(ambient, str(self.root), mode)
            for name in (
                "OPENAI_BASE_URL",
                "HTTPS_PROXY",
                "LANGSMITH_API_KEY",
                "NODE_OPTIONS",
                "OPEN_METEO_FORECAST_URL",
            ):
                self.assertNotIn(name, child)
            self.assertEqual(child["LANGSMITH_TRACING"], "false")
            self.assertEqual(child["A1_MAX_MODEL_CALLS"], "4")
            self.assertEqual(child["A1_MAX_TOOL_CALLS"], "3")
            self.assertEqual(child["A1_MAX_OUTPUT_TOKENS"], "512")
            self.assertEqual(child["A1_REQUEST_TIMEOUT_SECONDS"], "90")
            self.assertEqual("OPENAI_API_KEY" in child, mode == "online")
            self.assertEqual("TAVILY_API_KEY" in child, mode == "online")

    def test_offline_never_opens_gateway_or_provider(self) -> None:
        with (
            patch.object(verify_m4, "load_suite", return_value=[None] * 4),
            patch.object(verify_m4, "validate_freeze", return_value=None),
            patch.object(verify_m4, "identities", return_value={}),
            patch.object(verify_m4, "freeze_fingerprints", return_value={}),
            patch.object(verify_m4, "run_online") as online,
        ):
            report = verify_m4.run_worker(self.root, {}, "offline", "development")
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["chat_requests_started"], 0)
        self.assertTrue(report["cleanup_verified"])
        online.assert_not_called()

    def test_worker_partial_failure_preserves_case_but_not_exception_text(self) -> None:
        async def fail(root, environment, suite, report):
            report["chat_requests_started"] = 1
            report["cases"].append({"id": "partial", "status": "failed"})
            raise RuntimeError(self.private)

        with (
            patch.object(verify_m4, "load_suite", return_value=[None] * 4),
            patch.object(verify_m4, "validate_freeze", return_value=None),
            patch.object(verify_m4, "identities", return_value={}),
            patch.object(verify_m4, "freeze_fingerprints", return_value={}),
            patch.object(verify_m4, "run_online", side_effect=fail),
        ):
            report = verify_m4.run_worker(self.root, {}, "online", "development")
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["chat_requests_started"], 1)
        self.assertEqual(report["cases"][0]["id"], "partial")
        self.assertNotIn(self.private, json.dumps(report))

    def test_supervisor_rejects_malformed_and_nonzero_success_reports(self) -> None:
        passing = verify_m4.base_report("offline", "development")
        passing.update(status="passed", cleanup_verified=True, checks=[{"status": "passed"}])
        self.assertEqual(
            verify_m4.validate_worker_report(passing, "offline", "development", 0)["status"],
            "passed",
        )
        for candidate, code in (
            (passing, 1),
            (passing, 2),
            ([], 0),
            ({"status": "passed"}, 0),
            ({**passing, "cleanup_verified": False}, 0),
            ({**passing, "checks": []}, 0),
        ):
            with self.subTest(candidate=candidate, code=code), self.assertRaises(ValueError):
                verify_m4.validate_worker_report(candidate, "offline", "development", code)

    def test_supervisor_cleanup_failure_overrides_worker_success(self) -> None:
        passing = verify_m4.base_report("offline", "development")
        passing.update(status="passed", cleanup_verified=True, checks=[{"status": "passed"}])
        process = SimpleNamespace(
            pid=1234, returncode=0, communicate=lambda timeout: (json.dumps(passing).encode(), None)
        )
        with (
            patch.object(verify_m4, "load_suite", return_value=[None] * 4),
            patch.object(verify_m4, "validate_freeze", return_value=None),
            patch.object(verify_m4.subprocess, "Popen", return_value=process),
            patch.object(
                verify_m4.psutil,
                "Process",
                return_value=SimpleNamespace(children=lambda recursive=False: []),
            ),
            patch.object(verify_m4, "stop_worker"),
            patch.object(verify_m4, "cleanup_descendants", side_effect=RuntimeError(self.private)),
        ):
            report = verify_m4.run_probe(self.root, {}, "offline", "development")
        self.assertEqual(report["status"], "failed")
        self.assertFalse(report["supervisor_cleanup_verified"])
        self.assertEqual(report["error_code"], "cleanup_failed")
        self.assertNotIn(self.private, json.dumps(report))

    def test_freeze_requires_accepted_development_and_unchanged_sources(self) -> None:
        name = "planning/evidence/m4-runtime-freeze-20260930.json"
        hashes = {
            "source_sha256": {"main.py": "abc"},
            "dependency_sha256": {},
            "evaluator_sha256": {},
        }
        report = verify_m4.base_report("online", "development")
        report.update(
            status="passed",
            runtime_model="gpt-5.6-sol",
            evaluation_inputs=hashes,
            cleanup_verified=True,
            supervisor_cleanup_verified=True,
            chat_requests_started=4,
            checks=[{"status": "passed"}],
            cases=[{"status": "passed", "grade": {"passed": True, "criteria": {"grounded": True}}}]
            * 4,
        )
        target = self.root / self.output
        target.write_text(json.dumps(report))
        frozen = {
            "schema_version": 1,
            "milestone": "M4",
            "status": "frozen",
            "runtime_model": "gpt-5.6-sol",
            **hashes,
            "development_report": {
                "path": self.output,
                "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
            },
        }
        freeze_path = self.root / name
        freeze_path.write_text(json.dumps(frozen))
        with (
            patch.object(verify_m4, "load_freeze_reference", return_value=name),
            patch.object(verify_m4, "freeze_fingerprints", return_value=hashes),
        ):
            self.assertEqual(verify_m4.validate_freeze(self.root, "heldout")["path"], name)
            frozen["source_sha256"] = {"main.py": "changed"}
            freeze_path.write_text(json.dumps(frozen))
            with self.assertRaises(ValueError):
                verify_m4.validate_freeze(self.root, "heldout")
            frozen["source_sha256"] = hashes["source_sha256"]
            for mutation in (
                {"evaluation_inputs": {}},
                {"cases": []},
                {"supervisor_cleanup_verified": False},
                {"runtime_model": "gpt-5.4-mini-2026-03-17"},
            ):
                target.write_text(json.dumps({**report, **mutation}))
                frozen["development_report"]["sha256"] = hashlib.sha256(
                    target.read_bytes()
                ).hexdigest()
                freeze_path.write_text(json.dumps(frozen))
                with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                    verify_m4.validate_freeze(self.root, "heldout")


class M4ProductionBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_changed_heldout_model_rejected_before_gateway_or_provider(self) -> None:
        report = verify_m4.base_report("online", "heldout")
        report["freeze"] = {"runtime_model": "gpt-5.4-mini-2026-03-17"}
        settings = Settings(
            openai_key=SecretStr("offline-double"),
            max_output_tokens=512,
            max_tool_calls=3,
            max_model_calls=4,
            request_timeout_seconds=90,
        )
        with (
            patch.object(verify_m4, "load_suite", return_value=[]),
            patch("app.settings.load_settings", return_value=settings),
            patch("app.mcp_gateway.open_gateway") as gateway,
            patch("app.provider.OpenAIChatModel.create") as provider,
        ):
            with self.assertRaises(ValueError):
                await verify_m4.run_online(Path("."), {}, "heldout", report)
        gateway.assert_not_called()
        provider.assert_not_called()

    async def test_real_application_runs_four_isolated_chats_and_closes(self) -> None:
        gateway = SimpleNamespace(
            tools=[SimpleNamespace(name=name) for name in verify_m4.EXPECTED_TOOLS],
            invoke=AsyncMock(),
            inventory=lambda: [],
        )
        closed = []

        @asynccontextmanager
        async def open_double(*args, **kwargs):
            try:
                yield gateway
            finally:
                closed.append("gateway")

        model = SimpleNamespace(
            complete=AsyncMock(
                return_value=AIMessage(
                    content="Public answer.",
                    usage_metadata={"input_tokens": 5, "output_tokens": 3, "total_tokens": 8},
                )
            ),
            aclose=AsyncMock(),
        )
        cases = [
            SimpleNamespace(id=f"case-{i}", category="no_tool", query="Public query.")
            for i in range(4)
        ]
        report = verify_m4.base_report("online", "development")
        settings = Settings(
            openai_key=SecretStr("offline-double"),
            max_output_tokens=512,
            max_tool_calls=3,
            max_model_calls=4,
            request_timeout_seconds=90,
        )
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(verify_m4, "load_suite", return_value=cases),
            patch("app.settings.load_settings", return_value=settings),
            patch("app.mcp_gateway.open_gateway", side_effect=open_double),
            patch("app.provider.OpenAIChatModel.create", new=AsyncMock(return_value=model)),
            patch.object(verify_m4, "grade_case", return_value={"passed": True}),
        ):
            await verify_m4.run_online(Path(directory), {}, "development", report)
        self.assertEqual(report["chat_requests_started"], 4)
        self.assertTrue(all(case["status"] == "passed" for case in report["cases"]))
        self.assertTrue(all(case["usage"]["input_tokens"] == 5 for case in report["cases"]))
        self.assertTrue(report["cleanup_verified"])
        self.assertEqual(model.complete.await_count, 4)
        model.aclose.assert_awaited_once()
        self.assertEqual(closed, ["gateway"])
        # Each unique session sees a new user message, without prior test conversations.
        for call in model.complete.await_args_list:
            self.assertEqual(sum(message.type == "human" for message in call.args[0]), 1)


if __name__ == "__main__":
    unittest.main()


def test_regression_cli_runs_offline_without_current_heldout_freeze(tmp_path: Path) -> None:
    from shutil import copytree

    source = Path(__file__).resolve().parents[1]
    copytree(source / "evaluation", tmp_path / "evaluation")
    copytree(source / "data", tmp_path / "data")
    (tmp_path / "planning/evidence").mkdir(parents=True)
    output = "planning/evidence/m4-behavior-regression-contract-20260930.json"
    with patch.object(verify_m4, "run_probe") as probe:
        probe.return_value = verify_m4.base_report("offline", "regression")
        probe.return_value["status"] = "passed"
        assert (
            verify_m4.main(
                ["--offline", "--suite", "regression", "--output", output],
                root=tmp_path,
                environment={},
            )
            == 0
        )
    assert probe.call_args.args[3] == "regression"
    assert verify_m4.validate_freeze(tmp_path, "regression") is None
    saved = json.loads((tmp_path / output).read_text())
    assert saved["suite"] == "regression" and saved["mode"] == "offline"
