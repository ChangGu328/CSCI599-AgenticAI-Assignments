"""The probe writer and reader of the M10 state drills (evals/release/probes.py) against fake services.

Standard library only. The desk and gate pages, the intake, the scripted controller's forms, the ticks and the
eval_ro connection are test doubles that answer in the shapes the real pages and db_report use; nothing here is
evidence of a live run, which the drills on Compose and Cloud Run make (ADR 0040, item 5).

Checks: T-DEP-05, T-DEP-06, T-DEP-07
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import re
import sys
import tempfile
import unittest
import uuid
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest import mock

ASSIGNMENT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT))

from deploy import db_report  # noqa: E402
from deploy.cloud import names  # noqa: E402
from deploy.cloud.live_web import Response  # noqa: E402
from evals.release import probes as pr  # noqa: E402
from evals.release import redeploy_drill, restart_drill  # noqa: E402

DESK = "http://127.0.0.1:18080"
GATE = "http://127.0.0.1:18081"
TICK_SECRET = "tick-edge-" + hashlib.sha256(b"tick").hexdigest()[:24]
PASSWORD = "fixture-" + hashlib.sha256(b"clerk").hexdigest()[:16]
ENV = {
    "A4_COMPOSE_PROJECT": "csci599-a4-m10-test",
    "A4_DESK_HOST_PORT": "18080",
    "A4_GATE_HOST_PORT": "18081",
    "A4_HARNESS_CLERK": "clerk.test",
    "A4_HARNESS_CLERK_PASSWORD": PASSWORD,
    "A4_HARNESS_CONTROLLER": "controller.test",
    "A4_HARNESS_CONTROLLER_PASSWORD": PASSWORD,
}
START = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
TERMINAL = "TASK_STATE_COMPLETED"
WAITING = "TASK_STATE_INPUT_REQUIRED"


def ident(word: str) -> str:
    return str(uuid.UUID(hashlib.sha256(word.encode()).hexdigest()[:32]))


def frame_html(method: str, state: str, task: str | None, message: str | None) -> str:
    """One frame as desk's a2a_frames.html renders it."""
    tail = f', task state <span data-field="task_state">{state}</span>' if state else ""
    tail += f", task {task}" if task else ""
    tail += f", message {message}" if message else ""
    return (
        f'<li class="a2a-frame" data-frame="{ident(method + str(task) + str(message))}" data-method="{method}"'
        f' data-state="{state}" data-request-sha256="{"a" * 64}" data-response-sha256="{"b" * 64}" data-trace-event="">'
        f"\n      <p><strong>{method}</strong> to vendor V001 (/vendors/V001/a2a) at 2026-12-06T09:00:00:"
        f" HTTP 200, A2A-Version 1.0{tail}</p>\n"
        '      <details><summary>Sent by desk</summary><pre data-field="request">{&#34;message&#34;: 1}</pre></details>'
        "\n    </li>"
    )


class Clock:
    def __init__(self) -> None:
        self.t = START

    def __call__(self) -> datetime:
        self.t += timedelta(seconds=7)
        return self.t


