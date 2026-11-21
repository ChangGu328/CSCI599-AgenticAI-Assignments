"""The A-1 gate (supports T-GATE-10) and the command-line entry points, which act only with --live
and always write the record of a live run, also when the probe stops early. Error text that a
record keeps in part is redacted before it is cut."""

from __future__ import annotations

import contextlib
import copy
import io
import json
import tempfile
import unittest
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import httpx
from cloudspike import commands, deploy, names, probe, teardown
from cloudspike.a2a_link import probe as a2a_probe
from cloudspike.a2a_link.client import CANCELED, COMPLETED, INPUT_REQUIRED
from cloudspike.probing import BODY_TEXT_LIMIT, Answer, ProbeContext, gate, new_record
from cloudspike.runner import Outcome, shown

from .fakes import DESK_URL, GATE_URL, PROJECT, PROJECT_NUMBER, FakeRunner, exactly, failed, left_in_part, ok

CARD = {"method": "GET /.well-known/agent-card.json", "a2a_version": "1.0", "status": 200, "revision": "rev-1"}


def exchange(method: str, revision: str = "rev-1", version: str | None = "1.0") -> dict[str, Any]:
    return {"method": method, "a2a_version": version, "status": 200, "revision": revision}


def a1_record() -> dict[str, Any]:
    trip = {
        "passed": True,
        "states": [INPUT_REQUIRED, COMPLETED, COMPLETED],
        "exchanges": [CARD, exchange("SendMessage"), exchange("SendMessage"), exchange("GetTask")],
    }
    park = {"passed": True, "task_id": "task-1", "context_id": "ctx-1", "exchanges": [CARD, exchange("SendMessage")]}
    resume = {
        "passed": True,
        "states": [INPUT_REQUIRED, COMPLETED, COMPLETED],
        "exchanges": [
            CARD,
            exchange("GetTask", "rev-2"),
            exchange("SendMessage", "rev-2"),
            exchange("GetTask", "rev-2"),
        ],
    }
    cancel = {
        "passed": True,
        "states": [INPUT_REQUIRED, CANCELED, CANCELED],
        "exchanges": [CARD, exchange("SendMessage"), exchange("CancelTask"), exchange("GetTask")],
    }
    return {
        "service_health": {
            names.DESK: {"a2a_sdk_version": "1.3.1"},
            names.GATE: {"a2a_sdk_version": "1.3.1", "task_store": "DatabaseTaskStore"},
        },
        "round_trips": [copy.deepcopy(trip) for _ in range(a2a_probe.ROUND_TRIPS)],
        "forced_revision": {
            "park": park,
            "revision_before": "rev-1",
            "resume": resume,
            "revision_of_get_after": "rev-2",
            "task_row": {"found": True, "id": "task-1", "state": COMPLETED},
        },
        "cancel": cancel,
    }


