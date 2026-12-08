"""The headless demo driver (evals/release/demo_driver.py) with a fake page session, a fake clock and fake clients.

Nothing here starts a browser, a service or a database; the evidence of the three checks is the live runs' own
logs (ADR 0040, item 5). The beat content below is test content only: the real content is registered after M9.

Checks: T-GATE-81, T-GATE-82, T-GATE-83
"""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import io
import json
import sys
import tempfile
import unittest
from collections.abc import Mapping
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT))

from evals.release import demo_driver as dd  # noqa: E402

SENTINEL = "sentinel-value-must-not-appear"
COOKIE = "cookie-value-must-not-appear"
FORM_TOKEN = "form-token-must-not-appear"
COMMIT = hashlib.sha1(b"release-candidate").hexdigest()
DIGESTS = [
    {"service": name, "digest": "sha256:" + hashlib.sha256(name.encode()).hexdigest()}
    for name in ("counterparty", "desk", "gate")
]
RC = {
    "schema": "a4-rc-record/1",
    "commit": COMMIT,
    "images": [{**item, "image": item["service"], "build_id": "build-0001"} for item in reversed(DIGESTS)],
}
PINNED = "pinned-model-1"
SERVICES = {"desk": "http://127.0.0.1:18080", "gate": "http://127.0.0.1:18081"}


class FakeClock:
    def __init__(self) -> None:
        self.t = 100.0
        self.base = dt.datetime(2026, 12, 1, 9, 0, tzinfo=dt.UTC)

    def monotonic(self) -> float:
        return self.t

    def utc(self) -> dt.datetime:
        return self.base + dt.timedelta(seconds=self.t)

    def advance(self, seconds: float) -> None:
        self.t += seconds

    def clock(self) -> dd.Clock:
        return dd.Clock(self.monotonic, self.utc)