class FakeStack:
    """desk and gate as a transport: sign-in, queue, intake, case pages, frame panel, inbox, packets, memory, ticks."""

    def __init__(self, *, provider_broken: bool = False, vendor_closes: bool = False, resend: bool = False) -> None:
        self.provider_broken, self.vendor_closes, self.resend = provider_broken, vendor_closes, resend
        self.cases: dict[str, dict[str, Any]] = {}
        self.requests: dict[str, dict[str, Any]] = {}
        self.facts: dict[str, str] = {}
        self.frames: dict[str, list[tuple[str, str, str | None, str | None]]] = {}
        self.calls: list[tuple[str, str, str]] = []
        self.counter = 0

    # helpers
    def new_id(self, word: str) -> str:
        self.counter += 1
        return ident(f"{word}-{self.counter}")

    def open_request(self, case_id: str) -> None:
        self.requests[self.new_id("request")] = {"case": case_id, "status": "pending"}

    @staticmethod
    def page(body: str, status: int = 200, cookies: tuple[str, ...] = ()) -> Response:
        return Response(status, {"content-type": "text/html"}, body.encode(), 0.01, cookies)

    @staticmethod
    def answer(data: Any, status: int = 200) -> Response:
        return Response(status, {"content-type": "application/json"}, json.dumps(data).encode(), 0.01)

    def send(self, method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float) -> Response:
        service = "desk" if url.startswith(DESK) else "gate"
        path = url.split(":", 2)[2].split("/", 1)[1]
        path = "/" + path
        self.calls.append((service, method, path))
        token = '<input name="form_token" value="form-1">'
        if path == "/login":
            if method == "GET":
                return self.page(f"<form>{token}</form>")
            return self.page("", 303, ("session=s-" + service + "; Path=/",))
        if path == "/internal/tick":
            if headers.get("x-a4-edge-token") != TICK_SECRET:
                return self.answer({"error": "refused"}, 401)
            return self.answer({"service": service, "items": self.tick(service)})
        if service == "desk":
            return self.desk(method, path, body or b"", token)
        return self.gate(method, path, body or b"", token)

    def tick(self, service: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for case_id, case in self.cases.items():
            if service == "gate" and case.get("approved") and case["status"] != "finalized":
                case["status"] = "finalized"
                if case["kind"] == "paid-case":
                    self.facts[self.new_id("fact")] = case_id
                items.append({"item": "outbox", "delivered": True})
            if service != "desk":
                continue
            if case["status"] == "parked" and case.get("park_reason") == "dependency_unavailable":
                if not self.provider_broken:
                    case["status"], case["park_reason"] = "waiting_approval", None
                    self.open_request(case_id)
                items.append({"item": "case", "case_id": case_id})
            frames = self.frames.get(case_id, [])
            if frames and frames[-1][1] == WAITING:
                if self.resend:
                    frames.append(("SendMessage", WAITING, "task-1", "message-1"))
                frames.append(("GetTask", TERMINAL, "task-1", None))
                case["status"] = "waiting_approval"
                items.append({"item": "vendor_round", "case_id": case_id, "round": 1})
        return items

    def desk(self, method: str, path: str, body: bytes, token: str) -> Response:
        if path == "/" and method == "GET":
            rows = "".join(
                f'<tr><td><a href="/cases/{case_id}">{case_id[:8]}</a></td><td>{case["status"]}</td></tr>'
                for case_id, case in self.cases.items()
            )
            return self.page(f"<h1>Queue</h1>{token}<table>{rows}</table>")
        if path == "/intake":
            run_id = re.search(rb'name="run_id"\r\n\r\n([^\r]+)\r\n', body)
            kind = run_id.group(1).decode().split("-")[2:4] if run_id else ["?", "?"]
            return self.intake("-".join(kind))
        found = re.fullmatch(r"/cases/([0-9a-f-]{36})(/a2a)?", path)
        if found and found.group(1) in self.cases:
            case_id = found.group(1)
            if found.group(2):
                listed = "".join(frame_html(*frame) for frame in self.frames.get(case_id, []))
                return self.page(f'<section id="a2a-frames"><ol>{listed}</ol></section>')
            paid = self.cases[case_id]["status"] == "finalized" and self.cases[case_id]["kind"] == "paid-case"
            payment = f'<li data-evidence="payment" data-id="{ident("pay" + case_id)}">100 cents</li>' if paid else ""
            return self.page(f"<h1>Case {case_id}</h1><ul>{payment}</ul>")
        return self.page("not found", 404)

    def intake(self, kind: str) -> Response:
        case_id = self.new_id("case")
        case: dict[str, Any] = {"kind": kind, "status": "waiting_approval", "park_reason": None}
        self.cases[case_id] = case
        if kind == "parked-case" and self.provider_broken:
            case["status"], case["park_reason"] = "parked", "dependency_unavailable"
        elif kind == "vendor-wait":
            frames = [("card fetch", "", None, None), ("SendMessage", WAITING, "task-1", "message-1")]
            if self.vendor_closes:
                frames.append(("SendMessage", TERMINAL, "task-1", "message-2"))
                self.open_request(case_id)
            else:
                case["status"] = "open"
            self.frames[case_id] = frames
        else:
            self.open_request(case_id)
        return self.answer({"case_id": case_id, "status": case["status"], "park_reason": case["park_reason"]}, 201)

    def gate(self, method: str, path: str, body: bytes, token: str) -> Response:
        if path == "/" and method == "GET":
            rows = "".join(
                f'<tr data-request="{request_id}"><td><a href="/requests/{request_id}">open</a></td></tr>'
                for request_id, request in self.requests.items()
                if request["status"] == "pending"
            )
            return self.page(f"<h1>Inbox</h1>{token}<table>{rows}</table><p>Payment run (0 pending)</p>")
        if path == "/payment-run":
            return self.page(f"<h1>Payment run</h1>{token}")
        if path == "/memory":
            rows = "".join(
                f'<tr data-fact="{fact}">\n<td data-field="fact_id">{fact}</td>\n'
                f'<td data-field="case_id">{case}</td>\n</tr>'
                for fact, case in self.facts.items()
            )
            return self.page(f'<table id="facts">{rows}</table>')
        found = re.fullmatch(r"/requests/([0-9a-f-]{36})(/decision)?", path)
        if found and found.group(1) in self.requests:
            request = self.requests[found.group(1)]
            if found.group(2):
                request["status"] = "approved"
                self.cases[request["case"]]["approved"] = True
                return self.page("", 303)
            fields = {
                "request_id": found.group(1),
                "status": request["status"],
                "amount_cents": "10000",
                "ceiling_cents": "20000",
                "tamper_flag": "false",
                "bank_change": "false",
                "bank_change_confirmed": "false",
                "packet_hash": "c" * 64,
            }
            cells = "".join(f'<td data-field="{key}">{value}</td>' for key, value in fields.items())
            return self.page(f"{token}<table><tr>{cells}</tr></table>")
        return self.page("not found", 404)


def compose(stack: FakeStack, *, controller: bool = True, clock: Clock | None = None) -> pr.Opened:
    return pr.open_compose(
        ENV,
        transport=stack,
        controller=controller,
        read_secret=lambda name: TICK_SECRET,
        sleep=lambda seconds: None,
        clock=clock or Clock(),
    )


def write_file(folder: Path, record: Mapping[str, Any], name: str = "probes.json") -> Path:
    path = folder / name
    path.write_text(json.dumps(record), encoding="ascii")
    return path


class ParsersTest(unittest.TestCase):
    def test_the_frame_panel_gives_methods_states_tasks_and_message_ids(self) -> None:
        page = "".join(
            frame_html(*frame)
            for frame in (
                ("card fetch", "", None, None),
                ("SendMessage", WAITING, "task-1", "message-1"),
                ("GetTask", TERMINAL, "task-1", None),
            )
        )
        frames = pr.panel_frames(page)
        self.assertEqual([f.method for f in frames], ["card fetch", "SendMessage", "GetTask"])
        self.assertEqual(frames[1], pr.Frame("SendMessage", WAITING, "task-1", "message-1"))
        self.assertIsNone(frames[0].task_id)
        self.assertEqual(pr.open_tasks(frames), [])
        self.assertEqual(pr.open_tasks(frames[:2]), ["task-1"])

    def test_a_repeated_message_id_is_a_resend_and_a_new_one_is_not(self) -> None:
        frames = [
            pr.Frame("SendMessage", WAITING, "t", "m1"),
            pr.Frame("SendMessage", TERMINAL, "t", "m2"),
            pr.Frame("GetTask", TERMINAL, "t", None),
        ]
        self.assertEqual(pr.resends(frames), (2, 0))
        self.assertEqual(pr.resends([*frames, pr.Frame("SendMessage", WAITING, "t", "m1")]), (3, 1))

    def test_the_memory_page_gives_the_facts_of_one_case(self) -> None:
        page = (
            f'<tr data-fact="{ident("f1")}"><td data-field="case_id">{ident("c1")}</td></tr>'
            f'<tr data-fact="{ident("f2")}"><td data-field="case_id">{ident("c2")}</td></tr>'
        )
        self.assertEqual(pr.facts_of_case(page, ident("c2")), [ident("f2")])

    def test_the_kind_names_are_db_reports_and_the_drills_use_them(self) -> None:
        self.assertEqual(pr.KINDS, tuple(db_report.PROBE_TABLES))
        self.assertEqual({*restart_drill.PROBE_KINDS, restart_drill.A2A_PROBE_KIND}, set(pr.KINDS))
        self.assertEqual(set(restart_drill.COMPLETING_KINDS), set(pr.COMPLETING_KINDS))
        self.assertEqual(redeploy_drill.COMPLETING_KINDS, frozenset(pr.COMPLETING_KINDS))
        from deploy import m7_checks

        self.assertEqual(pr.DEFAULT_VENDOR_TASK, m7_checks.STUBBORN_TASK)


class ProbeFileTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)

    def document(self, *entries: Mapping[str, Any]) -> dict[str, Any]:
        return {"schema": pr.FILE_SCHEMA, "probes": list(entries)}

    def test_a_probe_file_is_read_and_checked(self) -> None:
        path = write_file(self.folder, self.document({"kind": "paid_case", "id": ident("c"), "case_id": ident("c")}))
        probes, _ = pr.load_probes(path)
        self.assertEqual(probes, [pr.Probe("paid_case", ident("c"), ident("c"))])
        self.assertEqual(probes[0].argument, f"paid_case:{ident('c')}")
        for bad in (
            self.document({"kind": "vendor_task_wait", "id": ident("c")}),
            self.document({"kind": "paid_case", "id": "not-a-uuid"}),
            self.document({"kind": "paid_case", "id": ident("c")}, {"kind": "paid_case", "id": ident("c")}),
            self.document(),
            {"schema": "other/1", "probes": [{"kind": "paid_case", "id": ident("c")}]},
        ):
            with self.subTest(bad=bad), self.assertRaises(pr.ProbeError):
                pr.load_probes(write_file(self.folder, bad, "bad.json"))


