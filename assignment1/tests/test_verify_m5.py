"""Offline M5 acceptance-runner controls; no test performs a provider call."""

from __future__ import annotations

import io
import json
import subprocess
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import httpx

from scripts import verify_m5


class M5VerifierTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="a1-m5-verifier-test-")
        self.root = Path(self.temp.name)
        (self.root / "planning/evidence").mkdir(parents=True)
        (self.root / "data/notes").mkdir(parents=True)
        (self.root / "data/notes" / verify_m5.NOTE).write_text(verify_m5.QUOTE + "\n")
        self.output = "planning/evidence/m5-native-test-20260930.json"
        self.private = "private-only-test-content"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def invoke(self, *flags):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            code = verify_m5.main(list(flags), root=self.root, environment={})
        return code, output.getvalue()

    def test_explicit_mode_and_new_output_required_before_any_execution(self) -> None:
        for flags in (
            (),
            ("--online",),
            ("--output", self.output),
            ("--offline", "--online", "--output", self.output),
        ):
            with self.subTest(flags=flags), patch.object(verify_m5, "run_probe") as run:
                with self.assertRaises(SystemExit):
                    self.invoke(*flags)
                run.assert_not_called()

    def test_private_output_reserved_before_execution_and_never_overwritten(self) -> None:
        def run(root, environment, mode):
            self.assertEqual((root / self.output).stat().st_mode & 0o777, 0o600)
            report = verify_m5.base_report(mode)
            report["status"] = "passed"
            return report

        with patch.object(verify_m5, "run_probe", side_effect=run) as probe:
            self.assertEqual(self.invoke("--offline", "--output", self.output)[0], 0)
            original = (self.root / self.output).read_bytes()
            self.assertEqual(self.invoke("--online", "--output", self.output)[0], 2)
        self.assertEqual(probe.call_count, 1)
        self.assertEqual((self.root / self.output).read_bytes(), original)

    def test_bad_output_and_symlinks_cannot_launch_worker(self) -> None:
        for name in (
            "/tmp/report.json",
            "planning/evidence/m5-native-no-date.json",
            "planning/evidence/../m5-native-test-20260930.json",
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                verify_m5.validate_output(self.root, name)
        target = self.root / self.output
        target.symlink_to(self.root / "absent")
        with self.assertRaises(ValueError):
            verify_m5.reserve_output(self.root, self.output)
        target.unlink()
        (self.root / "planning/evidence").rmdir()
        (self.root / "elsewhere").mkdir()
        (self.root / "planning/evidence").symlink_to(self.root / "elsewhere")
        with self.assertRaises(ValueError):
            verify_m5.reserve_output(self.root, self.output)

    def test_bad_fixture_rejected_before_worker_and_exception_text_not_saved(self) -> None:
        (self.root / "data/notes" / verify_m5.NOTE).write_text(self.private)
        with patch.object(verify_m5.subprocess, "Popen") as spawn:
            code, text = self.invoke("--online", "--output", self.output)
        self.assertEqual(code, 1)
        spawn.assert_not_called()
        self.assertNotIn(self.private, text + (self.root / self.output).read_text())

    def test_environment_removes_ambient_routes_tracing_and_budget_overrides(self) -> None:
        ambient = {
            "OPENAI_API_KEY": self.private,
            "TAVILY_API_KEY": self.private,
            "OPENAI_BASE_URL": "https://untrusted.invalid",
            "NODE_OPTIONS": "--inspect",
            "HTTP_PROXY": "https://untrusted.invalid",
            "LANGSMITH_API_KEY": self.private,
            "A1_MAX_MODEL_CALLS": "999",
            "LANGSMITH_TRACING": "true",
        }
        for mode in ("offline", "online"):
            child = verify_m5.child_environment(ambient, str(self.root), mode, 1234)
            self.assertEqual(child["HOST"], "127.0.0.1")
            self.assertEqual(child["PORT"], "1234")
            self.assertEqual(child["A1_MAX_MODEL_CALLS"], "4")
            self.assertEqual(child["A1_MAX_TOOL_CALLS"], "3")
            self.assertEqual(child["A1_MAX_OUTPUT_TOKENS"], "512")
            self.assertEqual(child["A1_REQUEST_TIMEOUT_SECONDS"], "90")
            self.assertEqual(child["LANGSMITH_TRACING"], "false")
            for name in ("OPENAI_BASE_URL", "NODE_OPTIONS", "HTTP_PROXY", "LANGSMITH_API_KEY"):
                self.assertNotIn(name, child)
            self.assertEqual("OPENAI_API_KEY" in child, mode == "online")
            self.assertEqual("TAVILY_API_KEY" in child, mode == "online")

    def test_offline_has_no_service_or_provider_startup(self) -> None:
        with (
            patch.object(verify_m5, "identities", return_value={}),
            patch.object(verify_m5, "run_online") as online,
        ):
            report = verify_m5.run_worker(self.root, {}, "offline")
        online.assert_not_called()
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["chat_requests_started"], 0)
        self.assertTrue(report["cleanup_verified"])
        self.assertNotIn("query", json.dumps(report))

    def test_plan_interleaves_distinct_sessions_and_keeps_markers_transient(self) -> None:
        cases = verify_m5.plan(self.root)
        self.assertEqual(len(cases), 10)
        self.assertEqual(cases[4].session, cases[6].session)
        self.assertEqual(cases[6].session, cases[9].session)
        self.assertEqual(cases[5].session, cases[7].session)
        self.assertNotEqual(cases[4].session, cases[5].session)
        self.assertNotEqual(cases[4].expected, cases[5].expected)
        self.assertNotIn(cases[8].session, [case.session for case in cases[:8]])
        self.assertEqual(cases[9].expected, cases[6].query)
        self.assertNotIn(cases[4].expected, repr(cases))
        self.assertNotIn(cases[4].session, repr(cases))

    def state(self):
        return verify_m5.ProbeState(time.monotonic() + 10, instance_id=str(uuid4()))

    def response(self, state, answer, *, status=200, identifier=None):
        return httpx.Response(
            status,
            json={"response": answer},
            headers={
                "X-Instance-ID": state.instance_id,
                "X-Request-ID": identifier or str(uuid4()),
            },
        )

    def chat_with(self, state, case, response):
        with httpx.Client(
            base_url="http://127.0.0.1", transport=httpx.MockTransport(lambda _: response)
        ) as client:
            return verify_m5.chat(client, state, case)

    def test_chat_checks_content_success_contract_and_identity(self) -> None:
        case = verify_m5.plan(self.root)[0]
        state = self.state()
        reply = self.response(state, "42")
        check = self.chat_with(state, case, reply)
        self.assertEqual(check["status"], "passed")
        self.assertEqual(state.model_requests_started, 1)
        with self.assertRaises(ValueError):
            self.chat_with(state, case, reply)
        for answer, status in (("41", 200), ("42", 500), ("", 200)):
            state = self.state()
            with self.subTest(answer=answer, status=status):
                self.assertEqual(
                    self.chat_with(state, case, self.response(state, answer, status=status))[
                        "status"
                    ],
                    "failed",
                )

    def test_failed_memory_content_or_isolation_never_passes(self) -> None:
        cases = verify_m5.plan(self.root)
        for index in (4, 5, 6, 7, 8, 9):
            state = self.state()
            self.assertEqual(
                self.chat_with(state, cases[index], self.response(state, cases[index].expected))[
                    "status"
                ],
                "passed",
            )
            state = self.state()
            self.assertEqual(
                self.chat_with(
                    state,
                    cases[index],
                    self.response(state, cases[4].expected + " additional text"),
                )["status"],
                "failed",
            )

    def test_file_and_search_require_specific_transient_content(self) -> None:
        cases = verify_m5.plan(self.root)
        good = {
            1: verify_m5.QUOTE + " " + verify_m5.NOTE,
            2: "See https://fastapi.tiangolo.com/tutorial/body/ for Pydantic request bodies.",
            3: "2026-09-30 maximum 23, minimum 13 degrees Celsius; Open-Meteo.",
        }
        for index, answer in good.items():
            for content, expected in ((answer, "passed"), ("Invented result", "failed")):
                state = self.state()
                with self.subTest(index=index, content=content):
                    self.assertEqual(
                        self.chat_with(state, cases[index], self.response(state, content))[
                            "status"
                        ],
                        expected,
                    )

    def test_ten_chat_and_response_bounds_apply_before_further_processing(self) -> None:
        state = self.state()
        state.model_requests_started = 10
        with httpx.Client(
            transport=httpx.MockTransport(lambda _: self.fail("Network forbidden"))
        ) as client:
            with self.assertRaises(ValueError):
                verify_m5.chat(client, state, verify_m5.plan(self.root)[0])
        state = self.state()
        with self.assertRaises(ValueError):
            self.chat_with(
                state,
                verify_m5.plan(self.root)[0],
                httpx.Response(200, content=b"x" * (verify_m5.MAX_RESPONSE_BYTES + 1)),
            )

    def test_weather_diagnostics_identify_missing_component_without_retaining_answer(self) -> None:
        case = verify_m5.plan(self.root)[3]
        self.assertIn("YYYY-MM-DD", case.query)
        self.assertIn("local forecast date", case.query)
        self.assertIn("source URL", case.query)
        components = {
            "weather_date_iso_present": "2026-09-30",
            "weather_celsius_present": "maximum 23, minimum 13 degrees Celsius",
            "weather_source_present": "Open-Meteo https://open-meteo.com/",
        }
        for missing in (None, *components):
            answer = "; ".join(value for key, value in components.items() if key != missing)
            answer += "; " + self.private
            state = self.state()
            check = self.chat_with(state, case, self.response(state, answer))
            with self.subTest(missing=missing):
                self.assertEqual(check["status"], "passed" if missing is None else "failed")
                for key in components:
                    self.assertIs(check["details"][key], key != missing)
                self.assertNotIn(self.private, json.dumps(check))
                self.assertNotIn("2026-09-30", json.dumps(check))
                self.assertNotIn("https://open-meteo.com/", json.dumps(check))
        state = self.state()
        malformed = self.chat_with(state, case, self.response(state, None))
        self.assertEqual(malformed["status"], "failed")
        self.assertTrue(all(malformed["details"][key] is False for key in components))

    def runtime_fixture(self):
        cases = verify_m5.plan(self.root)
        state = self.state()
        state.model_requests_started = 10
        state.model_request_ids = [str(uuid4()) for _ in cases]
        invalid = [str(uuid4()) for _ in range(7)]
        state.request_ids = invalid + state.model_request_ids
        records = []
        for identifier in invalid:
            records.append(
                {
                    "event": "request_finished",
                    "instance_id": state.instance_id,
                    "request_id": identifier,
                    "status_code": 422,
                    "tool_names": [],
                    "tool_events": [],
                    "tool_calls": 0,
                    "model_calls": 0,
                    "input_tokens": None,
                    "output_tokens": None,
                }
            )
        for case, identifier in zip(cases, state.model_request_ids, strict=True):
            records.append(
                {
                    "event": "request_finished",
                    "instance_id": state.instance_id,
                    "request_id": identifier,
                    "status_code": 200,
                    "tool_names": list(case.tools),
                    "tool_calls": len(case.tools),
                    "model_calls": len(case.tools) + 1,
                    "input_tokens": 25,
                    "output_tokens": 10,
                    "model": "gpt-5.6-sol",
                    "private_field": self.private,
                    "tool_events": [
                        {
                            "name": tool,
                            "success": True,
                            "error_code": None,
                            "private_field": self.private,
                        }
                        for tool in case.tools
                    ],
                }
            )
        logs = self.root / ".artifacts/runtime-logs"
        logs.mkdir(parents=True, exist_ok=True)
        return state, cases, records, logs / "events.jsonl"

    def write_records(self, target, records):
        target.write_text("\n".join(json.dumps(item) for item in records))

    def test_runtime_correlates_each_success_tool_usage_and_validation_without_private_fields(
        self,
    ) -> None:
        state, cases, records, target = self.runtime_fixture()
        self.write_records(target, records)
        evidence = verify_m5.runtime_evidence(self.root, state, cases)
        self.assertTrue(evidence["all_case_tools_correlated"])
        self.assertTrue(evidence["all_three_servers_used"])
        self.assertTrue(evidence["validation_usage_zero"])
        self.assertTrue(evidence["usage_available"])
        self.assertEqual(evidence["model_calls"], 14)
        self.assertEqual(evidence["tool_calls"], 4)
        self.assertEqual(evidence["input_tokens"], 250)
        self.assertNotIn(self.private, json.dumps(evidence))
        self.assertNotIn(state.model_request_ids[0], json.dumps(evidence))

    def test_runtime_missing_failed_duplicate_or_paid_invalid_requests_cannot_pass(self) -> None:
        state, cases, records, target = self.runtime_fixture()
        for index, update, criterion in (
            (0, {"model_calls": 1}, "validation_usage_zero"),
            (7, {"status_code": 502}, "all_case_tools_correlated"),
            (8, {"tool_calls": 0}, "all_case_tools_correlated"),
            (8, {"tool_calls": 4}, "all_case_tools_correlated"),
            (9, {"model_calls": 5}, "all_case_tools_correlated"),
            (10, {"model_calls": 2}, "all_case_tools_correlated"),
            (11, {"output_tokens": None}, "usage_available"),
            (11, {"output_tokens": 513}, "all_case_tools_correlated"),
        ):
            changed = [dict(item) for item in records]
            changed[index].update(update)
            self.write_records(target, changed)
            with self.subTest(update=update):
                self.assertFalse(verify_m5.runtime_evidence(self.root, state, cases)[criterion])
        for missing in (7, 11, 16):
            self.write_records(target, records[:missing] + records[missing + 1 :])
            evidence = verify_m5.runtime_evidence(self.root, state, cases)
            self.assertFalse(evidence["all_requests_correlated"])
            self.assertFalse(evidence["all_case_tools_correlated"])
            self.assertIsNone(evidence["model_calls"])
            self.assertEqual(
                [item["name"] for item in evidence["cases"]],
                [case.name for index, case in enumerate(cases) if index != missing - 7],
            )
        self.write_records(target, records + [records[-1]])
        with self.assertRaises(ValueError):
            verify_m5.runtime_evidence(self.root, state, cases)

    def test_runtime_failed_tool_metadata_and_log_symlink_are_rejected(self) -> None:
        state, cases, records, target = self.runtime_fixture()
        records[8]["tool_events"][0]["success"] = False
        self.write_records(target, records)
        self.assertFalse(
            verify_m5.runtime_evidence(self.root, state, cases)["all_case_tools_correlated"]
        )
        target.unlink()
        target.symlink_to(self.root / "absent")
        with self.assertRaises(ValueError):
            verify_m5.runtime_evidence(self.root, state, cases)

    def test_partial_worker_failure_keeps_counts_and_sanitizes_errors(self) -> None:
        def fail(root, environment, report):
            report["chat_requests_started"] = 1
            raise RuntimeError(self.private)

        with (
            patch.object(verify_m5, "identities", return_value={}),
            patch.object(verify_m5, "run_online", side_effect=fail),
        ):
            report = verify_m5.run_worker(self.root, {}, "online")
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["chat_requests_started"], 1)
        self.assertNotIn(self.private, json.dumps(report))

    def passing_report(self, mode="offline"):
        report = verify_m5.base_report(mode)
        names = verify_m5.ONLINE_CHECKS if mode == "online" else ("native_plan_and_controls",)
        report.update(
            status="passed",
            cleanup_verified=True,
            checks=[{"name": name, "status": "passed"} for name in names],
        )
        if mode == "online":
            state, cases, records, target = self.runtime_fixture()
            self.write_records(target, records)
            report["runtime_usage"] = verify_m5.runtime_evidence(self.root, state, cases)
            report["chat_requests_started"] = 10
        return report

    def test_worker_report_requires_substantiated_success(self) -> None:
        passing = self.passing_report()
        self.assertEqual(
            verify_m5.validate_worker_report(passing, "offline", 0)["status"], "passed"
        )
        for candidate, code in (
            (passing, 1),
            ([], 0),
            ({"status": "passed"}, 0),
            ({**passing, "cleanup_verified": False}, 0),
            ({**passing, "checks": []}, 0),
            ({**passing, "chat_requests_started": 1}, 0),
        ):
            with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                verify_m5.validate_worker_report(candidate, "offline", code)
        online = self.passing_report("online")
        self.assertEqual(verify_m5.validate_worker_report(online, "online", 0)["status"], "passed")
        for update in (
            {"cases": []},
            {"matched_request_count": 16},
            {"model_calls": 0},
            {"output_tokens": 99999},
            {"model": None},
        ):
            candidate = {**online, "runtime_usage": {**online["runtime_usage"], **update}}
            with self.subTest(update=update), self.assertRaises(ValueError):
                verify_m5.validate_worker_report(candidate, "online", 0)
        for checks in (online["checks"][:-1], online["checks"] + [online["checks"][0]]):
            with self.subTest(checks=checks), self.assertRaises(ValueError):
                verify_m5.validate_worker_report({**online, "checks": checks}, "online", 0)

    def test_supervisor_invalid_report_timeout_and_cleanup_failure_fail_closed(self) -> None:
        for failure in ("invalid_report", "timeout", "cleanup"):
            process = SimpleNamespace(pid=12345, returncode=0, wait=lambda timeout: 0)

            def spawn(*args, failure=failure, process=process, **kwargs):
                kwargs["stdout"].write(
                    json.dumps(self.passing_report()).encode()
                    if failure != "invalid_report"
                    else b"[]"
                )
                return process

            with (
                self.subTest(failure=failure),
                patch.object(verify_m5.subprocess, "Popen", side_effect=spawn),
                patch.object(
                    verify_m5.psutil,
                    "Process",
                    return_value=SimpleNamespace(children=lambda recursive=False: []),
                ),
                patch.object(verify_m5, "stop_worker") as stop,
                patch.object(
                    verify_m5,
                    "cleanup_descendants",
                    side_effect=RuntimeError(self.private) if failure == "cleanup" else None,
                ),
            ):
                if failure == "timeout":
                    with patch.object(
                        verify_m5, "timeout_remaining", side_effect=TimeoutError(self.private)
                    ):
                        report = verify_m5.run_probe(self.root, {}, "offline")
                else:
                    report = verify_m5.run_probe(self.root, {}, "offline")
            self.assertEqual(report["status"], "failed")
            self.assertEqual(report["supervisor_cleanup_verified"], failure != "cleanup")
            stop.assert_called_once_with(process)
            self.assertNotIn(self.private, json.dumps(report))

    def test_shutdown_requires_real_marker_and_always_cleans_owned_processes(self) -> None:
        for content, timed_out, expected in (
            (b"Application shutdown complete.", False, True),
            (b"Server still running", False, False),
            (b"Application shutdown complete.", True, False),
        ):
            process = SimpleNamespace(
                pid=12345,
                returncode=0,
                poll=lambda: None,
                terminate=lambda: None,
                wait=lambda timeout: 0,
            )
            if timed_out:

                def timeout(timeout):
                    raise subprocess.TimeoutExpired("public-command", timeout)

                process.wait = timeout
            with (
                patch.object(
                    verify_m5.psutil,
                    "Process",
                    return_value=SimpleNamespace(children=lambda recursive=False: []),
                ),
                patch.object(verify_m5, "stop_worker") as stop,
                patch.object(verify_m5, "cleanup_descendants") as descendants,
            ):
                actual = verify_m5.stop_service(process, io.BytesIO(content))
            self.assertEqual(actual, expected)
            stop.assert_called_once_with(process)
            descendants.assert_called_once_with([])

    def test_crashed_process_with_shutdown_text_does_not_pass(self) -> None:
        process = SimpleNamespace(pid=12345, returncode=1, poll=lambda: 1)
        with patch.object(verify_m5, "stop_worker"), patch.object(verify_m5, "cleanup_descendants"):
            self.assertFalse(
                verify_m5.stop_service(process, io.BytesIO(b"Application shutdown complete."))
            )


