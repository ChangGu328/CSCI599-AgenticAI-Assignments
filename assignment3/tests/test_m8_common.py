"""Offline tests of ``scripts/m8_common.py``, the shared helpers of the M8 tools.

Every server and command answer here is a TEST DOUBLE (``tests/m8_doubles.py``): a
loopback HTTP server and an in-memory gcloud. Nothing calls the deployed instance,
Cloud Logging or the network beyond 127.0.0.1. The last test class checks, for every
``scripts/m8_*.py``, the rule that the M8 tools never wait inside a loop: it runs the
scanner of ``tests/test_no_sleep_polling.py`` as written, and again with ``settle``
counted as a sleep, because ``settle`` lives in another module and the scanner judges
calls file by file.
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _entry in (str(ROOT / "scripts"), str(ROOT / "tests")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import m8_common as common  # noqa: E402
import m8_doubles as doubles  # noqa: E402
import test_no_sleep_polling as sleep_scan  # noqa: E402


def _recorder(clock: doubles.FakeClock, path: Path | None = None) -> common.Recorder:
    return common.Recorder(path, clock=clock, echo=None)


class TimeTests(unittest.TestCase):
    def test_utc_text_and_parse_round_trip(self) -> None:
        moment = datetime(2026, 11, 16, 1, 2, 3, tzinfo=UTC)
        self.assertEqual(common.utc_text(moment), "2026-11-16T01:02:03Z")
        self.assertEqual(common.parse_utc("2026-11-16T01:02:03Z"), moment)
        self.assertEqual(common.parse_utc("2026-11-15T17:02:03-08:00"), moment)
        self.assertIsNone(common.parse_utc("2026-11-16T01:02:03"))
        self.assertIsNone(common.parse_utc("not a time"))
        self.assertIsNone(common.parse_utc(""))

    def test_nearest_rank_percentile(self) -> None:
        self.assertEqual(common.percentile([5, 1, 4, 2, 3], 95), 5)
        self.assertEqual(common.percentile(range(1, 21), 95), 19)
        self.assertEqual(common.percentile([7.5], 95), 7.5)
        self.assertEqual(common.percentile([1, 2, 3, 4], 50), 2)
        self.assertIsNone(common.percentile([], 95))
        with self.assertRaises(ValueError):
            common.percentile([1], 0)


class RedactionTests(unittest.TestCase):
    def test_held_keys_are_removed_from_text_and_records(self) -> None:
        key = doubles.sentinel_key("api")
        operator = doubles.sentinel_key("operator")
        env = {common.ENV_API_KEY: key, common.ENV_OPERATOR_KEY: operator}
        held = common.secret_values(env)
        self.assertEqual(set(held), {key, operator})
        text = f"header Bearer {key} and {operator}"
        self.assertNotIn(key, common.redact(text, held))
        nested = common.redact_value({"a": [text, {"b": key}], "n": 3}, held)
        self.assertNotIn(key, json.dumps(nested))
        self.assertEqual(nested["n"], 3)

    def test_recorder_never_writes_a_held_key(self) -> None:
        key = doubles.sentinel_key("api")
        clock = doubles.FakeClock()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "out.jsonl"
            printed: list[str] = []
            recorder = common.Recorder(path, clock=clock, secrets=(key,), echo=printed.append)
            recorder.record("step", summary=f"leak {key}", detail={"k": key})
            self.assertNotIn(key, path.read_text())
            self.assertNotIn(key, "\n".join(printed))
            self.assertTrue(printed)
            self.assertEqual(common.read_records(path)[0]["kind"], "step")


class HealthTests(unittest.TestCase):
    def test_status_marked_and_healthy(self) -> None:
        state = doubles.InstanceState(api_key="a", operator_key="b")
        state.statuses["bucket"] = "unavailable"
        health = state.health()
        self.assertEqual(common.dependency_status(health, "bucket"), "unavailable")
        self.assertEqual(common.dependency_status(health, "absent"), common.UNKNOWN)
        self.assertEqual(common.dependency_status(None, "bucket"), common.UNKNOWN)
        self.assertTrue(common.marked(health, ["bucket"]))
        self.assertFalse(common.marked(health, ["bucket", "google"]))
        self.assertFalse(common.marked(health, ["absent"]))
        self.assertFalse(common.marked(health, []))
        self.assertTrue(common.all_healthy(health, ["google", "telegram"]))
        self.assertFalse(common.all_healthy(health, ["bucket"]))
        self.assertIs(common.chat_available(health), True)
        self.assertEqual(common.health_field(health, "bootId"), "boot-0001")
        self.assertIsNone(common.health_field(health, "chat", "missing"))


class LiveGateTests(unittest.TestCase):
    def test_live_needs_matching_confirm_and_no_dry_run(self) -> None:
        self.assertEqual(common.live_refusal(live=False, confirm="", target="X", env={}), "")
        self.assertIn("--confirm", common.live_refusal(live=True, confirm="", target="X", env={}))
        self.assertEqual(common.live_refusal(live=True, confirm="X", target="X", env={}), "")
        refused = common.live_refusal(live=True, confirm="X", target="X", env={"DRY_RUN": "1"})
        self.assertIn("DRY_RUN", refused)
        self.assertFalse(common.dry_run_forced({"DRY_RUN": "0"}))
        self.assertTrue(common.dry_run_forced({"DRY_RUN": "yes"}))

    def test_settings_hold_keys_only_as_presence(self) -> None:
        key = doubles.sentinel_key("api")
        settings = common.settings_from_env(
            {common.ENV_API_KEY: key, common.ENV_BASE_URL: "http://127.0.0.1:9/"},
            instance="csci599-a3",
        )
        self.assertEqual(settings.base_url, "http://127.0.0.1:9")
        self.assertNotIn(key, json.dumps(settings.public()))
        self.assertNotIn(key, repr(settings))
        self.assertTrue(settings.public()["api_key_present"])
        self.assertIn("csci599-a3-runtime@", settings.runtime_member)


class RunnerTests(unittest.TestCase):
    def test_dry_run_records_and_runs_nothing(self) -> None:
        clock = doubles.FakeClock()
        recorder = _recorder(clock)
        ran: list[Sequence[str]] = []

        def execute(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
            ran.append(argv)
            return subprocess.CompletedProcess(list(argv), 0, "", "")

        runner = common.Runner(dry_run=True, recorder=recorder, clock=clock, execute=execute)
        result = runner.run(["gcloud", "secrets", "list"], timeout=5, purpose="test")
        self.assertTrue(result.dry_run)
        self.assertEqual(ran, [])
        self.assertIn("DRY_RUN, not run", recorder.records[-1]["summary"])

    def test_live_run_reports_exit_timeout_and_missing_program(self) -> None:
        clock = doubles.FakeClock()
        recorder = _recorder(clock)

        def execute(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
            if argv[0] == "slow":
                raise subprocess.TimeoutExpired(list(argv), timeout)
            if argv[0] == "absent":
                raise FileNotFoundError(argv[0])
            return subprocess.CompletedProcess(list(argv), 3, "out", "err")

        runner = common.Runner(dry_run=False, recorder=recorder, clock=clock, execute=execute)
        self.assertEqual(runner.run(["tool"], timeout=1, purpose="t").returncode, 3)
        self.assertEqual(runner.run(["slow"], timeout=1, purpose="t").returncode, 124)
        self.assertEqual(runner.run(["absent"], timeout=1, purpose="t").returncode, 127)

    def test_shell_text_quotes_what_needs_quoting(self) -> None:
        self.assertEqual(common.shell_text(["gcloud", "a=b"]), "gcloud a=b")
        self.assertEqual(common.shell_text(["x", "two words"]), "x 'two words'")
        self.assertEqual(common.shell_text(["x", "it's"]), "x 'it'\\''s'")


class CommandBuilderTests(unittest.TestCase):
    def test_instance_commands_use_the_instances_resource(self) -> None:
        settings = common.Settings(project="demo-project")
        for argv in (
            common.instance_describe(settings),
            common.instance_stop(settings),
            common.instance_start(settings),
            common.instance_url(settings),
        ):
            self.assertEqual(argv[:4], ["gcloud", "beta", "run", "instances"])
            self.assertIn("csci599-a3", argv)
            self.assertIn("--quiet", argv)
            self.assertNotIn("deploy", argv)
            self.assertNotIn("services", argv)
        self.assertIn("--project", common.instance_stop(settings))
        self.assertNotIn("--project", common.instance_stop(common.Settings()))

    def test_read_commands_use_value_free_formats(self) -> None:
        settings = common.Settings()
        describe = common.instance_describe(settings)
        self.assertTrue(any(part.startswith("--format=json(") for part in describe))
        listing = common.secret_newest_enabled_version(settings, "csci599-a3-x")
        self.assertIn("--format=value(name)", listing)
        self.assertNotIn("access", listing)

    def test_log_filter_combines_base_filter_and_kind(self) -> None:
        since = datetime(2026, 11, 16, 1, 0, 0, tzinfo=UTC)
        text = common.kind_filter("boot_complete", since=since, extra='jsonPayload.x="y"')
        self.assertEqual(
            text,
            'jsonPayload.kind="boot_complete" AND timestamp>="2026-11-16T01:00:00Z" AND '
            'jsonPayload.x="y"',
        )
        plain = common.logging_read(common.Settings(), "A")
        self.assertEqual(plain[3], "A")
        based = common.logging_read(common.Settings(log_filter="B"), "A")
        self.assertEqual(based[3], "(B) AND (A)")

    def test_parse_log_entries_tolerates_bad_output(self) -> None:
        self.assertEqual(common.parse_log_entries("not json"), [])
        self.assertEqual(common.parse_log_entries('{"a": 1}'), [])
        entries = common.parse_log_entries('[{"timestamp": "t", "jsonPayload": {"kind": "k"}}, 3]')
        self.assertEqual(len(entries), 1)
        self.assertEqual(common.payload(entries[0])["kind"], "k")
        self.assertEqual(common.last_path_segment("projects/1/secrets/x/versions/7\n"), "7")


class HttpTests(unittest.TestCase):
    def test_chat_needs_the_key_and_reports_statuses(self) -> None:
        key = doubles.sentinel_key("api")
        state = doubles.InstanceState(api_key=key, operator_key=doubles.sentinel_key("op"))
        clock = doubles.FakeClock()
        with doubles.FakeInstance(state) as instance:
            client = common.HttpClient(instance.url, clock=clock)
            self.assertEqual(client.get("/", timeout=5).status, 200)
            self.assertEqual(client.get("/health", timeout=5).json()["bootId"], "boot-0001")
            body = common.chat_payload("What is 12 times 9?")
            no_key = client.request("POST", common.CHAT_PATH, timeout=5, payload=body)
            self.assertEqual(no_key.status, 401)
            wrong = client.request(
                "POST",
                common.CHAT_PATH,
                timeout=5,
                payload=body,
                headers=common.bearer(doubles.sentinel_key("wrong")),
            )
            self.assertEqual(wrong.status, 401)
            good = client.request(
                "POST", common.CHAT_PATH, timeout=5, payload=body, headers=common.bearer(key)
            )
            self.assertEqual(good.status, 200)
            self.assertIn("108", common.reply_text(good.json()))
            self.assertEqual(common.reply_model(good.json()), "hermes-agent")
            state.server_key_present = False
            missing = client.request(
                "POST", common.CHAT_PATH, timeout=5, payload=body, headers=common.bearer(key)
            )
            self.assertEqual(missing.status, 503)

    def test_unreachable_server_gives_status_zero(self) -> None:
        client = common.HttpClient("http://127.0.0.1:9", clock=doubles.FakeClock())
        result = client.get("/health", timeout=2)
        self.assertEqual(result.status, 0)
        self.assertTrue(result.error)
        self.assertIsNone(result.json())

    def test_reply_helpers_tolerate_odd_bodies(self) -> None:
        self.assertEqual(common.reply_text(None), "")
        self.assertEqual(common.reply_text({"choices": []}), "")
        self.assertEqual(common.reply_text({"choices": [{"message": {"content": 5}}]}), "")
        self.assertEqual(common.reply_model({"model": 3}), "")


class WaitingTests(unittest.TestCase):
    def test_settle_sleeps_once_live_and_never_in_dry_run(self) -> None:
        clock = doubles.FakeClock()
        recorder = _recorder(clock)
        common.settle(clock, recorder, 30, reason="dry", dry_run=True)
        self.assertEqual(clock.sleeps, [])
        common.settle(clock, recorder, 30, reason="live", dry_run=False)
        self.assertEqual(clock.sleeps, [30])

    def test_operator_wait_reasks_until_the_time_and_never_sleeps(self) -> None:
        clock = doubles.FakeClock()
        recorder = _recorder(clock)
        answers = iter(["", "", ""])

        def answer(prompt: str) -> str:
            clock.advance(40)
            return next(answers)

        not_before = clock.now() + timedelta(seconds=100)
        done = common.wait_for_operator(
            "plant the meeting",
            clock=clock,
            recorder=recorder,
            input_fn=answer,
            not_before=not_before,
        )
        self.assertTrue(done)
        self.assertGreaterEqual(clock.now(), not_before)
        self.assertEqual(clock.sleeps, [])
        self.assertFalse(
            common.wait_for_operator("x", clock=clock, recorder=recorder, input_fn=None)
        )

    def test_operator_answers_map_to_verdicts(self) -> None:
        recorder = _recorder(doubles.FakeClock())
        self.assertEqual(
            common.ask_operator("q", recorder=recorder, input_fn=lambda _p: "y"), common.PASS
        )
        self.assertEqual(
            common.ask_operator("q", recorder=recorder, input_fn=lambda _p: "No"), common.FAIL
        )
        self.assertEqual(
            common.ask_operator("q", recorder=recorder, input_fn=lambda _p: "?"), common.REVIEW
        )
        self.assertEqual(common.ask_operator("q", recorder=recorder, input_fn=None), common.REVIEW)

    def test_combine_order(self) -> None:
        self.assertEqual(common.combine([common.PASS, common.PASS]), common.PASS)
        self.assertEqual(common.combine([common.PASS, common.SKIPPED]), common.SKIPPED)
        self.assertEqual(common.combine([common.SKIPPED, common.REVIEW]), common.REVIEW)
        self.assertEqual(common.combine([common.REVIEW, common.FAIL]), common.FAIL)
        self.assertEqual(common.combine([]), common.PASS)


def m8_scripts() -> list[Path]:
    return sorted((ROOT / "scripts").glob("m8_*.py"))


class NoWaitInsideLoopTests(unittest.TestCase):
    """The M8 tools never wait inside a loop (module docstring of m8_common)."""

    def test_m8_scripts_exist(self) -> None:
        names = {path.name for path in m8_scripts()}
        self.assertTrue({"m8_common.py", "m8_fault_drills.py", "m8_restart_drill.py"} <= names)

    def test_no_finding_of_the_repository_scanner(self) -> None:
        for path in m8_scripts():
            relative = path.relative_to(ROOT).as_posix()
            with self.subTest(script=relative):
                findings = sleep_scan.scan_source(relative, path.read_text(encoding="utf-8"))
                self.assertEqual([str(item) for item in findings], [])

    def test_settle_is_never_called_inside_a_loop(self) -> None:
        for path in m8_scripts():
            relative = path.relative_to(ROOT).as_posix()
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, relative)
            aliases = sleep_scan.name_aliases(tree)
            aliases["settle"] = "sleep"
            scanner = sleep_scan.LoopScanner(
                relative, aliases, sleep_scan.blocking_helpers(tree, aliases)
            )
            scanner.visit(tree)
            with self.subTest(script=relative):
                self.assertEqual([str(item) for item in scanner.findings], [])

    def test_scanner_would_see_a_settle_inside_a_loop(self) -> None:
        source = (
            "import m8_common as common\n"
            "def bad(clock, rec):\n"
            "    for _ in range(3):\n"
            "        common.settle(clock, rec, 1, reason='x', dry_run=False)\n"
        )
        tree = ast.parse(source)
        aliases = sleep_scan.name_aliases(tree)
        aliases["settle"] = "sleep"
        scanner = sleep_scan.LoopScanner(
            "x.py", aliases, sleep_scan.blocking_helpers(tree, aliases)
        )
        scanner.visit(tree)
        self.assertEqual(len(scanner.findings), 1)

    def test_m8_scripts_are_ascii(self) -> None:
        for path in m8_scripts():
            with self.subTest(script=path.name):
                self.assertTrue(path.read_bytes().isascii())


if __name__ == "__main__":
    unittest.main()
