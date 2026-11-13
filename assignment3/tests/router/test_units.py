"""Unit tests for configuration, state, logging, synthetic replies and rewrites."""

from __future__ import annotations

import ast
import contextlib
import io
import json
import re
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from a3_router import config, logs, rewrite, synth, upstreams
from a3_router.__main__ import build_prober
from a3_router.policy import StateSnapshot
from a3_router.server import admin_allowed, is_loopback_address
from a3_router.state import HealthProber, RouterState

from . import fakes

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "a3_router"
# Every place that holds source of this assignment. The local ".env" file and
# the planning documents (which quote the test plan) are not source.
SOURCE_ROOTS = ("src", "a3_assistant", "skills", "scripts", "tests")
SOURCE_FILES = ("pyproject.toml", ".env.example")
SOURCE_SUFFIXES = frozenset(
    {".py", ".sh", ".toml", ".yaml", ".yml", ".json", ".md", ".txt", ".cfg", ".ini", ".example"}
)
SKIPPED_DIRECTORIES = frozenset({"__pycache__", ".venv", ".artifacts", "node_modules"})


def source_files() -> list[Path]:
    """Every source file of the assignment, wherever it lives."""
    found = [ROOT / name for name in SOURCE_FILES if (ROOT / name).is_file()]
    for top in SOURCE_ROOTS:
        for path in sorted((ROOT / top).rglob("*")):
            if SKIPPED_DIRECTORIES.intersection(path.parts) or not path.is_file():
                continue
            if path.suffix in SOURCE_SUFFIXES or path.name == "Dockerfile":
                found.append(path)
    return found


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class ConfigTest(unittest.TestCase):
    def test_defaults_load_without_problems(self) -> None:
        settings = config.load_settings({})
        self.assertEqual(settings.problems, ())
        self.assertEqual(settings.host, "127.0.0.1")
        self.assertEqual(settings.probe_interval_seconds, 20.0)
        self.assertLessEqual(settings.probe_timeout_seconds, 5.0)
        self.assertIsNone(settings.local_socks5)
        self.assertEqual(settings.cloud_min_reasoning_effort, "low")
        self.assertEqual(settings.cloud_base_url, "https://chatgpt.com/backend-api/codex")
        self.assertFalse(settings.simulate_429)

    def test_every_variable_is_read(self) -> None:
        env = {
            "A3_ROUTER_HOST": "127.0.0.2",
            "A3_ROUTER_PORT": "9001",
            "A3_CLOUD_BASE_URL": "http://127.0.0.1:9002/base/",
            "A3_CLOUD_GENERAL_MODEL": "general-x",
            "A3_CLOUD_REASONING_MODEL": "reasoning-x",
            "A3_CLOUD_MIN_REASONING_EFFORT": "Medium",
            "A3_LOCAL_BASE_URL": "http://laptop.example:11434/v1",
            "A3_LOCAL_MODEL": "some-model:tag",
            "A3_LOCAL_SOCKS5": "socks5h://127.0.0.1:1055",
            "A3_LOCAL_CONTEXT_TOKENS": "9000",
            "A3_LOCAL_PROMPT_BUDGET_TOKENS": "7000",
            "A3_PROBE_INTERVAL_SECONDS": "12",
            "A3_PROBE_TIMEOUT_SECONDS": "3",
            "A3_PROBE_FAILURE_THRESHOLD": "4",
            "A3_PROBE_RETRY_SECONDS": "1.5",
            "A3_TOTAL_DEADLINE_SECONDS": "80",
            "A3_FIRST_ATTEMPT_MAX_SECONDS": "40",
            "A3_LOCAL_REQUEST_TIMEOUT_SECONDS": "90",
            "A3_CLOUD_COOLDOWN_SECONDS": "45",
            "A3_SIMULATE_429": "true",
            "A3_SIMULATE_429_FLAG_FILE": "/tmp/flag",
            "A3_BUILD_ID": "abc123",
        }
        settings = config.load_settings(env)
        self.assertEqual(settings.problems, ())
        self.assertEqual((settings.host, settings.port), ("127.0.0.2", 9001))
        self.assertEqual(settings.cloud_base_url, "http://127.0.0.1:9002/base")
        self.assertEqual(settings.cloud_min_reasoning_effort, "medium")
        self.assertEqual(settings.local_base_url, "http://laptop.example:11434")
        self.assertEqual(settings.local_socks5, ("127.0.0.1", 1055))
        self.assertEqual(settings.local_model, "some-model:tag")
        self.assertEqual(settings.local_context_tokens, 9000)
        self.assertEqual(settings.local_prompt_budget_tokens, 7000)
        self.assertEqual(settings.probe_interval_seconds, 12.0)
        self.assertEqual(settings.probe_timeout_seconds, 3.0)
        self.assertEqual(settings.probe_failure_threshold, 4)
        self.assertEqual(settings.probe_retry_seconds, 1.5)
        self.assertEqual(settings.total_deadline_seconds, 80.0)
        self.assertEqual(settings.first_attempt_max_seconds, 40.0)
        self.assertEqual(settings.local_request_timeout_seconds, 90.0)
        self.assertEqual(settings.cloud_cooldown_seconds, 45.0)
        self.assertTrue(settings.simulate_429)
        self.assertEqual(settings.simulate_429_flag_file, "/tmp/flag")
        self.assertEqual(settings.build_id, "abc123")
        self.assertEqual(set(env) - set(config.DEFAULTS), set())

    def test_bad_values_fall_back_with_a_clear_problem_and_no_exception(self) -> None:
        marker = "BADVALUE-" + "MARKER"
        env = {
            "A3_ROUTER_PORT": marker,
            "A3_CLOUD_BASE_URL": "ftp://" + marker,
            "A3_LOCAL_BASE_URL": marker,
            "A3_LOCAL_SOCKS5": marker,
            "A3_PROBE_TIMEOUT_SECONDS": "60",
            "A3_PROBE_INTERVAL_SECONDS": "-1",
            "A3_CLOUD_MIN_REASONING_EFFORT": marker,
            "A3_LOCAL_PROMPT_BUDGET_TOKENS": "999999",
            "A3_SIMULATE_429": marker,
            "A3_LOCAL_MODEL": " ",
            "A3_CLOUD_COOLDOWN_SECONDS": "nan",
        }
        settings = config.load_settings(env)
        self.assertEqual(len(settings.problems), len(env))
        for name in env:
            self.assertTrue(any(p.startswith(name + ":") for p in settings.problems), name)
        self.assertNotIn(marker, " ".join(settings.problems))
        defaults = config.load_settings({})
        self.assertEqual(settings.port, defaults.port)
        self.assertEqual(settings.cloud_base_url, defaults.cloud_base_url)
        self.assertEqual(settings.local_base_url, defaults.local_base_url)
        self.assertEqual(settings.probe_timeout_seconds, 5.0)
        self.assertEqual(settings.probe_interval_seconds, 20.0)
        self.assertEqual(settings.local_prompt_budget_tokens, settings.local_context_tokens)
        self.assertEqual(settings.local_model, defaults.local_model)
        self.assertFalse(settings.simulate_429)

    def test_probe_confirmation_and_deadline_defaults(self) -> None:
        settings = config.load_settings({})
        self.assertEqual(settings.probe_failure_threshold, 2)
        self.assertEqual(settings.probe_retry_seconds, 3.0)
        self.assertEqual(settings.probe_timeout_seconds, 5.0)
        self.assertEqual(settings.probe_timeout_seconds, config.MAX_PROBE_TIMEOUT_SECONDS)
        # T-ROUTE-09 as amended by ADR 0034 item D10: interval 20 s, timeout 5 s,
        # retry 3 s. A silent host is then reported after at most 33 s, inside the
        # 35 s of T-ROUTE-19.
        self.assertEqual(settings.probe_interval_seconds, 20.0)
        self.assertEqual(
            settings.probe_interval_seconds
            + (settings.probe_failure_threshold - 1) * settings.probe_retry_seconds
            + settings.probe_failure_threshold * settings.probe_timeout_seconds,
            33.0,
        )
        self.assertLessEqual(settings.total_deadline_seconds, 100.0)
        bad = config.load_settings(
            {
                "A3_PROBE_FAILURE_THRESHOLD": "0",
                "A3_PROBE_RETRY_SECONDS": "-1",
                "A3_TOTAL_DEADLINE_SECONDS": "101",
            }
        )
        self.assertEqual(len(bad.problems), 3)
        self.assertEqual(
            (bad.probe_failure_threshold, bad.probe_retry_seconds, bad.total_deadline_seconds),
            (
                settings.probe_failure_threshold,
                settings.probe_retry_seconds,
                settings.total_deadline_seconds,
            ),
        )

    def test_helper_limit_defaults_to_9_seconds_below_2000_tokens(self) -> None:
        # ADR 0034 item D5: two settings, defaults 9 s and 2000 estimated tokens.
        seconds, tokens = "A3_HELPER_SMALL_LIMIT_SECONDS", "A3_HELPER_SMALL_PROMPT_TOKENS"
        self.assertEqual((config.DEFAULTS[seconds], config.DEFAULTS[tokens]), ("9", "2000"))
        defaults = config.load_settings({})
        self.assertEqual(defaults.helper_small_limit_seconds, 9.0)
        self.assertEqual(defaults.helper_small_prompt_tokens, 2000)
        settings = config.load_settings({seconds: "4.5", tokens: "1500"})
        self.assertEqual(settings.problems, ())
        self.assertEqual(settings.helper_small_limit_seconds, 4.5)
        self.assertEqual(settings.helper_small_prompt_tokens, 1500)
        self.assertEqual(config.load_settings({tokens: "0"}).helper_small_prompt_tokens, 0)
        # A value that cannot be used is replaced by the default and reported.
        for name, values, attribute, fallback in (
            (seconds, ("0", "-1", "nan", "inf", "soon", "101"), "helper_small_limit_seconds", 9.0),
            (tokens, ("-1", "1.5", "many", "10000001"), "helper_small_prompt_tokens", 2000),
        ):
            for value in values:
                with self.subTest(name=name, value=value):
                    settings = config.load_settings({name: value})
                    self.assertEqual(getattr(settings, attribute), fallback)
                    self.assertEqual(len(settings.problems), 1)
                    self.assertTrue(settings.problems[0].startswith(name + ":"))
        # A limit at or above the total deadline is accepted; the deadline then
        # ends the call first, so the helper limit has no effect.
        settings = config.load_settings(
            {seconds: "50", "A3_TOTAL_DEADLINE_SECONDS": "30", "A3_FIRST_ATTEMPT_MAX_SECONDS": "20"}
        )
        self.assertEqual(settings.problems, ())
        self.assertEqual(settings.helper_small_limit_seconds, 50.0)

    def test_first_attempt_limit_defaults_to_60_seconds_and_must_be_below_the_deadline(
        self,
    ) -> None:
        # ADR 0034 item D10, failover time: one setting, default 60 s, refused
        # unless it is below the total deadline.
        name, total = "A3_FIRST_ATTEMPT_MAX_SECONDS", "A3_TOTAL_DEADLINE_SECONDS"
        defaults = config.load_settings({})
        self.assertEqual(config.DEFAULTS[name], "60")
        self.assertEqual(defaults.first_attempt_max_seconds, 60.0)
        self.assertLess(defaults.first_attempt_max_seconds, defaults.total_deadline_seconds)
        self.assertEqual(config.load_settings({name: "45.5"}).first_attempt_max_seconds, 45.5)
        self.assertEqual(config.load_settings({name: "94.9"}).problems, ())
        # Not below the deadline, or not a usable number: the default is used.
        for value in ("95", "96", "100", "500", "0", "-1", "nan", "inf", "soon"):
            with self.subTest(value):
                settings = config.load_settings({name: value})
                self.assertEqual(settings.first_attempt_max_seconds, 60.0)
                self.assertEqual(len(settings.problems), 1)
                self.assertTrue(settings.problems[0].startswith(name + ":"))
        # The comparison uses the deadline that is in force, not its default.
        settings = config.load_settings({name: "70", total: "70"})
        self.assertEqual(settings.first_attempt_max_seconds, 60.0)
        self.assertEqual(len(settings.problems), 1)
        self.assertEqual(config.load_settings({name: "70", total: "80"}).problems, ())
        # A deadline at or below the default limit leaves nothing to reserve: no
        # time is reserved (the limit equals the deadline), and that is reported.
        for env in ({total: "60"}, {total: "30"}, {total: "30", name: "40"}):
            with self.subTest(env=env):
                settings = config.load_settings(env)
                self.assertEqual(settings.first_attempt_max_seconds, float(env[total]))
                self.assertEqual(len(settings.problems), 1)
                self.assertTrue(settings.problems[0].startswith(name + ":"))
                self.assertIn("no time is reserved", settings.problems[0])
        # A limit set below such a deadline is accepted: time is reserved again
        # and nothing is reported.
        settings = config.load_settings({total: "30", name: "20"})
        self.assertEqual(settings.first_attempt_max_seconds, 20.0)
        self.assertEqual(settings.problems, ())

    def test_no_api_key_variable_is_used_anywhere_in_the_repository_source(self) -> None:
        """T-ROUTE-11: 0 uses of the OpenAI API-key variable in our code, not only the router."""
        variable = "OPENAI_" + "API_KEY"  # built here so that this file holds no use either
        files = source_files()
        covered = {path.relative_to(ROOT).parts[0] for path in files}
        self.assertEqual(covered - set(SOURCE_FILES), set(SOURCE_ROOTS))
        self.assertIn(Path(__file__).resolve(), files)
        self.assertGreater(len(files), 30)
        uses = {
            str(path.relative_to(ROOT)): path.read_text(encoding="utf-8").count(variable)
            for path in files
        }
        self.assertEqual({name: count for name, count in uses.items() if count}, {})
        self.assertEqual(sum(uses.values()), 0)

    def test_router_source_holds_no_process_or_restart_action(self) -> None:
        """T-ROUTE-09: the router cannot restart anything; it has no call that could."""
        modules = {"subprocess", "multiprocessing", "pty", "ctypes", "shutil", "socketserver"}
        calls = {"system", "popen", "kill", "killpg", "fork", "forkpty", "posix_spawn", "startfile"}
        for path in sorted(SRC.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="ascii"))
            for node in ast.walk(tree):
                imported: list[str] = []
                if isinstance(node, ast.Import):
                    imported = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    imported = [node.module or ""]
                for name in imported:
                    self.assertNotIn(name.split(".")[0], modules, path.name)
                if isinstance(node, ast.Attribute):
                    self.assertNotIn(node.attr, calls, path.name)
                    self.assertFalse(node.attr.startswith(("exec", "spawn")), path.name)

    def test_model_tags_and_proxy_variables_stay_out_of_the_code(self) -> None:
        """T-ROUTE-11: the model tag comes from configuration; no proxy or API-key variables."""
        default_tag = config.DEFAULTS["A3_LOCAL_MODEL"]
        forbidden = ("ALL_PROXY", "HTTP_PROXY", "HTTPS_PROXY", "OPENAI_" + "API_KEY",
                     "urllib.request")  # fmt: skip
        for path in sorted(SRC.glob("*.py")):
            text = path.read_text(encoding="ascii")
            for word in forbidden:
                self.assertNotIn(word, text.replace("``ALL_PROXY``", ""), f"{path.name}: {word}")
            if path.name != "config.py":
                self.assertNotIn(default_tag, text, path.name)
                self.assertIsNone(re.search(r"gemma\d|gpt-\d", text, re.IGNORECASE), path.name)

    def test_the_router_sends_no_keep_alive_field(self) -> None:
        """T-ROUTE-11 (ADR 0034 item D6, option B): the router sends none; the laptop sets it.

        Ollama 0.40.16 answered HTTP 200 and ignored the field on ``/v1/responses``
        (planning/evidence/m2-adr0034-keep-alive-field-20261113.json), so a field
        here would look like a setting and do nothing.
        """
        field = "keep" + "_alive"  # built here so that a search for the word finds no use
        for path in sorted(SRC.glob("*.py")):
            self.assertNotIn(field, path.read_text(encoding="ascii"), path.name)
        self.assertEqual([name for name in config.DEFAULTS if "KEEP" in name], [])
        bodies = (
            {"model": "any", "input": "hi", "stream": True},
            fakes.title_request("hi"),
            {"model": "any", "input": "hi", "reasoning": {"effort": "high"}},
        )
        for body in bodies:
            for omit_tools in (False, True):
                out = json.loads(
                    rewrite.build_local_body(body, "local-model", omit_tools=omit_tools)
                )
                self.assertNotIn(field, out)
                self.assertEqual(out["reasoning"]["effort"], "low")