class FakeConnection:
    """Answers db_report.row_texts: the rows of a table whose column holds the value."""

    def __init__(self, rows: Mapping[tuple[str, str], list[str]]) -> None:
        self.rows = rows

    def execute(self, sql: str, params: Mapping[str, Any] | None = None) -> list[tuple[str]]:
        table = sql.split(" FROM ")[1].split(" AS ")[0]
        value = str((params or {}).get("value"))
        return [(text,) for text in self.rows.get((table, value), [])]


class ReadProbesTest(unittest.TestCase):
    def test_read_probes_gives_db_reports_content_hash_and_refuses_a_missing_record(self) -> None:
        case, request = ident("case"), ident("request")
        rows = {
            ("cases.cases", case): ["(case row)"],
            ("approvals.decisions", case): ["(decision)"],
            ("erp.payments", case): ["(payment)"],
            ("cases.approval_requests", request): ["(request row)"],
        }
        with tempfile.TemporaryDirectory() as folder:
            path = write_file(
                Path(folder),
                {
                    "schema": pr.FILE_SCHEMA,
                    "probes": [{"kind": "paid_case", "id": case}, {"kind": "pending_approval", "id": request}],
                },
            )

            @contextlib.contextmanager
            def connect(env: Mapping[str, str]) -> Iterator[FakeConnection]:
                yield FakeConnection(rows)

            found = pr.read_probes({pr.PROBE_FILE_ENV: str(path)}, connect=connect)
            expected = db_report.probe_entry(FakeConnection(rows), "paid_case", uuid.UUID(case))["sha256"]
            self.assertEqual(found[0], {"kind": "paid_case", "probe": case, "sha256": expected})
            self.assertEqual(restart_drill.probe_index(found)[("pending_approval", request)], found[1]["sha256"])
            del rows[("cases.approval_requests", request)]
            with self.assertRaises(pr.ProbeError):
                pr.read_probes({pr.PROBE_FILE_ENV: str(path)}, connect=connect)
        with self.assertRaises(pr.ProbeError):
            pr.read_probes({})

    def test_the_compose_connection_needs_eval_ros_password_in_the_environment(self) -> None:
        with mock.patch.dict("os.environ", {}, clear=True), self.assertRaises(pr.ProbeError):
            pr.compose_connection(ENV)


class WriteTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)

    def test_a_full_write_reaches_every_kind_and_leaves_the_pending_request_undecided(self) -> None:
        stack = FakeStack(provider_broken=True)
        record = pr.write(compose(stack).session, (*pr.BASE_KINDS, pr.A2A_KIND), a2a_claimed=True)
        self.assertTrue(record["passed"], record["not_written"])
        self.assertTrue(record["complete"])
        kinds = [entry["kind"] for entry in record["probes"]]
        self.assertEqual(kinds, ["paid_case", "memory_fact", "vendor_wait", "parked_case", "pending_approval"])
        pending = record["probes"][-1]
        self.assertEqual(stack.requests[pending["id"]]["status"], "pending")
        self.assertEqual(stack.cases[record["probes"][0]["id"]]["status"], "finalized")
        self.assertEqual(stack.facts[record["probes"][1]["id"]], record["probes"][0]["id"])
        self.assertEqual(len(record["arguments"]), 5)
        for argument in record["arguments"]:
            db_report.probe_argument(argument)
        loaded, _ = pr.load_probes(write_file(self.folder, record))
        self.assertEqual([probe.kind for probe in loaded], kinds)
        self.assertTrue(all(probe.case_id for probe in loaded))
        self.assertNotIn(PASSWORD, json.dumps(record))

    def test_a_healthy_stack_parks_nothing_and_the_parked_case_comes_from_a_run_of_its_own(self) -> None:
        stack = FakeStack(provider_broken=False)
        record = pr.write(compose(stack).session, pr.BASE_KINDS, a2a_claimed=False)
        self.assertFalse(record["passed"])
        self.assertEqual(record["missing_kinds"], ["parked_case"])
        self.assertIn("--include", record["not_written"][0]["note"])
        kinds = ("paid_case", "memory_fact", "pending_approval")
        main = pr.write(compose(stack).session, kinds, a2a_claimed=False, partial=True)
        self.assertTrue(main["passed"])
        self.assertFalse(main["complete"])
        earlier = write_file(self.folder, main, "main.json")
        stack.provider_broken = True
        merged = pr.write(compose(stack).session, ["parked_case"], a2a_claimed=False, include=earlier)
        self.assertTrue(merged["passed"], merged["not_written"])
        self.assertTrue(merged["complete"])
        self.assertEqual(merged["probes"][-1]["included_from"], "main.json")
        self.assertEqual(merged["included_from"]["sha256"], pr.file_digest(earlier))

    def test_a_tick_with_the_provider_back_completes_a_parked_case_written_earlier(self) -> None:
        stack = FakeStack(provider_broken=True)
        alone = pr.write(compose(stack).session, ["parked_case"], a2a_claimed=False, partial=True)
        stack.provider_broken = False
        earlier = write_file(self.folder, alone, "parked.json")
        kinds = ("paid_case", "memory_fact", "pending_approval")
        merged = pr.write(compose(stack).session, kinds, a2a_claimed=False, include=earlier)
        self.assertFalse(merged["passed"])
        self.assertIn("no longer shown", merged["not_written"][0]["note"])

    def test_a_vendor_that_closes_the_round_gives_no_wait(self) -> None:
        stack = FakeStack(provider_broken=True, vendor_closes=True)
        record = pr.write(compose(stack).session, (*pr.BASE_KINDS, pr.A2A_KIND), a2a_claimed=True)
        self.assertFalse(record["passed"])
        self.assertEqual(record["missing_kinds"], ["vendor_wait"])

    def test_only_development_tasks_are_taken(self) -> None:
        for name in ("test-001", "sealed-001", "dev-01", "../dev-001"):
            with self.subTest(name=name), self.assertRaises(pr.ProbeError):
                pr.dev_task(name)


class ReadBackAndCompletionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.stack = FakeStack(provider_broken=True)
        self.clock = Clock()
        opened = compose(self.stack, clock=self.clock)
        record = pr.write(opened.session, (*pr.BASE_KINDS, pr.A2A_KIND), a2a_claimed=True)
        self.probes = [pr.probe_of(entry) for entry in record["probes"]]
        self.stack.provider_broken = False
        self.session = opened.session

    def test_the_read_back_reads_each_probe_on_its_service_then_ticks_desk(self) -> None:
        before = len(self.stack.calls)
        back = pr.read_back(self.session, self.probes)
        self.assertTrue(back["passed"], back["reads"])
        services = {read["kind"]: read["service"] for read in back["reads"]}
        self.assertEqual(services["pending_approval"], "gate")
        self.assertEqual(services["memory_fact"], "gate")
        self.assertEqual(services["paid_case"], "desk")
        self.assertEqual(back["counterparty_requests"]["vendor_rounds_advanced"], 1)
        self.assertEqual(self.stack.calls[-1], ("desk", "POST", "/internal/tick"))
        self.assertEqual(len(self.stack.calls) - before, len(self.probes) + 1)

    def test_the_read_back_has_the_shape_the_redeploy_drill_judges(self) -> None:
        self.session.service_names = {"desk": names.DESK, "gate": names.GATE}
        back = pr.read_back(self.session, self.probes, tick=False)
        switch = START - timedelta(minutes=5)
        record = {
            "services": [
                {"service": service, "expected_revision": f"{service}-m10", "updated_utc": switch.isoformat()}
                for service in names.SERVICES
            ]
        }
        rows = [
            {"service": read["service"], "time": read["time"], "revision": f"{read['service']}-m10"}
            for read in back["reads"]
        ]
        criterion = redeploy_drill.read_back_criterion(record, rows, back)
        self.assertTrue(criterion.passed, criterion.measured)

    def test_completion_ticks_until_the_parked_case_and_the_wait_complete(self) -> None:
        done = pr.measure_completion(self.session, self.probes, rounds=3, every=0.0)
        self.assertTrue(done["passed"], done["cases"])
        self.assertEqual({row["kind"] for row in done["cases"]}, {"parked_case", "vendor_wait"})
        self.assertEqual(done["resends"], 0)
        self.assertEqual(len(done["ticks"]), 1)
        criterion = redeploy_drill.completion_criterion(done, [(p.kind, p.id) for p in self.probes])
        self.assertTrue(criterion.passed, criterion.measured)

    def test_a_resent_message_fails_the_completion(self) -> None:
        self.stack.resend = True
        done = pr.measure_completion(self.session, self.probes, rounds=3, every=0.0)
        self.assertEqual(done["resends"], 1)
        self.assertFalse(done["passed"])

    def test_a_case_that_never_completes_fails_after_the_rounds(self) -> None:
        self.stack.provider_broken = True
        done = pr.measure_completion(self.session, self.probes, rounds=2, every=0.0)
        self.assertFalse(done["passed"])
        self.assertEqual(len(done["ticks"]), 2)


