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


if __name__ == "__main__":
    unittest.main()