class StateTest(unittest.TestCase):
    def make(
        self, **env: str
    ) -> tuple[RouterState, FakeClock, list[tuple[str, dict[str, object]]]]:
        clock = FakeClock()
        events: list[tuple[str, dict[str, object]]] = []
        settings = config.load_settings(env)
        state = RouterState(settings, lambda e, f: events.append((e, f)), clock=clock)
        return state, clock, events

    def test_local_starts_down_and_follows_probe_and_request_failures(self) -> None:
        state, _, events = self.make()
        self.assertFalse(state.snapshot().local_available)
        self.assertTrue(state.record_probe(True))
        self.assertFalse(state.record_probe(True))
        self.assertTrue(state.snapshot().local_available)
        self.assertTrue(state.mark_local_down())
        self.assertFalse(state.snapshot().local_available)
        self.assertTrue(state.record_probe(True))
        changes = [f["available"] for e, f in events if e == "local_availability"]
        self.assertEqual(changes, [True, False, True])
        health = state.health()
        self.assertEqual(health["local"], {**dict(health["local"]), "available": True})  # type: ignore[call-overload]
        self.assertEqual(health["counters"], {"probe_ok": 3})

    def test_cooldown_expires(self) -> None:
        state, clock, events = self.make(A3_CLOUD_COOLDOWN_SECONDS="10")
        self.assertFalse(state.snapshot().cloud_cooldown)
        state.start_cloud_cooldown()
        self.assertTrue(state.snapshot().cloud_cooldown)
        clock.now += 9.5
        self.assertAlmostEqual(state.cloud_cooldown_remaining(), 0.5)
        clock.now += 1
        self.assertFalse(state.snapshot().cloud_cooldown)
        actives = [f["active"] for e, f in events if e == "cloud_cooldown"]
        self.assertEqual(actives, [True, False])

    def test_simulation_switch_sources(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            flag = Path(folder) / "simulate-429"
            state, _, events = self.make(A3_SIMULATE_429_FLAG_FILE=str(flag))
            self.assertEqual(state.simulate_429_sources(), [])
            flag.write_text("", encoding="ascii")
            self.assertEqual(state.simulate_429_sources(), ["flag_file"])
            state.set_simulate_429(True)
            self.assertEqual(state.simulate_429_sources(), ["switch", "flag_file"])
            flag.unlink()
            state.set_simulate_429(False)
            self.assertEqual(
                state.snapshot(),
                StateSnapshot(local_available=False, cloud_cooldown=False, simulate_429=False),
            )
            self.assertEqual([f["on"] for e, f in events if e == "simulate_429"], [True, False])
        env_on, _, _ = self.make(A3_SIMULATE_429="1")
        self.assertEqual(env_on.simulate_429_sources(), ["switch"])
        env_on.set_simulate_429(False)
        self.assertFalse(env_on.snapshot().simulate_429)

    def test_pins_expire_are_bounded_and_can_be_moved(self) -> None:
        state, clock, _ = self.make(A3_TURN_PIN_TTL_SECONDS="60", A3_TURN_PIN_MAX_ENTRIES="3")
        self.assertIsNone(state.get_pin("a"))
        for key in "abcd":
            state.put_pin(key, "id-" + key, "local", "simple_task", "m", "cli")
        self.assertEqual(state.pin_count(), 3)
        self.assertIsNone(state.get_pin("a"))
        pin = state.get_pin("b")
        assert pin is not None
        self.assertEqual((pin.request_id, pin.target, pin.calls), ("id-b", "local", 2))
        state.repin("b", "cloud", "cloud-model", "simple_task_local_unavailable")
        again = state.get_pin("b")
        assert again is not None
        self.assertEqual((again.target, again.model, again.calls), ("cloud", "cloud-model", 3))
        self.assertEqual(again.rule, "simple_task_local_unavailable")
        clock.now += 61
        self.assertIsNone(state.get_pin("b"))
        state.put_pin("e", "id-e", "cloud", "default_cloud", "m", "cli")
        self.assertEqual(state.pin_count(), 1)

    def test_prober_records_results_and_survives_a_raising_probe(self) -> None:
        state, _, _ = self.make()
        results = iter([True, False])

        def probe() -> bool:
            try:
                return next(results)
            except StopIteration:
                raise RuntimeError("probe broke") from None

        prober = HealthProber(state, probe, 60)
        self.assertTrue(prober.probe_once())
        self.assertTrue(state.snapshot().local_available)
        self.assertFalse(prober.probe_once())
        self.assertFalse(prober.probe_once())
        self.assertFalse(state.snapshot().local_available)


class ProbeConfirmationTest(unittest.TestCase):
    """ADR 0031: a failed probe must be confirmed; detection times proved on a fake clock.

    ``simulate`` builds the prober with ``build_prober``, the function the
    process itself uses, from the default settings, and runs its real loop
    (``HealthProber.run``). Only the probe and the pause between probes are
    fakes: the pause advances the clock, and the probe fails while the backend
    is down between two instants. The result is when the state reported each
    availability change.
    """

    SETTINGS = config.load_settings({})
    T_ROUTE_19_BOUND = 35.0

    def simulate(
        self,
        down_from: float,
        down_until: float,
        failing_probe_seconds: float,
        threshold: int | None = None,
        horizon: float = 400.0,
    ) -> tuple[list[tuple[float, bool]], RouterState]:
        clock = FakeClock()
        start = clock.now
        changes: list[tuple[float, bool]] = []
        self.waits: list[float] = []

        def listener(event: str, fields: dict[str, object]) -> None:
            if event == "local_availability":
                changes.append((clock.now - start, bool(fields["available"])))

        def probe() -> bool:
            up = not down_from <= clock.now - start < down_until
            if not up:
                clock.now += failing_probe_seconds
            return up

        def wait(seconds: float) -> bool:
            self.waits.append(seconds)
            clock.now += seconds
            if clock.now - start >= horizon:
                prober.stop(wait=False)
            return False

        settings = self.SETTINGS
        if threshold is not None:
            settings = replace(settings, probe_failure_threshold=threshold)
        state = RouterState(settings, listener, clock=clock)
        prober = build_prober(settings, state, probe, wait)
        prober.run()
        return changes, state

    def worst_stop_detection(self, failing_probe_seconds: float, threshold: int | None) -> float:
        """Longest time from a stop to the report, over every phase of a probe cycle."""
        interval = self.SETTINGS.probe_interval_seconds
        worst = 0.0
        for step in range(1, 301):
            stop = interval + step * interval / 300 + 0.001  # just after a probe, up to the next
            changes, _ = self.simulate(stop, 10_000.0, failing_probe_seconds, threshold)
            self.assertEqual([available for _, available in changes], [True, False])
            worst = max(worst, changes[1][0] - stop)
        return worst

    def stated_bound(self, failing_probe_seconds: float) -> float:
        settings = self.SETTINGS
        return (
            settings.probe_interval_seconds
            + (settings.probe_failure_threshold - 1) * settings.probe_retry_seconds
            + settings.probe_failure_threshold * failing_probe_seconds
        )

    def test_the_process_builds_the_prober_from_the_settings(self) -> None:
        settings = replace(
            self.SETTINGS,
            probe_interval_seconds=7.0,
            probe_failure_threshold=3,
            probe_retry_seconds=0.25,
        )
        state = RouterState(settings)
        results = iter([True, False, False, False])
        prober = build_prober(settings, state, lambda: next(results))
        waits = []
        available = []
        for _ in range(4):
            prober.probe_once()
            waits.append(prober.next_wait_seconds())
            available.append(state.snapshot().local_available)
        self.assertEqual(waits, [7.0, 0.25, 0.25, 7.0])
        self.assertEqual(available, [True, True, True, False])

    def test_one_failed_probe_between_successes_changes_nothing(self) -> None:
        # The measured flap: one probe (the second one, one interval after the
        # start) fails while Ollama loads the model; the confirming probe that
        # follows it succeeds.
        settings = self.SETTINGS
        timeout = settings.probe_timeout_seconds
        second_probe = settings.probe_interval_seconds
        changes, state = self.simulate(second_probe - 1.0, second_probe + 2.0, timeout)
        self.assertEqual(changes, [(0.0, True)])
        self.assertTrue(state.snapshot().local_available)
        counters = state.health()["counters"]
        assert isinstance(counters, dict)
        self.assertEqual(counters["probe_failed"], 1)
        # The loop itself asked for the short pause after the failure, and only then.
        interval, retry = settings.probe_interval_seconds, settings.probe_retry_seconds
        self.assertEqual(self.waits[:4], [interval, retry, interval, interval])
        # With a threshold of 1 the same single failure does report local down.
        flapping, _ = self.simulate(second_probe - 1.0, second_probe + 2.0, timeout, threshold=1)
        self.assertEqual([available for _, available in flapping], [True, False, True])

    def test_a_stall_longer_than_the_confirmation_window_is_still_reported(self) -> None:
        # The limit of the confirmation: both probes fall into a stall that lasts
        # longer than one probe timeout plus the retry pause.
        timeout = self.SETTINGS.probe_timeout_seconds
        window = timeout + self.SETTINGS.probe_retry_seconds
        self.assertEqual(window, 8.0)
        second_probe = self.SETTINGS.probe_interval_seconds
        changes, _ = self.simulate(second_probe - 1.0, second_probe + window + 0.1, timeout)
        self.assertEqual([available for _, available in changes], [True, False, True])
        # A stall that is over just before the confirming probe starts is ridden out.
        ridden, _ = self.simulate(second_probe - 1.0, second_probe + window - 0.1, timeout)
        self.assertEqual([available for _, available in ridden], [True])

    def test_second_consecutive_failure_reports_down_after_the_short_retry(self) -> None:
        settings = self.SETTINGS
        changes, _ = self.simulate(1.0, 10_000.0, 0.0)
        down_at = settings.probe_interval_seconds + settings.probe_retry_seconds
        self.assertEqual(changes, [(0.0, True), (down_at, False)])

    def test_worst_case_stop_detection_with_fast_failures_is_inside_35_seconds(self) -> None:
        worst = self.worst_stop_detection(0.0, None)
        bound = self.stated_bound(0.0)
        self.assertEqual(bound, 23.0)
        self.assertLessEqual(worst, bound)
        self.assertGreater(worst, bound - 0.2)  # the bound is reached, not merely respected
        self.assertLessEqual(worst, self.T_ROUTE_19_BOUND)

    def test_worst_case_stop_detection_when_every_probe_times_out_is_inside_35_seconds(
        self,
    ) -> None:
        # A silent host: every probe runs into the probe timeout, which is one
        # limit for the whole probe (see HardDeadlineTest in test_integration.py).
        timeout = self.SETTINGS.probe_timeout_seconds
        worst = self.worst_stop_detection(timeout, None)
        bound = self.stated_bound(timeout)
        self.assertEqual(bound, 33.0)
        self.assertLessEqual(worst, bound)
        self.assertGreater(worst, bound - 0.2)
        self.assertLessEqual(worst, self.T_ROUTE_19_BOUND)

    def test_one_successful_probe_restores_availability_within_one_interval(self) -> None:
        interval = self.SETTINGS.probe_interval_seconds
        worst = 0.0
        for step in range(1, 301):
            back = 100.0 + step * interval / 300
            changes, _ = self.simulate(1.0, back, 0.0)
            self.assertEqual([available for _, available in changes], [True, False, True])
            worst = max(worst, changes[2][0] - back)
        self.assertLessEqual(worst, interval)
        self.assertLessEqual(worst, self.T_ROUTE_19_BOUND)

    def test_success_clears_the_count_and_a_failed_request_still_marks_down_at_once(self) -> None:
        state = RouterState(self.SETTINGS)
        results = iter([True, False, True, False, True, False, False])
        prober = HealthProber(state, lambda: next(results), 30, 2, 3)
        waits = []
        for _ in range(5):
            prober.probe_once()
            waits.append(prober.next_wait_seconds())
        # Failures that are not consecutive never add up.
        self.assertTrue(state.snapshot().local_available)
        self.assertEqual(waits, [30, 3, 30, 3, 30])
        self.assertTrue(state.mark_local_down())
        self.assertFalse(state.snapshot().local_available)
        prober.probe_once()
        prober.probe_once()
        self.assertEqual(prober.next_wait_seconds(), 30)
        self.assertFalse(state.snapshot().local_available)


class LogsTest(unittest.TestCase):
    def test_default_stream_is_stdout_and_each_record_is_one_json_line(self) -> None:
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured):
            logs.JsonLogger().emit("model_call", requestId="abc", target="local", succeeded=True)
        lines = captured.getvalue().splitlines()
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0])
        self.assertEqual(record["component"], "a3-router")
        self.assertEqual(record["kind"], "model_call")
        for name in logs.BASE_FIELDS:
            self.assertIn(name, record)
        self.assertRegex(record["ts"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")

    def test_schema_has_no_content_field_and_unknown_fields_are_dropped(self) -> None:
        for name in ("content", "text", "message", "prompt", "input", "instructions", "headers",
                     "authorization", "arguments", "output", "body", "error"):  # fmt: skip
            self.assertNotIn(name, logs.ALLOWED_FIELDS)
        stream = io.StringIO()
        logs.JsonLogger(stream).emit("route_result", requestId="r", content="LEAK", text="LEAK")
        self.assertNotIn("LEAK", stream.getvalue())

    def test_values_are_reduced_to_safe_scalars(self) -> None:
        stream = io.StringIO()
        logs.JsonLogger(stream).emit(
            "route_decision",
            servedModel='model "x"\nwith spaces ' + "y" * 300,
            skipped=["cloud:rate limit", {"a": 1}],
            errorType=ValueError("LEAK"),
            latencyMs=1.23456,
        )
        record = json.loads(stream.getvalue())
        self.assertLessEqual(len(record["servedModel"]), logs.MAX_STRING_CHARS)
        self.assertIsNone(re.search(r"[\s\"]", record["servedModel"]))
        self.assertEqual(record["skipped"][0], "cloud:rate_limit")
        self.assertEqual(record["errorType"], "ValueError")
        self.assertEqual(record["latencyMs"], 1.235)
        self.assertNotIn("LEAK", stream.getvalue())

    def test_unknown_kind_is_rejected_and_a_closed_stream_is_tolerated(self) -> None:
        with self.assertRaises(ValueError):
            logs.JsonLogger(io.StringIO()).emit("chat_text")
        closed = io.StringIO()
        closed.close()
        logs.JsonLogger(closed).emit("model_call")


class SynthTest(unittest.TestCase):
    EXPECTED_ORDER = [
        "response.created",
        "response.in_progress",
        "response.output_item.added",
        "response.content_part.added",
        "response.output_text.delta",
        "response.output_text.done",
        "response.content_part.done",
        "response.output_item.done",
        "response.completed",
    ]

    def test_stream_has_the_event_order_of_a_real_text_reply(self) -> None:
        body = synth.build_sse()
        self.assertTrue(body.isascii())
        blocks = [block for block in body.decode().split("\n\n") if block]
        names = [block.splitlines()[0].removeprefix("event: ") for block in blocks]
        events = fakes.parse_sse(body)
        self.assertEqual(names, self.EXPECTED_ORDER)
        self.assertEqual([e["type"] for e in events], self.EXPECTED_ORDER)
        self.assertEqual([e["sequence_number"] for e in events], list(range(9)))
        self.assertEqual(fakes.stream_text(events), synth.UNAVAILABLE_MESSAGE)
        final = events[-1]["response"]
        assert isinstance(final, dict)
        self.assertEqual(final["status"], "completed")
        self.assertEqual(final["output"][0]["content"][0]["text"], synth.UNAVAILABLE_MESSAGE)
        self.assertEqual(final["output"][0]["role"], "assistant")
        created = events[0]["response"]
        assert isinstance(created, dict)
        self.assertEqual((created["status"], created["output"]), ("in_progress", []))
        self.assertEqual(created["id"], final["id"])
        # The head of the synthetic stream passes the router's own inspection.
        self.assertEqual(
            upstreams.inspect_event(body.split(b"\n\n")[0]),
            ("response.created", synth.SYNTHETIC_MODEL),
        )

    def test_json_reply_is_a_completed_response_object(self) -> None:
        payload = json.loads(synth.build_json("custom text"))
        self.assertEqual(payload["object"], "response")
        self.assertEqual(payload["status"], "completed")
        self.assertEqual(payload["output"][0]["content"][0]["text"], "custom text")
        self.assertEqual(
            upstreams.inspect_json_body(synth.build_json()), (False, synth.SYNTHETIC_MODEL)
        )


class RewriteTest(unittest.TestCase):
    def items(self) -> list[fakes.Json]:
        return [
            fakes.user_item("Read note.txt"),
            *fakes.tool_round("call_1", "{}", "data", fakes.OPAQUE_REASONING),
            *fakes.tool_round("call_2", "{}", "data", fakes.LOCAL_REASONING),
        ]

    def test_local_body_changes_model_effort_tools_and_keeps_the_rest(self) -> None:
        body = fakes.main_request(self.items())
        out = json.loads(rewrite.build_local_body(body, "local-model"))
        self.assertEqual(out["model"], "local-model")
        self.assertEqual(out["reasoning"], {"effort": "low", "summary": "auto"})
        self.assertEqual([tool["type"] for tool in out["tools"]], ["function", "function"])
        self.assertEqual(out["instructions"], body["instructions"])
        self.assertEqual(out["stream"], True)
        # Cloud reasoning is useless to the local model; its own reasoning stays.
        kept = [i["encrypted_content"] for i in out["input"] if i["type"] == "reasoning"]
        self.assertEqual(kept, [fakes.LOCAL_REASONING])
        self.assertEqual(len(out["input"]), len(self.items()) - 1)
        # The caller's parsed body is not modified.
        self.assertEqual(body["model"], fakes.CALLER_MODEL)
        self.assertEqual(len(fakes.tools()), 3)

    def test_local_body_without_function_tools_drops_the_tool_fields(self) -> None:
        body = dict(fakes.ask("hi"), tools=[{"type": "web_search"}])
        out = json.loads(rewrite.build_local_body(body, "local-model"))
        for key in ("tools", "tool_choice", "parallel_tool_calls"):
            self.assertNotIn(key, out)
        title = json.loads(rewrite.build_local_body(fakes.title_request("hi"), "local-model"))
        self.assertEqual(title["reasoning"], {"effort": "low"})

    def test_omit_tools_removes_the_tool_fields_and_nothing_else(self) -> None:
        # ADR 0034 item T4 option A part (3).
        body = fakes.ask("What is 12 times 9?")
        kept = json.loads(rewrite.build_local_body(body, "local-model"))
        out = json.loads(rewrite.build_local_body(body, "local-model", omit_tools=True))
        for key in rewrite.TOOL_FIELDS:
            self.assertIn(key, kept)
            self.assertNotIn(key, out)
        self.assertEqual(out, {k: v for k, v in kept.items() if k not in rewrite.TOOL_FIELDS})
        # The caller's parsed body is not modified.
        self.assertEqual(body["tools"], fakes.tools())
        self.assertEqual(body["tool_choice"], "auto")

    def test_omit_tools_never_applies_to_a_request_that_holds_tool_call_items(self) -> None:
        call, output = fakes.tool_round("call_1", "{}", "data")
        user = fakes.user_item("What is 12 times 9?")
        later = [fakes.assistant_item("done"), fakes.user_item("What is 7 plus 5?")]
        cases = {
            "tool loop": [user, call, output],
            "call only": [user, call],
            "output only": [user, output],
            "earlier turn": [user, call, output, *later],
        }
        for name, items in cases.items():
            with self.subTest(name):
                body = fakes.main_request(items)
                self.assertTrue(rewrite.holds_tool_items(body))
                out = json.loads(rewrite.build_local_body(body, "local-model", omit_tools=True))
                self.assertEqual(out, json.loads(rewrite.build_local_body(body, "local-model")))
                self.assertEqual([tool["type"] for tool in out["tools"]], ["function", "function"])
                self.assertEqual(out["tool_choice"], "auto")
        self.assertFalse(rewrite.holds_tool_items(fakes.main_request([user, *later])))
        self.assertFalse(rewrite.holds_tool_items({"input": "What is 12 times 9?"}))
        self.assertFalse(rewrite.holds_tool_items({}))

    def test_omit_tools_never_applies_when_the_caller_demands_a_tool_call(self) -> None:
        forced = ("required", {"type": "function", "name": "read_file"}, 7)
        for choice in forced:
            with self.subTest(choice=choice):
                body = dict(fakes.ask("What is 12 times 9?"), tool_choice=choice)
                out = json.loads(rewrite.build_local_body(body, "local-model", omit_tools=True))
                self.assertEqual(out["tool_choice"], choice)
                self.assertEqual(len(out["tools"]), 2)
        for choice in ("auto", "none"):
            with self.subTest(choice=choice):
                body = dict(fakes.ask("What is 12 times 9?"), tool_choice=choice)
                out = json.loads(rewrite.build_local_body(body, "local-model", omit_tools=True))
                self.assertNotIn("tools", out)
        body = fakes.ask("What is 12 times 9?")
        del body["tool_choice"]
        out = json.loads(rewrite.build_local_body(body, "local-model", omit_tools=True))
        self.assertNotIn("tools", out)

    def test_cloud_body_is_byte_identical_when_nothing_must_change(self) -> None:
        body = fakes.main_request([fakes.user_item("hi"), *self.items()[1:3]])
        raw = json.dumps(body, indent=2).encode()
        for model in ("", fakes.CALLER_MODEL):
            self.assertIs(rewrite.build_cloud_body(raw, body, model, False, "low"), raw)

    def test_cloud_body_rewrites_model_and_drops_local_reasoning(self) -> None:
        body = fakes.main_request(self.items())
        raw = json.dumps(body).encode()
        out = json.loads(rewrite.build_cloud_body(raw, body, "cloud-x", False, "low"))
        self.assertEqual(out["model"], "cloud-x")
        kept = [i["encrypted_content"] for i in out["input"] if i["type"] == "reasoning"]
        self.assertEqual(kept, [fakes.OPAQUE_REASONING])
        self.assertEqual(len(out["tools"]), 3)
        self.assertEqual(out["reasoning"], {"effort": "medium", "summary": "auto"})

    def test_crossing_targets_drops_every_encrypted_reasoning_item(self) -> None:
        body = fakes.main_request(self.items())
        raw = json.dumps(body).encode()
        cloud = json.loads(rewrite.build_cloud_body(raw, body, "", False, "low", True))
        local = json.loads(rewrite.build_local_body(body, "local-model", True))
        for out in (cloud, local):
            self.assertEqual([i["type"] for i in out["input"]].count("reasoning"), 0)
            self.assertEqual([i["type"] for i in out["input"]].count("function_call"), 2)

    def test_auxiliary_effort_none_becomes_the_cloud_minimum(self) -> None:
        body = fakes.title_request("hi")
        raw = json.dumps(body).encode()
        out = json.loads(rewrite.build_cloud_body(raw, body, "", True, "low"))
        self.assertEqual(out["reasoning"], {"effort": "low"})
        # Only auxiliary calls are touched.
        self.assertIs(rewrite.build_cloud_body(raw, body, "", False, "low"), raw)

    def test_opaque_token_shape(self) -> None:
        self.assertTrue(rewrite.is_opaque_token(fakes.OPAQUE_REASONING))
        self.assertFalse(rewrite.is_opaque_token(fakes.LOCAL_REASONING))
        self.assertFalse(rewrite.is_opaque_token("short"))
        self.assertFalse(rewrite.is_opaque_token(None))


class UpstreamHelpersTest(unittest.TestCase):
    def test_forward_headers(self) -> None:
        caller = [
            ("Host", "127.0.0.1:1"), ("Connection", "keep-alive"), ("Content-Length", "5"),
            ("Accept-Encoding", "gzip"), ("Authorization", "Bearer x"), ("session_id", "api-1"),
            ("ChatGPT-Account-ID", "acct"), ("originator", "codex_cli_rs"), ("X-Other", "1"),
        ]  # fmt: skip
        cloud = dict(upstreams.forward_headers(caller, local=False))
        self.assertEqual(
            cloud,
            {"Authorization": "Bearer x", "session_id": "api-1", "ChatGPT-Account-ID": "acct",
             "originator": "codex_cli_rs", "X-Other": "1"},
        )  # fmt: skip
        local = dict(upstreams.forward_headers(caller, local=True))
        self.assertEqual(local, {"session_id": "api-1", "X-Other": "1"})

    def test_endpoint_parsing(self) -> None:
        cloud = upstreams.Endpoint.parse("https://chatgpt.com/backend-api/codex")
        self.assertEqual((cloud.scheme, cloud.host, cloud.port), ("https", "chatgpt.com", 443))
        self.assertEqual(
            (cloud.base_path, cloud.host_header), ("/backend-api/codex", "chatgpt.com")
        )
        local = upstreams.local_endpoint(config.load_settings({}))
        self.assertEqual(
            (local.port, local.base_path, local.host_header), (11434, "", "127.0.0.1:11434")
        )

    def test_tags_must_list_the_configured_model(self) -> None:
        body = json.dumps({"models": [{"name": "a:1", "model": "a:1"}, {"name": "b:latest"}]})
        self.assertTrue(upstreams.tags_list_model(body.encode(), "a:1"))
        self.assertTrue(upstreams.tags_list_model(body.encode(), "b"))
        self.assertFalse(upstreams.tags_list_model(body.encode(), "a:2"))
        self.assertFalse(upstreams.tags_list_model(b"not json", "a:1"))
        self.assertFalse(upstreams.tags_list_model(b"[]", "a:1"))
        self.assertFalse(upstreams.tags_list_model(b'{"models": 5}', "a:1"))

    def test_event_and_body_inspection(self) -> None:
        created = fakes.ok_stream("m-1", "hi")[0]
        self.assertEqual(upstreams.inspect_event(created), ("response.created", "m-1"))
        self.assertEqual(upstreams.inspect_event(b"event: error\ndata: not json"), ("error", ""))
        self.assertEqual(upstreams.inspect_event(b": comment"), ("", ""))
        self.assertEqual(upstreams.inspect_json_body(b'{"model":"m","error":null}'), (False, "m"))
        self.assertEqual(upstreams.inspect_json_body(b'{"error":{"code":"x"}}'), (True, ""))
        self.assertEqual(upstreams.inspect_json_body(b"<html>"), (True, ""))

    def test_failure_scanner_finds_a_marker_split_across_chunks(self) -> None:
        scanner = upstreams.FailureScanner()
        scanner.feed(b"event: response.output_text.delta\ndata: {}\n\nevent: respon")
        self.assertFalse(scanner.failed)
        scanner.feed(b"se.failed\ndata: {}\n\n")
        self.assertTrue(scanner.failed)

    def test_error_text_holds_kind_status_and_type_only(self) -> None:
        error = upstreams.UpstreamError("http_status", 503, OSError("LEAK detail"))
        self.assertEqual(str(error), "http_status status=503 cause=OSError")
        self.assertNotIn("LEAK", repr(error))


class AdminAddressTest(unittest.TestCase):
    def test_only_loopback_addresses_pass(self) -> None:
        for address in ("127.0.0.1", "127.8.9.10", "::1", "::ffff:127.0.0.1"):
            self.assertTrue(is_loopback_address(address), address)
        for address in ("10.0.0.5", "192.168.1.2", "100.64.0.1", "8.8.8.8", "::ffff:10.0.0.1",
                        "fe80::1%en0", "2001:db8::1", "", "localhost", "0.0.0.0"):  # fmt: skip
            self.assertFalse(is_loopback_address(address), address)

    def test_forwarded_requests_are_refused_even_from_loopback(self) -> None:
        self.assertTrue(admin_allowed("127.0.0.1", ["Host", "Content-Type"]))
        self.assertFalse(admin_allowed("127.0.0.1", ["Host", "X-Forwarded-For"]))
        self.assertFalse(admin_allowed("127.0.0.1", ["forwarded"]))
        self.assertFalse(admin_allowed("10.1.2.3", ["Host"]))


if __name__ == "__main__":
    unittest.main()