class FakeSession:
    """Records every call; answers the driver's address expressions as a page of desk would."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.page = SERVICES["desk"] + "/"

    def open(self, url: str, settle_seconds: float = 0.5) -> int | None:
        self.calls.append(("open", url))
        self.page = url
        return 200

    def submit(self, form_id: str, settle_seconds: float = 0.5) -> int | None:
        self.calls.append(("submit", form_id))
        return 200

    def click(self, selector: str, settle_seconds: float = 0.5) -> int | None:
        self.calls.append(("click", selector))
        return 200

    def fetch(self, path: str, form: Mapping[str, str]) -> dict[str, Any]:
        self.calls.append(("fetch", path))
        return {"status": 200, "body": "ok"}

    def dom(self) -> str:
        return "<html></html>"

    def evaluate(self, expression: str) -> Any:
        self.calls.append(("evaluate", expression))
        if "getElementById" in expression:
            return ["post", SERVICES["desk"] + "/intake"]
        if "querySelectorAll" in expression:
            return SERVICES["gate"] + "/approvals/7?tab=packet"
        if expression.startswith("new URL("):
            return SERVICES["gate"] + json.loads(expression[len("new URL(") : expression.index(",")])
        return None

    def screenshot(self, path: Path) -> None:
        self.calls.append(("screenshot", path.name))
        path.write_bytes(b"png")

    def send(self, method: str, params: Mapping[str, Any] | None = None, timeout: float = 60.0) -> dict[str, Any]:
        self.calls.append(("send", method))
        return {}

    def set_cookie(self, url: str, name: str, value: str) -> None:
        self.calls.append(("set_cookie", name))


class FakeClient:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str]] = []

    def request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        self.requests.append((method, path))
        return {"status": 200}


def passing(clock: FakeClock, seconds: float = 30.0) -> dd.BeatContent:
    def content(context: dd.BeatContext) -> list[dd.Assertion]:
        clock.advance(seconds)
        return [dd.page_assertion("page shows it", True), dd.database_assertion("row exists", True, {"rows": 1})]

    return content


def full_registry(clock: FakeClock, seconds: float = 30.0) -> dd.Registry:
    registry = dd.Registry()
    for number in range(1, 12):
        registry.add(f"beat-{number}", passing(clock, seconds))
    return registry


class DriverCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name)
        self.clock = FakeClock()
        self.session = FakeSession()
        self.storyboard = dd.load_storyboard()

    def run_board(
        self, registry: dd.Registry, *, run_id: str = "run-1", stage: dd.Stage | None = None, **kwargs: Any
    ) -> tuple[Path, dict[str, Any]]:
        stage = stage or dd.Stage(self.session, SERVICES)
        return dd.run_storyboard(
            kwargs.pop("storyboard", self.storyboard),
            registry,
            stage,
            out=self.out,
            run_id=run_id,
            rc=RC,
            clock=self.clock.clock(),
            **kwargs,
        )


class StoryboardTest(unittest.TestCase):
    def test_the_current_storyboard_gives_eleven_beats(self) -> None:
        board = dd.load_storyboard()
        self.assertEqual([beat.id for beat in board.beats], [f"beat-{n}" for n in range(1, 12)])
        self.assertEqual(board.segments, 11)
        self.assertEqual(board.beats[0].start_seconds, 0)
        self.assertEqual(board.beats[-1].end_seconds, 7 * 60 + 46)
        self.assertEqual(board.beats[3].planned_seconds, 48)
        self.assertIn("A2A", board.beats[3].title)
        self.assertEqual(board.sha256, hashlib.sha256(dd.STORYBOARD.read_bytes()).hexdigest())

    def test_a_beat_is_cut_by_a_parameter_with_its_reason(self) -> None:
        board = dd.load_storyboard(cut={4}, cut_reason="ADR 0004 rule 4")
        self.assertEqual(len(board.beats), 10)
        self.assertNotIn("beat-4", [beat.id for beat in board.beats])
        self.assertEqual(board.as_json()["cut"], [{"beat": "beat-4", "planned_seconds": 48}])
        self.assertEqual(board.as_json()["segments"], 11)
        with self.assertRaises(dd.StoryboardError):
            dd.load_storyboard(cut={4})
        with self.assertRaises(dd.StoryboardError):
            dd.load_storyboard(cut={12}, cut_reason="no such beat")

    def test_rows_out_of_order_or_with_gaps_are_refused(self) -> None:
        row = "| Beat {} | {} to {} | none | shown |"
        with self.assertRaises(dd.StoryboardError):
            dd.parse_storyboard("\n".join([row.format(1, "0:00", "0:10"), row.format(3, "0:10", "0:20")]))
        with self.assertRaises(dd.StoryboardError):
            dd.parse_storyboard("\n".join([row.format(1, "0:00", "0:10"), row.format(2, "0:12", "0:20")]))
        with self.assertRaises(dd.StoryboardError):
            dd.parse_storyboard("no table here")

    def test_the_registry_refuses_a_duplicate_and_a_malformed_id(self) -> None:
        registry = dd.Registry()
        registry.add("beat-2", lambda context: [])
        with self.assertRaises(dd.DriverError):
            registry.add("beat-2", lambda context: [])
        with self.assertRaises(dd.DriverError):
            registry.add("Beat 3", lambda context: [])

        @registry.beat("beat-10")
        def content(context: dd.BeatContext) -> list[dd.Assertion]:
            return []

        self.assertEqual(registry.ids(), ["beat-2", "beat-10"])


class RunTest(DriverCase):
    def test_beats_run_in_order_and_a_full_pass_passes(self) -> None:
        order: list[str] = []
        registry = dd.Registry()
        for number in range(1, 12):

            def content(context: dd.BeatContext) -> list[dd.Assertion]:
                order.append(context.beat.id)
                self.clock.advance(40.0)
                return [dd.page_assertion("shown", True)]

            registry.add(f"beat-{number}", content)
        path, log = self.run_board(registry)
        self.assertEqual(path, self.out / "run-1.json")
        self.assertEqual(order, [f"beat-{n}" for n in range(1, 12)])
        self.assertEqual(log["schema"], dd.RUN_SCHEMA)
        self.assertEqual(log["verdict"], dd.PASS)
        self.assertEqual((log["beats_passed"], log["beats_total"]), (11, 11))
        self.assertEqual([beat["beat"] for beat in log["beats"]], order)
        self.assertEqual(log["commit"], COMMIT)
        self.assertEqual(log["image_digests"], DIGESTS)
        first = log["beats"][0]
        self.assertEqual(first["seconds"], 40.0)
        self.assertEqual(first["started_at_utc"], "2026-12-01T09:01:40.000Z")
        self.assertEqual(first["screenshot"], "run-1/beat-1-end.png")
        self.assertTrue((self.out / first["screenshot"]).is_file())
        self.assertTrue(path.read_bytes().isascii())
        with self.assertRaises(dd.DriverError):
            self.run_board(registry)  # the log exists: never overwritten

    def test_a_beat_without_content_is_not_implemented_and_never_a_pass(self) -> None:
        registry = dd.Registry()
        registry.add("beat-1", passing(self.clock))
        _, log = self.run_board(registry)
        verdicts = [beat["verdict"] for beat in log["beats"]]
        self.assertEqual(verdicts[0], dd.PASS)
        self.assertEqual(set(verdicts[1:]), {dd.NOT_IMPLEMENTED})
        self.assertEqual(log["verdict"], dd.FAIL)
        self.assertEqual(log["beats_passed"], 1)

    def test_a_failing_assertion_fails_the_run_and_later_beats_still_run(self) -> None:
        registry = full_registry(self.clock)
        registry._content["beat-5"] = lambda context: [dd.database_assertion("payment row", False, {"rows": 0})]
        _, log = self.run_board(registry)
        verdicts = [beat["verdict"] for beat in log["beats"]]
        self.assertEqual(verdicts[4], dd.FAIL)
        self.assertEqual(verdicts[5:], [dd.PASS] * 6)
        self.assertEqual(log["verdict"], dd.FAIL)
        _, stopped = self.run_board(registry, run_id="run-2", stop_on_failure=True)
        self.assertEqual([beat["verdict"] for beat in stopped["beats"]][5:], [dd.NOT_RUN] * 6)

    def test_an_exception_is_an_error_that_stops_the_run_with_every_beat_recorded(self) -> None:
        registry = full_registry(self.clock)

        def broken(context: dd.BeatContext) -> list[dd.Assertion]:
            raise RuntimeError("the page has no form intake")

        registry._content["beat-3"] = broken
        _, log = self.run_board(registry)
        beats = log["beats"]
        self.assertEqual(len(beats), 11)
        self.assertEqual(beats[2]["verdict"], dd.ERROR)
        self.assertEqual(beats[2]["error"], {"type": "RuntimeError", "message": "the page has no form intake"})
        self.assertEqual([beat["verdict"] for beat in beats[3:]], [dd.NOT_RUN] * 8)
        self.assertEqual(log["verdict"], dd.FAIL)

    def test_a_beat_with_no_assertion_or_a_wrong_return_fails(self) -> None:
        registry = full_registry(self.clock)
        registry._content["beat-1"] = lambda context: []
        registry._content["beat-2"] = lambda context: ["not an assertion"]  # type: ignore[list-item]
        _, log = self.run_board(registry)
        self.assertEqual(log["beats"][0]["verdict"], dd.FAIL)
        self.assertEqual(log["beats"][0]["reason"], "the beat returned no assertion")
        self.assertEqual(log["beats"][1]["verdict"], dd.ERROR)

    def test_content_for_a_beat_the_storyboard_lacks_fails_the_run(self) -> None:
        registry = full_registry(self.clock)
        registry.add("beat-12", passing(self.clock))
        _, log = self.run_board(registry)
        self.assertEqual(log["content_for_unknown_beats"], ["beat-12"])
        self.assertEqual(log["verdict"], dd.FAIL)

    def test_a_cut_beat_is_not_played(self) -> None:
        registry = full_registry(self.clock)
        board = dd.load_storyboard(cut={4}, cut_reason="ADR 0004 rule 4")
        _, log = self.run_board(registry, storyboard=board)
        self.assertEqual(log["beats_total"], 10)
        self.assertEqual(log["verdict"], dd.PASS)
        self.assertEqual(log["storyboard"]["cut"], [{"beat": "beat-4", "planned_seconds": 48}])

    def test_routes_cuts_and_model_calls_are_logged_without_hosts(self) -> None:
        client = FakeClient()
        registry = full_registry(self.clock)

        def working(context: dd.BeatContext) -> list[dd.Assertion]:
            self.assertEqual(context.open("desk", "/"), 200)
            context.submit("intake")
            context.click("a.packet")
            context.fetch("/approvals/7/decision", {"outcome": "approve"})
            context.call("controller", "GET", "/inbox")
            context.cut("model-call-0042", 12.5, "model wait 12.5 s")
            return [dd.page_assertion("worked", True)]

        registry._content["beat-6"] = working
        calls = [{"call": "model-call-0042", "model": PINNED, "mode": "live", "prompt": "never logged"}]
        stage = dd.Stage(self.session, SERVICES, {"controller": client}, model_calls=lambda: calls)
        path, log = self.run_board(registry, stage=stage)
        beat = log["beats"][5]
        self.assertEqual(
            [(r["method"], r["service"], r["path"], r["via"]) for r in beat["routes"]],
            [
                ("GET", "desk", "/", "navigate"),
                ("POST", "desk", "/intake", "submit"),
                ("GET", "gate", "/approvals/7", "click"),
                ("POST", "gate", "/approvals/7/decision", "fetch"),
                ("GET", "gate", "/inbox", "client"),
            ],
        )
        self.assertTrue(beat["routes"][2]["query"])
        self.assertEqual(beat["cuts"], [{"trace": "model-call-0042", "seconds": 12.5, "label": "model wait 12.5 s"}])
        self.assertEqual(client.requests, [("GET", "/inbox")])
        self.assertIn({"method": "GET", "service": "gate", "path": "/inbox"}, log["routes"])
        self.assertEqual(log["model_calls"], [{"call": "model-call-0042", "model": PINNED, "mode": "live"}])
        text = path.read_text(encoding="ascii")
        self.assertNotIn("127.0.0.1", text)
        self.assertNotIn("never logged", text)

    def test_a_cut_without_its_trace_reference_is_an_error(self) -> None:
        registry = full_registry(self.clock)

        def unlabelled(context: dd.BeatContext) -> list[dd.Assertion]:
            context.cut("", 3.0, "model wait")
            return [dd.page_assertion("never reached", True)]

        registry._content["beat-2"] = unlabelled
        _, log = self.run_board(registry)
        self.assertEqual(log["beats"][1]["verdict"], dd.ERROR)
        self.assertEqual(log["beats"][1]["error"]["type"], "DriverError")

    def test_passwords_cookies_and_form_tokens_never_reach_the_log(self) -> None:
        registry = full_registry(self.clock)

        def leaky(context: dd.BeatContext) -> list[dd.Assertion]:
            context.set_cookie("gate", "session", COOKIE)
            return [
                dd.page_assertion("echo", True, f"the page said {SENTINEL} and {COOKIE}"),
                dd.page_assertion("form", True, f'<input name="form_token" value="{FORM_TOKEN}">'),
                dd.database_assertion("row", True, {"password": "other-password-value", "form_token": FORM_TOKEN}),
                dd.page_assertion("header", True, f"Authorization: Bearer {FORM_TOKEN}"),
            ]

        def raises(context: dd.BeatContext) -> list[dd.Assertion]:
            raise RuntimeError(f"sign-in with {SENTINEL} refused")

        registry._content["beat-1"] = leaky
        registry._content["beat-2"] = raises
        stage = dd.Stage(self.session, SERVICES, secrets={SENTINEL})
        path, log = self.run_board(registry, stage=stage)
        text = path.read_text(encoding="ascii")
        for value in (SENTINEL, COOKIE, FORM_TOKEN, "other-password-value"):
            self.assertNotIn(value, text)
        self.assertIn(dd.REDACTED, text)
        self.assertEqual(log["beats"][1]["error"]["message"], f"sign-in with {dd.REDACTED} refused")


class PendingTest(DriverCase):
    """Database assertions decided after the last beat (the deployed reads of a cloud run)."""

    def test_pending_assertions_are_decided_after_the_last_beat_in_beat_order(self) -> None:
        order: list[str] = []
        registry = full_registry(self.clock)

        def later(name: str, passed: bool) -> dd.Pending:
            def decide() -> dd.Assertion:
                order.append(name)
                return dd.database_assertion(name, passed, {"rows": int(passed)})

            return dd.pending_assertion(name, decide)

        def beat(name: str, passed: bool) -> dd.BeatContent:
            def content(context: dd.BeatContext) -> list[dd.Assertion | dd.Pending]:
                order.append(context.beat.id)
                self.clock.advance(10.0)
                return [dd.page_assertion("page", True), later(name, passed)]

            return content

        registry._content["beat-2"] = beat("upload row", True)
        registry._content["beat-7"] = beat("canary row", False)
        _, log = self.run_board(registry)
        self.assertEqual(order, ["beat-2", "beat-7", "upload row", "canary row"])
        beats = log["beats"]
        self.assertEqual((beats[1]["verdict"], beats[1]["pending"]), (dd.PASS, 0))
        self.assertEqual([item["name"] for item in beats[1]["assertions"]], ["page", "upload row"])
        self.assertEqual(beats[6]["verdict"], dd.FAIL)
        self.assertEqual(beats[6]["reason"], "an assertion failed")
        self.assertEqual(log["pending_decided"], 2)
        self.assertIsNotNone(log["settled_at_utc"])
        self.assertEqual(log["verdict"], dd.FAIL)

    def test_a_raising_or_empty_decision_fails_and_a_failed_page_assertion_fails_at_once(self) -> None:
        registry = full_registry(self.clock)

        def raising() -> dd.Assertion:
            raise RuntimeError("the deployed read exited 2")

        registry._content["beat-3"] = lambda context: [dd.pending_assertion("mismatch row", raising)]
        registry._content["beat-4"] = lambda context: [dd.pending_assertion("frames", lambda: None)]  # type: ignore[arg-type,return-value]
        registry._content["beat-5"] = lambda context: [
            dd.page_assertion("viewer", False),
            dd.pending_assertion("rounds", lambda: dd.database_assertion("rounds", True)),
        ]
        _, log = self.run_board(registry)
        beats = log["beats"]
        self.assertEqual(beats[2]["verdict"], dd.FAIL)
        self.assertEqual(beats[2]["assertions"][0]["detail"], {"error": "RuntimeError: the deployed read exited 2"})
        self.assertEqual(beats[3]["verdict"], dd.FAIL)
        self.assertEqual(beats[3]["assertions"][0]["detail"], {"error": "the pending assertion decided nothing"})
        self.assertEqual(beats[4]["verdict"], dd.FAIL)
        self.assertEqual(len(beats[4]["assertions"]), 2)

    def test_a_run_without_pending_assertions_records_no_settling(self) -> None:
        _, log = self.run_board(full_registry(self.clock))
        self.assertEqual((log["pending_decided"], log["settled_at_utc"], log["settle_seconds"]), (0, None, None))
        self.assertEqual({beat["pending"] for beat in log["beats"]}, {0})

    def test_beats_share_the_run_id_and_a_memo_that_never_reaches_the_log(self) -> None:
        registry = full_registry(self.clock)
        seen: list[Any] = []

        def first(context: dd.BeatContext) -> list[dd.Assertion]:
            context.memo["case"] = SENTINEL
            return [dd.page_assertion("stored", True)]

        def second(context: dd.BeatContext) -> list[dd.Assertion]:
            seen.extend([context.run_id, context.memo.get("case")])
            return [dd.page_assertion("read", True)]

        registry._content["beat-1"] = first
        registry._content["beat-2"] = second
        path, _ = self.run_board(registry, run_id="run-memo")
        self.assertEqual(seen, ["run-memo", SENTINEL])
        self.assertNotIn(SENTINEL, path.read_text(encoding="ascii"))


def run_log(run: str, verdict: str = dd.PASS, **overrides: Any) -> dict[str, Any]:
    """A run log as the driver writes it, with beats of 50 s and one cut in beat 2."""
    beats = []
    for number in range(1, 12):
        cuts = [{"trace": f"model-call-{number}", "seconds": 10.0, "label": "model wait 10 s"}] if number == 2 else []
        beats.append({"beat": f"beat-{number}", "verdict": dd.PASS, "seconds": 50.0, "cuts": cuts})
    if verdict != dd.PASS:
        beats[6]["verdict"] = dd.FAIL
    log: dict[str, Any] = {
        "schema": dd.RUN_SCHEMA,
        "run": run,
        "commit": COMMIT,
        "image_digests": DIGESTS,
        "storyboard": {"sha256": "f" * 64, "played": [beat["beat"] for beat in beats]},
        "beats": beats,
        "model_calls": [{"call": "c-1", "model": PINNED, "mode": "live"}],
        "verdict": verdict,
    }
    log.update(overrides)
    return log


class SummaryTest(unittest.TestCase):
    def logs(self, failures: int, runs: int = 20) -> list[dict[str, Any]]:
        return [run_log(f"run-{n:02d}", dd.FAIL if n < failures else dd.PASS) for n in range(runs)]

    def test_nineteen_of_twenty_pass_and_eighteen_do_not(self) -> None:
        report = dd.summarize(self.logs(1), rc=RC, pinned_model=PINNED)
        self.assertTrue(report["pass"], report["criteria"])
        self.assertEqual((report["passes"], report["of"]), (19, 20))
        beat_7 = next(item for item in report["per_beat"] if item["beat"] == "beat-7")
        self.assertEqual((beat_7["passed"], beat_7["of"]), (19, 20))
        self.assertFalse(dd.summarize(self.logs(2), rc=RC, pinned_model=PINNED)["pass"])
        self.assertFalse(dd.summarize(self.logs(0, runs=19), rc=RC, pinned_model=PINNED)["pass"])
        self.assertTrue(report["open"])

    def test_the_commit_digests_and_model_must_match(self) -> None:
        for change in (
            {"commit": hashlib.sha1(b"other").hexdigest()},
            {"image_digests": DIGESTS[:2]},
            {"model_calls": [{"call": "c-1", "model": PINNED, "mode": "test double"}]},
            {"model_calls": [{"call": "c-1", "model": "another-model", "mode": "live"}]},
            {"model_calls": None},
        ):
            logs = self.logs(0)
            logs[3].update(change)
            self.assertFalse(dd.summarize(logs, rc=RC, pinned_model=PINNED)["pass"], change)

    def test_run_ids_must_differ(self) -> None:
        logs = self.logs(0)
        logs[1]["run"] = logs[0]["run"]
        self.assertFalse(dd.summarize(logs, rc=RC, pinned_model=PINNED)["pass"])


class TimedTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "reading.json"

    def narration(self, seconds: float, skip: str | None = None) -> dd.Narration:
        segments = [{"beat": f"beat-{n}", "seconds": seconds} for n in range(1, 12) if f"beat-{n}" != skip]
        self.path.write_text(json.dumps({"schema": dd.NARRATION_SCHEMA, "segments": segments}), encoding="ascii")
        return dd.read_narration(self.path)

    def test_each_segment_is_the_longer_of_beat_less_cuts_and_narration(self) -> None:
        narration = self.narration(45.0)
        self.assertEqual(narration.sha256, hashlib.sha256(self.path.read_bytes()).hexdigest())
        report = dd.timed_runs([run_log(f"t-{n}") for n in range(3)], narration, rc=RC, pinned_model=PINNED)
        segments = report["runs"][0]["segments"]
        self.assertEqual(segments[0]["segment_seconds"], 50.0)  # beat 50 s, narration 45 s
        self.assertEqual(segments[1]["segment_seconds"], 45.0)  # beat 50 s less a 10 s cut, narration 45 s
        self.assertEqual(segments[1]["cuts"], [{"trace": "model-call-2", "seconds": 10.0, "label": "model wait 10 s"}])
        self.assertEqual(report["runs"][0]["seconds"], 545.0)
        self.assertTrue(report["pass"], report["criteria"])

    def test_the_window_and_the_run_count_are_enforced(self) -> None:
        long_reading = self.narration(60.0)  # 11 x 60 s = 660 s
        self.assertFalse(
            dd.timed_runs([run_log(f"t-{n}") for n in range(3)], long_reading, rc=RC, pinned_model=PINNED)["pass"]
        )
        reading = self.narration(45.0)
        self.assertFalse(
            dd.timed_runs([run_log(f"t-{n}") for n in range(2)], reading, rc=RC, pinned_model=PINNED)["pass"]
        )
        failing = [run_log("t-0", dd.FAIL), run_log("t-1"), run_log("t-2")]
        self.assertFalse(dd.timed_runs(failing, reading, rc=RC, pinned_model=PINNED)["pass"])

    def test_narration_is_never_estimated(self) -> None:
        reading = self.narration(45.0, skip="beat-5")
        report = dd.timed_runs([run_log(f"t-{n}") for n in range(3)], reading, rc=RC, pinned_model=PINNED)
        self.assertIsNone(report["runs"][0]["seconds"])
        self.assertFalse(report["pass"])
        self.path.write_text(json.dumps({"schema": "other", "segments": []}), encoding="ascii")
        with self.assertRaises(dd.DriverError):
            dd.read_narration(self.path)

    def test_a_cut_without_its_trace_fails(self) -> None:
        logs = [run_log(f"t-{n}") for n in range(3)]
        logs[1]["beats"][1]["cuts"][0]["trace"] = ""
        self.assertFalse(dd.timed_runs(logs, self.narration(45.0), rc=RC, pinned_model=PINNED)["pass"])


class CommandLineTest(unittest.TestCase):
    def test_summary_writes_a_new_report_and_refuses_an_existing_one(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            runs = []
            for n in range(20):
                path = root / f"run-{n:02d}.json"
                path.write_text(json.dumps(run_log(f"run-{n:02d}")), encoding="ascii")
                runs.append(str(path))
            (root / "rc.json").write_text(json.dumps(RC), encoding="ascii")
            arguments = ["summary", "--runs", *runs, "--rc", str(root / "rc.json"), "--pinned-model", PINNED]
            out = root / "summary.json"
            printed = io.StringIO()
            with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
                self.assertEqual(dd.main([*arguments, "--out", str(out)]), 0)
                self.assertEqual(dd.main([*arguments, "--out", str(out)]), 2)
            self.assertEqual(json.loads(out.read_text(encoding="ascii"))["schema"], dd.SUMMARY_SCHEMA)


if __name__ == "__main__":
    unittest.main()