class A1GateTests(unittest.TestCase):
    def test_a_passing_record_passes_and_proposes_blocking_sends(self) -> None:
        result = gate(a2a_probe.evaluate(a1_record()))
        self.assertEqual([c["name"] for c in result["conditions"] if not c["passed"]], [])
        choice = a2a_probe.choice(result)
        self.assertEqual(choice["proposed_choice"], "blocking sends only")
        self.assertEqual(choice["go"], "go")

    def test_each_broken_fact_fails_its_condition(self) -> None:
        def nineteen(record: dict[str, Any]) -> None:
            record["round_trips"][3]["passed"] = False

        def legacy_name(record: dict[str, Any]) -> None:
            record["cancel"]["exchanges"][1]["method"] = "message/send"

        def no_header(record: dict[str, Any]) -> None:
            record["round_trips"][0]["exchanges"][1]["a2a_version"] = None

        def same_revision(record: dict[str, Any]) -> None:
            record["forced_revision"]["revision_of_get_after"] = "rev-1"

        def memory_store(record: dict[str, Any]) -> None:
            record["service_health"][names.GATE]["task_store"] = "InMemoryTaskStore"

        def cancel_failed(record: dict[str, Any]) -> None:
            record["cancel"]["passed"] = False

        def old_sdk(record: dict[str, Any]) -> None:
            record["service_health"][names.DESK]["a2a_sdk_version"] = "1.3.0"

        cases = [
            ("round-trips", nineteen),
            ("method-names-1.0", legacy_name),
            ("version-header-1.0", no_header),
            ("task-read-back-after-new-revision", same_revision),
            ("task-read-back-after-new-revision", memory_store),
            ("cancel-parked-task", cancel_failed),
            ("sdk-version", old_sdk),
        ]
        for name, breakage in cases:
            record = a1_record()
            breakage(record)
            failing = [c.name for c in a2a_probe.evaluate(record) if not c.passed]
            self.assertEqual(failing, [name], breakage.__name__)

    def test_a_failed_gate_proposes_no_choice(self) -> None:
        choice = a2a_probe.choice({"passed": False})
        self.assertIsNone(choice["proposed_choice"])
        self.assertTrue(choice["go"].startswith("no-go"))

    def test_revision_of_reads_the_first_matching_exchange(self) -> None:
        case = {"exchanges": [CARD, exchange("SendMessage", "rev-9")]}
        self.assertEqual(a2a_probe.revision_of(case, "SendMessage"), "rev-9")
        self.assertIsNone(a2a_probe.revision_of(case, "GetTask"))

    def test_the_error_of_a_scenario_is_redacted_before_it_is_cut(self) -> None:
        # desk sends the error whole; gate's URL starts 20 characters before the cut of the probe.
        limit = a2a_probe.SCENARIO_ERROR_LIMIT
        head = "AgentCardResolutionError: "
        error = head + "e" * (limit - len(head) - 20) + f"{GATE_URL}/.well-known/agent-card.json"
        body = {"scenario": "round-trip", "passed": False, "error": error, "states": []}
        ctx = probe_context(lambda request: httpx.Response(200, json=body))
        self.addCleanup(ctx.http.close)
        case = a2a_probe.scenario(ctx, "round-trip")
        self.assertLessEqual(len(case["error"]), limit)
        self.assertTrue(case["error"].startswith("AgentCardResolutionError: eee"))
        for literal in (GATE_URL, GATE_URL[8:]):
            self.assertNotIn(literal, case["error"])
            self.assertFalse(left_in_part(case["error"], literal), case["error"][-24:])
        self.assertEqual(case["states"], [])


def probe_context(handler: Callable[[httpx.Request], httpx.Response]) -> ProbeContext:
    """A probe context whose calls go to an in-process transport; the token is a placeholder."""
    return ProbeContext(
        project=PROJECT,
        runner=FakeRunner(),
        http=httpx.Client(transport=httpx.MockTransport(handler)),
        token="unused",
        urls={names.DESK: DESK_URL, names.GATE: GATE_URL},
        project_number=PROJECT_NUMBER,
    )


def text_answer(status: int, text: str) -> Callable[[httpx.Request], httpx.Response]:
    """A transport handler that answers every call with the given text, which is not JSON."""
    return lambda request: httpx.Response(status, text=text)


