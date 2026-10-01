"""Offline ADR 0018 verifier controls; no test starts the service or calls a provider."""

from __future__ import annotations

import io
import json
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx

from app.agent import TRUNCATION_NOTICE
from scripts import verify_output_budget as verifier
from scripts.verify_m2 import ProbeState

INSTANCE = "instance-under-test"


def record(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "status_code": 200,
        "error_code": None,
        "model_calls": 1,
        "tool_names": [],
        "all_tools_succeeded": True,
        "input_tokens": 900,
        "output_tokens": 700,
        "output_truncated": False,
        "model": "gpt-5.6-sol",
    }
    value.update(overrides)
    return value


class OutputBudgetVerifierTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="a1-output-budget-test-")
        self.root = Path(self.temp.name)
        (self.root / "planning/evidence").mkdir(parents=True)
        self.output = "planning/evidence/output-budget-test-20260930.json"
        self.private = "private-only-test-content"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def invoke(self, *flags: str) -> tuple[int, str]:
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            code = verifier.main(list(flags), root=self.root, environment={})
        return code, output.getvalue()

    def write_log(self, lines: list[object]) -> None:
        directory = self.root / ".artifacts/runtime-logs"
        directory.mkdir(parents=True)
        (directory / "events.jsonl").write_text(
            "".join(json.dumps(line) + "\n" for line in lines), encoding="ascii"
        )

    def test_explicit_mode_and_new_output_required_before_execution(self) -> None:
        for flags in ((), ("--online",), ("--output", self.output)):
            with self.subTest(flags=flags), patch.object(verifier, "run") as run:
                with self.assertRaises(SystemExit):
                    self.invoke(*flags)
                run.assert_not_called()

    def test_output_is_private_and_never_overwritten(self) -> None:
        def run(root: Path, environment: object, mode: str) -> dict[str, object]:
            self.assertEqual((root / self.output).stat().st_mode & 0o777, 0o600)
            report = verifier.base_report("offline")
            report["status"] = "passed"
            return report

        with patch.object(verifier, "run", side_effect=run) as probe:
            self.assertEqual(self.invoke("--offline", "--output", self.output)[0], 0)
            original = (self.root / self.output).read_bytes()
            self.assertEqual(self.invoke("--online", "--output", self.output)[0], 2)
        self.assertEqual(probe.call_count, 1)
        self.assertEqual((self.root / self.output).read_bytes(), original)

    def test_bad_output_names_and_symlinks_are_rejected(self) -> None:
        for name in (
            "/tmp/report.json",
            "planning/evidence/output-budget-no-date.json",
            "planning/evidence/../output-budget-test-20260930.json",
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                verifier.validate_output(self.root, name)
        (self.root / self.output).symlink_to(self.root / "absent")
        with self.assertRaises(ValueError):
            verifier.reserve_output(self.root, self.output)

    def test_child_uses_production_defaults_and_only_varies_the_output_budget(self) -> None:
        ambient = {
            "OPENAI_API_KEY": self.private,
            "OPENAI_BASE_URL": "https://untrusted.invalid",
            "HTTP_PROXY": "https://untrusted.invalid",
            "A1_MAX_OUTPUT_TOKENS": "9",
            "A1_MAX_TOOL_CALLS": "1",
            "LANGSMITH_TRACING": "true",
        }
        for budget, configured in ((None, ""), (verifier.FORCED_BUDGET, "64")):
            child = verifier.child_environment(ambient, str(self.root), budget, 4321)
            self.assertEqual(child["A1_MAX_OUTPUT_TOKENS"], configured)
            self.assertEqual(child["A1_MAX_TOOL_CALLS"], "")
            self.assertEqual(child["A1_MAX_MODEL_CALLS"], "")
            self.assertEqual(child["A1_MODEL_TIMEOUT_SECONDS"], "120")
            self.assertEqual(child["A1_REQUEST_TIMEOUT_SECONDS"], "180")
            self.assertEqual(child["A1_MCP_MODE"], "all")
            self.assertEqual((child["HOST"], child["PORT"]), ("127.0.0.1", "4321"))
            self.assertEqual(child["LANGSMITH_TRACING"], "false")
            self.assertNotIn("OPENAI_BASE_URL", child)
            self.assertNotIn("HTTP_PROXY", child)
            self.assertEqual(child["A1_LOG_DESTINATION"], "file")
        short = verifier.child_environment(
            ambient, str(self.root), None, 4321, model_timeout=30, request_timeout=40
        )
        self.assertEqual(
            (short["A1_MODEL_TIMEOUT_SECONDS"], short["A1_REQUEST_TIMEOUT_SECONDS"]), ("30", "40")
        )
        self.assertTrue(verifier.controls_valid(ambient))

    def test_offline_starts_nothing_and_retains_no_query_text(self) -> None:
        with (
            patch.object(verifier, "identities", return_value={}),
            patch.object(verifier, "run_online") as online,
            patch.object(verifier.subprocess, "Popen") as spawn,
        ):
            report = verifier.run(self.root, {}, "offline")
        online.assert_not_called()
        spawn.assert_not_called()
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["chat_requests_started"], 0)
        text = json.dumps(report)
        self.assertNotIn("checkpointers", text)
        self.assertNotIn("San Francisco", text)
        self.assertNotIn("Continue your previous answer", text)

    def test_grading_requires_success_and_each_chat_expectation(self) -> None:
        long_answer, cities, chain = verifier.SCENARIOS[0].chats
        (deadline,) = verifier.SCENARIOS[2].chats
        forced, continuation = verifier.SCENARIOS[1].chats
        labeled = "Partial answer\n\n" + TRUNCATION_NOTICE
        chained = record(
            model_calls=5,
            tool_names=["weather_geocode_location", "weather_geocode_location"]
            + ["weather_get_forecast", "weather_get_forecast"],
        )
        city_answer = "San Francisco reaches 19.2 C and Seattle 16.8 C today."
        self.assertTrue(verifier.grade(long_answer, 200, "Complete answer.", record(model_calls=9)))
        self.assertTrue(verifier.grade(cities, 200, city_answer, chained))
        self.assertTrue(verifier.grade(forced, 200, labeled, record(output_truncated=True)))
        self.assertTrue(verifier.grade(continuation, 200, labeled, record(output_truncated=True)))
        self.assertTrue(verifier.grade(deadline, 200, labeled, record(output_truncated=True)))
        both = record(tool_names=["filesystem_read_text_file", "tavily_search"])
        self.assertTrue(verifier.grade(chain, 200, "Related answer.", both))
        self.assertFalse(
            verifier.grade(chain, 200, "Related answer.", record(tool_names=["tavily_search"]))
        )
        self.assertFalse(verifier.grade(deadline, 200, "Complete answer.", record()))
        one_city = record(tool_names=["weather_geocode_location", "weather_get_forecast"])
        for chat, status, answer, runtime in (
            (long_answer, 200, labeled, record(output_truncated=True)),
            (forced, 200, "Complete answer.", record()),
            (forced, 200, labeled, record(output_truncated=False)),
            (cities, 200, city_answer, one_city),
            (cities, 200, city_answer, {**chained, "all_tools_succeeded": False}),
            (cities, 200, "Only San Francisco was found.", chained),
            (long_answer, 200, "Complete answer.", record(output_truncated=True)),
            (long_answer, 502, "Complete answer.", record(status_code=502)),
            (long_answer, 200, "Complete answer.", record(error_code="request_timeout")),
            (long_answer, 200, "Complete answer.", record(output_truncated=None)),
            (long_answer, 200, "Complete answer.", record(model_calls=0)),
            (long_answer, 200, "  ", record()),
            (long_answer, 200, "Complete answer.", None),
        ):
            with self.subTest(chat=chat.name, status=status, runtime=runtime):
                self.assertFalse(verifier.grade(chat, status, answer, runtime))

    def test_telemetry_correlates_only_this_instance_and_rejects_duplicates(self) -> None:
        mine = {"instance_id": INSTANCE, "request_id": "r1", **record(output_truncated=True)}
        self.write_log(
            [
                {"instance_id": "other", "request_id": "r1", **record()},
                {"instance_id": INSTANCE, "request_id": "unrelated", **record()},
                ["not", "a", "record"],
                mine,
            ]
        )
        found = verifier.telemetry(self.root, INSTANCE, ["r1"])
        self.assertEqual(set(found), {"r1"})
        self.assertIs(found["r1"]["output_truncated"], True)
        (self.root / ".artifacts/runtime-logs/events.jsonl").unlink()
        (self.root / ".artifacts/runtime-logs").rmdir()
        self.write_log([mine, mine])
        with self.assertRaises(ValueError):
            verifier.telemetry(self.root, INSTANCE, ["r1"])

    def test_unknown_tool_names_in_telemetry_are_rejected(self) -> None:
        self.write_log(
            [{"instance_id": INSTANCE, "request_id": "r1", **record(tool_names=["shell_exec"])}]
        )
        with self.assertRaises(ValueError):
            verifier.telemetry(self.root, INSTANCE, ["r1"])

    def test_online_report_passes_only_when_every_chat_and_shutdown_passes(self) -> None:
        def outcome(passed: bool):
            def scenario_run(root, environment, scenario, state):
                state.model_requests_started += len(scenario.chats)
                return {
                    "name": scenario.name,
                    "output_token_budget": scenario.budget,
                    "graceful_shutdown": True,
                    "chats": [
                        {"name": chat.name, "passed": passed, "runtime": record()}
                        for chat in scenario.chats
                    ],
                }

            return scenario_run

        for passed in (True, False):
            with (
                self.subTest(passed=passed),
                patch.object(verifier, "identities", return_value={}),
                patch.object(verifier, "require_cleanup_support"),
                patch.object(verifier, "run_scenario", side_effect=outcome(passed)),
            ):
                report = verifier.run(self.root, {}, "online")
            self.assertEqual(report["status"], "passed" if passed else "failed")
            self.assertEqual(report["chat_requests_started"], verifier.MAX_CHAT_REQUESTS)
            self.assertEqual(report["model_calls"], verifier.MAX_CHAT_REQUESTS)
            self.assertEqual(report["output_tokens"], 700 * verifier.MAX_CHAT_REQUESTS)

    def test_chat_reply_accepts_long_answers_within_its_own_bound(self) -> None:
        identifier = str(uuid4())

        def respond(text_size: int, request_id: str = identifier) -> httpx.MockTransport:
            body = json.dumps({"response": "x" * text_size}).encode()
            headers = {"x-request-id": request_id, "x-instance-id": identifier}
            return httpx.MockTransport(
                lambda request: httpx.Response(200, content=body, headers=headers)
            )

        state = ProbeState(time.monotonic() + 30)
        with httpx.Client(transport=respond(100_000), base_url="http://test") as client:
            reply = verifier.chat_reply(client, state, b"{}")
        self.assertEqual((reply.status, len(reply.payload["response"])), (200, 100_000))
        for transport in (respond(verifier.MAX_CHAT_REPLY_BYTES + 1), respond(10, "not-a-uuid")):
            with (
                self.subTest(transport=transport),
                httpx.Client(transport=transport, base_url="http://test") as client,
                self.assertRaises(ValueError),
            ):
                verifier.chat_reply(client, state, b"{}")

    def test_unknown_runtime_counts_do_not_mask_the_report(self) -> None:
        def scenario_run(root, environment, scenario, state):
            state.model_requests_started += len(scenario.chats)
            chats = [
                {"name": chat.name, "passed": True, "runtime": record(model_calls=None)}
                for chat in scenario.chats
            ]
            return {"name": scenario.name, "graceful_shutdown": True, "chats": chats}

        with (
            patch.object(verifier, "identities", return_value={}),
            patch.object(verifier, "require_cleanup_support"),
            patch.object(verifier, "run_scenario", side_effect=scenario_run),
        ):
            report = verifier.run(self.root, {}, "online")
        self.assertIsNone(report["model_calls"])
        self.assertEqual(report["chat_requests_started"], verifier.MAX_CHAT_REQUESTS)


if __name__ == "__main__":
    unittest.main()