ASSIGNMENT = Path(__file__).resolve().parents[1]
CONTAINER_OUTPUT = "planning/evidence/m5c-container-test-20261002.json"
BUILD_INPUTS = (
    "Dockerfile",
    ".dockerignore",
    "uv.lock",
    "package-lock.json",
    ".node-version",
    ".python-version",
)


class M5CContainerTests(unittest.TestCase):
    """Container acceptance controls with labeled Docker doubles; no daemon or provider."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="a1-m5c-verifier-test-")
        self.root = Path(self.temp.name)
        (self.root / "planning/evidence").mkdir(parents=True)
        for name in BUILD_INPUTS:
            (self.root / name).write_bytes((ASSIGNMENT / name).read_bytes())
        self.private = "private-only-test-credential-value"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def invoke(self, *flags):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            code = verify_m5.main(list(flags), root=self.root, environment={})
        return code, output.getvalue()

    def mutate(self, name: str, old: str, new: str) -> None:
        path = self.root / name
        text = path.read_text()
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1))

    def test_repository_dockerfile_satisfies_the_contract(self) -> None:
        contract = verify_m5.dockerfile_contract(ASSIGNMENT)
        self.assertTrue(contract and all(contract.values()), contract)

    def test_contract_rejects_each_unsafe_change(self) -> None:
        variants = (
            ("non_root_numeric_user", "Dockerfile", "USER 10001:10001", "USER root"),
            ("no_whole_context_copy", "Dockerfile", "COPY app ./app", "COPY . ."),
            (
                "base_images_pinned_by_digest",
                "Dockerfile",
                "python:3.13.15-slim@",
                "python:3.13-slim@",
            ),
            (
                "no_package_manager_in_runtime",
                "Dockerfile",
                "COPY data ./data",
                "RUN npm install x",
            ),
            ("no_credential_settings", "Dockerfile", "HOST=0.0.0.0", "OPENAI_API_KEY=x"),
            ("exec_form_command", "Dockerfile", 'CMD ["python", "main.py"]', "CMD python main.py"),
            ("init_entrypoint", "Dockerfile", 'ENTRYPOINT ["/usr/bin/tini", "--"]\n', ""),
            (
                "no_package_manager_in_runtime",
                "Dockerfile",
                "COPY app ./app",
                "RUN apt-get install x",
            ),
            ("dockerignore_guards", ".dockerignore", "**/.env\n", "\n"),
            ("locked_dependency_installs", "Dockerfile", "uv sync --locked --no-dev", "uv sync"),
        )
        for flag, name, old, new in variants:
            with self.subTest(flag=flag):
                original = (self.root / name).read_bytes()
                self.mutate(name, old, new)
                self.assertFalse(verify_m5.dockerfile_contract(self.root)[flag])
                (self.root / name).write_bytes(original)

    def test_scan_counts_env_files_and_values_across_read_chunks(self) -> None:
        import tarfile

        archive = io.BytesIO()
        boundary = (1 << 20) - 5
        with tarfile.open(fileobj=archive, mode="w") as tar:
            for name, data in (
                ("app/.env", b"placeholder"),
                ("big.bin", b"x" * boundary + self.private.encode() + b"y" * 10),
                ("clean.txt", b"public text"),
            ):
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        archive.seek(0)
        summary = verify_m5.scan_archive(archive, [self.private, ""])
        self.assertEqual(
            summary,
            {
                "files_scanned": 3,
                "bytes_scanned": 11 + boundary + len(self.private) + 10 + 11,
                "env_files": 1,
                "secret_matches": 1,
                "secrets_checked": 1,
            },
        )

    def test_credential_values_reach_docker_only_through_its_environment(self) -> None:
        ambient = {
            "PATH": "/usr/bin",
            "HOME": "/home/test",
            "DOCKER_CONTEXT": "desktop-linux",
            "OPENAI_API_KEY": self.private,
            "HTTP_PROXY": "https://untrusted.invalid",
        }
        environment = verify_m5.docker_environment(ambient)
        self.assertEqual(set(environment), {"PATH", "HOME", "DOCKER_CONTEXT"})
        calls = []
        with patch.object(
            verify_m5, "docker", side_effect=lambda args, env, **_: calls.append((args, env))
        ):
            verify_m5.started_container(
                "csci599-a1:test",
                {**environment, "OPENAI_API_KEY": self.private},
                verify_m5.online_settings(),
                network=None,
                publish=True,
            )
        arguments, docker_env = calls[0]
        self.assertIn("127.0.0.1::9090", arguments)
        self.assertNotIn(self.private, " ".join(arguments))
        self.assertEqual(docker_env["OPENAI_API_KEY"], self.private)
        for name in ("OPENAI_API_KEY", "TAVILY_API_KEY", "OPENAI_MODEL"):
            self.assertIn(name, arguments)
        self.assertIn("PORT=9090", arguments)
        for flag in ("--read-only", "--cap-drop", "--memory"):
            self.assertIn(flag, arguments)

    def test_online_settings_are_a_valid_runtime_configuration(self) -> None:
        from app.settings import load_settings

        environment = {"PORT": "9090"}
        for setting in verify_m5.online_settings():
            name, _, value = setting.partition("=")
            environment[name] = value or "synthetic-test-value"
        environment["OPENAI_MODEL"] = "gpt-5.6-sol"
        settings = load_settings(self.root, environment)
        self.assertEqual(
            (settings.model_timeout_seconds, settings.request_timeout_seconds), (45, 90)
        )
        self.assertEqual((settings.max_model_calls, settings.max_tool_calls), (4, 3))

    def test_process_listing_requires_non_root_service_and_both_servers(self) -> None:
        listing = (
            "UID PID ARGS\n"
            "10001 1 /usr/bin/tini -- python main.py\n"
            "10001 7 python main.py\n"
            "10001 9 /usr/local/bin/node /app/node_modules/@modelcontextprotocol/"
            "server-filesystem/dist/index.js /tmp/a1-mcp-runtime-x/notes\n"
            "10001 20 /usr/local/bin/node /app/node_modules/open-meteo-mcp-server/dist/index.js\n"
        )
        parsed = verify_m5.parse_processes(listing)
        self.assertEqual(parsed["process_count"], 4)
        self.assertTrue(
            all(value is True for key, value in parsed.items() if key != "process_count")
        )
        self.assertFalse(
            verify_m5.parse_processes(listing.replace("10001 7 python", "0 7 python"))[
                "all_non_root"
            ]
        )
        self.assertFalse(
            verify_m5.parse_processes("UID PID ARGS\n10001 7 python main.py\n")["weather_server"]
        )

    def test_graceful_shutdown_needs_exit_zero_message_and_grace_period(self) -> None:
        good = {
            "exit_code": 0,
            "oom_killed": False,
            "shutdown_message": True,
            "shutdown_seconds": 0.5,
        }
        self.assertTrue(verify_m5.graceful(good))
        self.assertTrue(verify_m5.graceful({**good, "exit_code": 143}))
        for change in (
            {"exit_code": 137},
            {"oom_killed": True},
            {"shutdown_message": False},
            {"shutdown_seconds": 20.0},
        ):
            with self.subTest(change=change):
                self.assertFalse(verify_m5.graceful({**good, **change}))

    def test_contract_mode_writes_a_passing_report_without_source_digests(self) -> None:
        with patch.object(verify_m5, "docker") as docker:
            code, text = self.invoke("--container-contract", "--output", CONTAINER_OUTPUT)
        docker.assert_not_called()
        self.assertEqual(code, 0, text)
        report = json.loads((self.root / CONTAINER_OUTPUT).read_text())
        self.assertEqual((report["milestone"], report["status"]), ("M5C", "passed"))
        self.assertEqual([item["name"] for item in report["checks"]], ["dockerfile_contract"])
        self.assertNotIn("api.py", json.dumps(report))

    def test_container_modes_need_their_own_output_and_a_valid_image(self) -> None:
        self.assertEqual(
            self.invoke(
                "--container-contract", "--output", "planning/evidence/m5-native-x-20261002.json"
            )[0],
            2,
        )
        with patch.object(verify_m5, "docker") as docker:
            code, _ = self.invoke("--container", "Bad Image!", "--output", CONTAINER_OUTPUT)
        self.assertEqual(code, 1)
        docker.assert_not_called()
        report = json.loads((self.root / CONTAINER_OUTPUT).read_text())
        self.assertEqual(report["checks"][-1]["name"], "container_execution")

    def test_failed_image_checks_prevent_any_paid_container_run(self) -> None:
        failed = [
            verify_m5.result("image_runtime_identity", False),
            verify_m5.result("image_contents", True),
        ]
        passed = verify_m5.result("check", True)
        with (
            patch.object(
                verify_m5,
                "configured_credentials",
                return_value={
                    "OPENAI_API_KEY": self.private,
                    "TAVILY_API_KEY": self.private,
                    "OPENAI_MODEL": "gpt-5.6-sol",
                },
            ),
            patch.object(verify_m5, "image_identity", return_value={}),
            patch.object(verify_m5, "image_checks", return_value=failed),
            patch.object(verify_m5, "secret_scan", return_value=passed),
            patch.object(verify_m5, "offline_startup", return_value=passed),
            patch.object(verify_m5, "remote_outage", return_value=passed),
            patch.object(verify_m5, "early_sigterm", return_value=passed),
            patch.object(verify_m5, "run_container_online") as online,
        ):
            report = verify_m5.run_container_mode(self.root, {}, "container", "csci599-a1:test")
        online.assert_not_called()
        self.assertEqual(report["status"], "failed")
        self.assertNotIn(self.private, json.dumps(report))


class M6LiveTests(unittest.TestCase):
    """Live acceptance controls with gcloud and HTTP doubles; no cloud or provider call."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="a1-m6-verifier-test-")
        self.root = Path(self.temp.name)
        (self.root / "planning/evidence").mkdir(parents=True)
        self.private = "private-only-test-credential-value"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_bad_url_or_project_stops_before_any_cloud_or_http_call(self) -> None:
        good = "https://csci599-a1-abc123-uw.a.run.app"
        for url, project in (
            ("http://csci599-a1-abc123-uw.a.run.app", "csci599-assignment1-510707"),
            (good + "/chat", "csci599-assignment1-510707"),
            ("https://example.com", "csci599-assignment1-510707"),
            (good, "Bad Project!"),
            (good, ""),
        ):
            with (
                self.subTest(url=url, project=project),
                patch.object(verify_m5.subprocess, "run") as run,
                patch.object(verify_m5.httpx, "Client") as client,
            ):
                report = verify_m5.run_live(self.root, {"GCP_PROJECT_ID": project}, url)
                run.assert_not_called()
                client.assert_not_called()
            self.assertEqual(report["status"], "failed")
            self.assertEqual(report["checks"][-1]["name"], "live_execution")

    def test_gcloud_environment_excludes_credentials(self) -> None:
        environment = verify_m5.gcloud_environment(
            {
                "PATH": "/usr/bin",
                "HOME": "/home/test",
                "CLOUDSDK_CONFIG": "/home/test/.config/gcloud",
                "OPENAI_API_KEY": self.private,
                "TAVILY_API_KEY": self.private,
            }
        )
        self.assertEqual(set(environment), {"PATH", "HOME", "CLOUDSDK_CONFIG"})

    def test_logged_float_integers_are_restored(self) -> None:
        value = {"status_code": 200.0, "tool_events": [{"duration_ms": 12.0}], "rate": 0.5}
        self.assertEqual(
            verify_m5.integral(value),
            {"status_code": 200, "tool_events": [{"duration_ms": 12}], "rate": 0.5},
        )
        self.assertIs(type(verify_m5.integral(200.0)), int)

    def test_unfamiliar_rows_need_capability_success_and_correlation(self) -> None:
        def record(request_id, names, success=True):
            return json.dumps(
                {
                    "instance_id": "instance",
                    "request_id": request_id,
                    "tool_names": names,
                    "tool_events": [{"name": name, "success": success} for name in names],
                    "model_calls": len(names) + 1,
                    "input_tokens": 10,
                    "output_tokens": 5,
                }
            )

        lines = [
            record("a", []),
            record("b", ["tavily_search", "tavily_search"]),
            record("c", ["weather_geocode_location"], success=False),
            record("d", ["filesystem_read_text_file"]),
            json.dumps({"instance_id": "other", "request_id": "e", "tool_names": []}),
        ]
        rows = [
            {"name": n, "request_id": r, "expected_tools": t, "status_code": 200, "http_ok": True}
            for n, r, t in (
                ("no_tool", "a", []),
                ("extra_search_allowed", "b", ["tavily_search"]),
                ("failed_tool", "c", ["weather_geocode_location"]),
                ("forced_tool", "d", []),
                ("other_instance", "e", []),
            )
        ]
        verify_m5.unfamiliar_evidence(lines, "instance", rows)
        self.assertEqual([row["passed"] for row in rows], [True, True, False, False, False])
        self.assertTrue(all("request_id" not in row for row in rows))

    def test_live_limits_relax_only_model_rounds_and_output_cap(self) -> None:
        row = {
            "status_code": 200,
            "tool_names": ["tavily_search"],
            "tool_calls": 1,
            "model_calls": 6,
            "all_tools_succeeded": True,
            "input_tokens": 100,
            "output_tokens": 9000,
        }
        self.assertFalse(verify_m5.valid_case_usage(row, "official_search"))
        self.assertTrue(verify_m5.valid_case_usage(row, "official_search", verify_m5.LIVE_LIMITS))
        wrong_path = {**row, "tool_names": ["tavily_search", "tavily_search"], "tool_calls": 2}
        self.assertFalse(
            verify_m5.valid_case_usage(wrong_path, "official_search", verify_m5.LIVE_LIMITS)
        )

    def test_live_route_accepts_only_consecutive_repeats_of_the_expected_tools(self) -> None:
        base = {
            "status_code": 200,
            "model_calls": 4,
            "all_tools_succeeded": True,
            "input_tokens": 100,
            "output_tokens": 50,
        }

        def usage(names):
            return {**base, "tool_names": names, "tool_calls": len(names)}

        search = usage(["tavily_search", "tavily_search"])
        self.assertFalse(
            verify_m5.valid_case_usage(search, "official_search", verify_m5.LIVE_LIMITS)
        )
        self.assertTrue(
            verify_m5.valid_case_usage(
                search, "official_search", verify_m5.LIVE_LIMITS, exact_route=False
            )
        )
        for name, names in (
            ("official_search", ["tavily_search", "filesystem_read_text_file"]),
            ("weather_chain", ["weather_get_forecast", "weather_geocode_location"]),
            (
                "weather_chain",
                ["weather_geocode_location", "weather_get_forecast", "weather_geocode_location"],
            ),
            ("no_tool_arithmetic", ["tavily_search"]),
        ):
            with self.subTest(names=names):
                self.assertFalse(
                    verify_m5.valid_case_usage(
                        usage(names), name, verify_m5.LIVE_LIMITS, exact_route=False
                    )
                )
        repeated_geocode = usage(
            ["weather_geocode_location", "weather_geocode_location", "weather_get_forecast"]
        )
        self.assertTrue(
            verify_m5.valid_case_usage(
                repeated_geocode, "weather_chain", verify_m5.LIVE_LIMITS, exact_route=False
            )
        )
        failed = {**search, "all_tools_succeeded": False}
        self.assertFalse(
            verify_m5.valid_case_usage(
                failed, "official_search", verify_m5.LIVE_LIMITS, exact_route=False
            )
        )

    def test_live_mode_requires_its_own_output_pattern(self) -> None:
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            code = verify_m5.main(
                [
                    "--live",
                    "https://csci599-a1-abc123-uw.a.run.app",
                    "--output",
                    "planning/evidence/m5c-container-x-20261005.json",
                ],
                root=self.root,
                environment={},
            )
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