class ProbeContextTests(unittest.TestCase):
    def test_the_redactor_covers_project_number_urls_and_hosts(self) -> None:
        with httpx.Client() as http:  # sends nothing in this test
            ctx = ProbeContext(
                project=PROJECT,
                runner=FakeRunner(),
                http=http,
                token="unused",
                urls={names.DESK: DESK_URL, names.GATE: GATE_URL},
                project_number=PROJECT_NUMBER,
            )
        text = ctx.redactor().text(f"{DESK_URL}/healthz {GATE_URL[8:]} {PROJECT} {PROJECT_NUMBER}")
        self.assertEqual(text, "<desk-url>/healthz <gate-host> <project> <project-number>")
        self.assertNotIn("unused", repr(ctx))

    def test_answer_holds_status_and_serving_headers(self) -> None:
        answer = Answer(200, {"ok": True}, 12.5, "desk", "rev-1")
        self.assertEqual((answer.served_by, answer.revision), ("desk", "rev-1"))

    def test_an_answer_that_is_not_json_is_redacted_before_it_is_cut(self) -> None:
        for literal, before in ((PROJECT_NUMBER, 6), (PROJECT, 10), (DESK_URL, 20)):
            page = "<html>" + "e" * (BODY_TEXT_LIMIT - 6 - before) + literal + " was refused</html>"
            ctx = probe_context(text_answer(403, page))
            self.addCleanup(ctx.http.close)
            with self.subTest(literal=literal):
                text = ctx.call(names.DESK, "GET", "/healthz").body["text"]
                self.assertLessEqual(len(text), BODY_TEXT_LIMIT)
                self.assertTrue(text.startswith("<html>eee"))
                self.assertNotIn(literal, text)
                self.assertFalse(left_in_part(text, literal), text[-24:])

    def test_the_record_envelope_names_the_two_services(self) -> None:
        record = new_record("A-8", ("T-GATE-31",))
        self.assertEqual(record["services"], [names.DESK, names.GATE])
        self.assertEqual(record["schema"], "a4-spike-result/1")