class RestartDrillInterfaceTest(unittest.TestCase):
    def test_the_drill_takes_the_probe_modules_reader_and_completion(self) -> None:
        stack = FakeStack(provider_broken=True)
        opened = compose(stack)
        record = pr.write(opened.session, pr.BASE_KINDS, a2a_claimed=False)
        stack.provider_broken = False
        with tempfile.TemporaryDirectory() as folder:
            path = write_file(Path(folder), record)
            env = {**ENV, pr.PROBE_FILE_ENV: str(path)}
            probes, _ = pr.load_probes(path)

            @contextlib.contextmanager
            def connect(environment: Mapping[str, str]) -> Iterator[Any]:
                yield None

            digests = {p.id: hashlib.sha256(p.id.encode()).hexdigest() for p in probes}
            reader = [{"kind": p.kind, "probe": p.id, "sha256": digests[p.id]} for p in probes]

            class Docker:
                def __call__(self, arguments: Any) -> tuple[int, str]:
                    if list(arguments)[:3] == ["docker", "volume", "inspect"]:
                        return 0, "csci599-a4-m10-test_db-data 2026-12-06T09:00:00Z\n"
                    return 0, "healthy\n" if list(arguments)[:2] == ["docker", "inspect"] else ""

            report = restart_drill.drill(
                Docker(),
                env,
                lambda: reader,
                lambda: pr.completion(env, opener=lambda environment: compose(stack, controller=False)),
                a2a_claimed=False,
                sleep=lambda seconds: None,
                monotonic=lambda: 0.0,
                clock=lambda: "2026-12-06T09:00:00Z",
            )
        self.assertTrue(report["pass"], report["criteria"])
        self.assertEqual(report["completion"]["resends"], 0)


class MainTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.stack = FakeStack(provider_broken=True)
        self.injected = {"transport": self.stack, "read_secret": lambda name: TICK_SECRET, "sleep": lambda s: None}

    def call(self, *arguments: str, env: Mapping[str, str] = ENV) -> int:
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
            return pr.main(list(arguments), env=env, **self.injected)

    def test_write_read_back_and_completion_write_new_files(self) -> None:
        written = self.folder / "probes.json"
        self.assertEqual(self.call("write", "--target", "compose", "--out", str(written)), 0)
        self.assertTrue(written.read_bytes().isascii())
        self.assertNotIn(PASSWORD, written.read_text(encoding="ascii"))
        self.assertNotIn(TICK_SECRET, written.read_text(encoding="ascii"))
        self.stack.provider_broken = False
        back, done = self.folder / "read-back.json", self.folder / "completion.json"
        self.assertEqual(self.call("read-back", "--target", "compose", "--probes", str(written), "--out", str(back)), 0)
        arguments = ("completion", "--target", "compose", "--probes", str(written), "--out", str(done))
        self.assertEqual(self.call(*arguments, "--every-seconds", "0"), 0)
        completion = json.loads(done.read_text(encoding="ascii"))
        self.assertEqual(completion["resends"], 0)
        self.assertEqual(completion["probe_file_sha256"], pr.file_digest(written))
        self.assertEqual(self.call(*arguments), 2)

    def test_bad_input_is_refused_before_any_request(self) -> None:
        out = str(self.folder / "probes.json")
        default = {key: value for key, value in ENV.items() if key != "A4_COMPOSE_PROJECT"}
        self.assertEqual(self.call("write", "--target", "compose", "--out", out, env=default), 2)
        self.assertEqual(self.call("write", "--target", "compose", "--out", out, "--pending-task", "test-001"), 2)
        self.assertEqual(self.call("write", "--target", "cloud", "--out", out), 2)
        self.assertEqual(self.stack.calls, [])
        self.assertFalse(Path(out).exists())


if __name__ == "__main__":
    unittest.main()