class EntryPointTests(unittest.TestCase):
    def run_main(self, main: Any, argv: list[str]) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = main(argv)
        return status, out.getvalue()

    def test_probe_dry_runs_print_a_plan_and_write_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "result.json"
            for spike in ("a4", "a1", "a8"):
                status, printed = self.run_main(probe.main, [spike, "--project", PROJECT, "--out", str(target)])
                self.assertEqual(status, 0)
                self.assertIn("nothing below is run", printed)
                self.assertIn(f"--project={PROJECT}", printed)
            self.assertFalse(target.exists())

    def test_probe_refuses_an_existing_result_file_and_a_bad_project(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            existing = Path(temporary) / "result.json"
            existing.write_text("{}", encoding="ascii")
            for argv in (
                ["a4", "--project", PROJECT, "--out", str(existing)],
                ["a4", "--project", "Bad_Project", "--out", str(Path(temporary) / "new.json")],
            ):
                with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    probe.main(argv)

    def test_deploy_and_teardown_dry_runs(self) -> None:
        status, printed = self.run_main(deploy.main, ["--project", PROJECT])
        self.assertEqual(status, 0)
        self.assertIn("{image} stands for the digest reference", printed)
        self.assertIn("gcloud beta sql instances create csci599-a4-spike-sql", printed)
        self.assertIn("projectNumber", printed)  # read first in a live run, for the redaction
        status, printed = self.run_main(teardown.main, ["--project", PROJECT])
        self.assertEqual(status, 0)
        self.assertIn("gcloud sql instances delete csci599-a4-spike-sql", printed)
        self.assertIn(f"gcloud storage buckets list --project={PROJECT} --format=json --raw", printed)
        self.assertNotIn("{image}", printed)

    def test_the_a8_probe_refuses_fewer_than_ten_calls(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            target = str(Path(temporary) / "a8.json")
            with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                probe.main(["a8", "--project", PROJECT, "--out", target, "--calls", "3"])
            status, printed = self.run_main(probe.main, ["a8", "--project", PROJECT, "--out", target])
        self.assertIn("at least 10", err.getvalue())
        self.assertEqual(status, 0)
        self.assertIn("10 calls to desk", printed)


class InterruptingRunner(FakeRunner):
    """A runner double that raises KeyboardInterrupt on the identity token read, as Ctrl-C would."""

    def run(self, argv: Sequence[str], *, stdin: str | None = None) -> Outcome:
        if argv == commands.identity_token():
            raise KeyboardInterrupt
        return super().run(argv, stdin=stdin)


def no_network() -> httpx.Client:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise AssertionError("the probe must not call a service in this test")

    return httpx.Client(transport=httpx.MockTransport(refuse))


class ProbeRecordTests(unittest.TestCase):
    """A live probe always writes its record, redacted, and marks it incomplete when it stopped early."""

    def live(self, runner: FakeRunner, out: Path) -> int:
        argv = ["a4", "--project", PROJECT, "--out", str(out), "--live"]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return probe.main(argv, runner=runner, http_factory=no_network)

    def test_a_probe_that_cannot_open_its_context_still_writes_its_record(self) -> None:
        stderr = f"ERROR: service lookup failed near {DESK_URL} in project {PROJECT_NUMBER}"
        runner = FakeRunner().when(exactly(commands.project_number(PROJECT)), ok(f"{PROJECT_NUMBER}\n"))
        runner.when(exactly(commands.service_url(PROJECT, names.DESK)), ok(f"{DESK_URL}\n"))
        runner.when(exactly(commands.service_url(PROJECT, names.GATE)), failed(stderr=stderr))
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "a4.json"
            self.assertEqual(self.live(runner, path), 1)
            text = path.read_text(encoding="ascii")
        record = json.loads(text)
        self.assertFalse(record["complete"])
        self.assertIn("ProbeError", record["error"])
        self.assertFalse(record["gate"]["passed"])
        for literal in (PROJECT, PROJECT_NUMBER, DESK_URL, DESK_URL[8:]):
            self.assertNotIn(literal, text)
        self.assertIn("<desk-url>", text)

    def test_the_error_of_a_stopped_probe_is_redacted_before_it_is_cut(self) -> None:
        # The identifier starts a few characters before the 500th character of the error message, or
        # of the whole error text: where a cut made before the redaction would leave its first characters.
        failed_read = commands.service_url(PROJECT, names.GATE)
        head = "ProbeError: "
        prefix = f"{shown(failed_read)} failed with exit status 1\n"
        for literal, before in ((PROJECT_NUMBER, 6), (PROJECT, 10)):
            for start in (probe.ERROR_TEXT_LIMIT - before, probe.ERROR_TEXT_LIMIT - before - len(head)):
                stderr = "e" * (start - len(prefix)) + literal + " in the answer"
                runner = FakeRunner().when(exactly(commands.project_number(PROJECT)), ok(f"{PROJECT_NUMBER}\n"))
                runner.when(exactly(commands.service_url(PROJECT, names.DESK)), ok(f"{DESK_URL}\n"))
                runner.when(exactly(failed_read), failed(stderr=stderr))
                with self.subTest(literal=literal, start=start), tempfile.TemporaryDirectory() as temporary:
                    path = Path(temporary) / "a4.json"
                    self.assertEqual(self.live(runner, path), 1)
                    text = path.read_text(encoding="ascii")
                    error = json.loads(text)["error"]
                    self.assertNotIn(literal, text)
                    self.assertFalse(left_in_part(error, literal), error[-24:])
                    self.assertTrue(error.startswith(f"{head}gcloud run services describe"))
                    self.assertLessEqual(len(error), probe.ERROR_TEXT_LIMIT)

    def test_an_interrupted_probe_writes_an_incomplete_record_and_stops(self) -> None:
        runner = InterruptingRunner().when(exactly(commands.project_number(PROJECT)), ok(f"{PROJECT_NUMBER}\n"))
        runner.when(exactly(commands.service_url(PROJECT, names.DESK)), ok(f"{DESK_URL}\n"))
        runner.when(exactly(commands.service_url(PROJECT, names.GATE)), ok(f"{GATE_URL}\n"))
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "a4.json"
            with self.assertRaises(KeyboardInterrupt):
                self.live(runner, path)
            record = json.loads(path.read_text(encoding="ascii"))
        self.assertFalse(record["complete"])
        self.assertEqual(record["error"], "the probe was interrupted before its end")


if __name__ == "__main__":
    unittest.main()
