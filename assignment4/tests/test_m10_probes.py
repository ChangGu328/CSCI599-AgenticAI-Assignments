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

from deploy import compose_up, db_report  # noqa: E402
from deploy.cloud import names  # noqa: E402
from deploy.cloud.live_record import Live  # noqa: E402
from deploy.cloud.live_web import Response  # noqa: E402
from deploy.cloud.runner import Outcome  # noqa: E402
from evals.release import demo_reset, redeploy_drill, restart_drill  # noqa: E402
from evals.release import probes as pr  # noqa: E402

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
        self.counterparty_down = False
        self.open_rounds: dict[str, int] = {}  # what an eval_ro read of cases.remote_tasks would count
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
                blocked = self.provider_broken or (case["kind"] == "vendor-wait" and self.counterparty_down)
                if not blocked:
                    case["status"], case["park_reason"] = "waiting_approval", None
                    self.open_request(case_id)
                    if case["kind"] == "vendor-wait":  # the committed opening message, sent once on the pickup
                        self.frames[case_id] = [("SendMessage", TERMINAL, "task-2", "message-2")]
                        self.open_rounds[case_id] = 0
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
        if path == "/health":
            plan = {"model_provider": "http_5xx"} if self.provider_broken else None
            return self.answer({"service": "desk", "status": "ok", "fault_injection": plan})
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
        elif kind == "vendor-wait" and self.counterparty_down:
            # desk opened the round and committed its opening message; the card fetch was refused, so no frame
            case["status"], case["park_reason"] = "parked", "dependency_unavailable"
            self.open_rounds[case_id] = 1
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
        self.assertEqual(self.call("write", "--target", "compose", "--out", str(written), "--manual"), 0)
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


PROJECT = ENV["A4_COMPOSE_PROJECT"]
COMPOSE = ("docker", "compose", "-p", PROJECT, "-f", "deploy/compose/compose.yaml", "-f")
PRODUCTION = (*COMPOSE, "deploy/compose/compose.db-port.yaml")


class FakeCompose:
    """A test double for deploy's compose_up.Runner on the fake stack: the image reads of compose_up, desk recreated
    with or without A4_FAULTS_DESK (the fake provider fails while it is set), counterparty stopped and started, the
    tick service stopped and started, and the container reads."""

    def __init__(self, stack: FakeStack, *, fail: str = "") -> None:
        self.stack = stack
        self.fail = fail  # a word of a command that exits 1
        self.calls: list[tuple[str, ...]] = []
        self.envs: list[dict[str, str]] = []
        self.tick = "running"

    @staticmethod
    def image_id(name: str) -> str:
        return "sha256:" + hashlib.sha256(name.encode()).hexdigest()

    def __call__(self, arguments: Any, env: Mapping[str, str]) -> tuple[int, str]:
        a = tuple(arguments)
        self.calls.append(a)
        self.envs.append(dict(env))
        if self.fail and self.fail in a:
            return 1, ""
        if a[:3] == ("docker", "image", "inspect"):
            if "{{.Id}}" in a:
                return 0, self.image_id(a[-1]) + "\n"
            return 0, json.dumps(["PATH=/usr/bin", "A4_BUILD_ID=build-m10"])
        if a[:2] == ("docker", "inspect"):
            if "{{.Image}}" in a:
                return 0, self.image_id(a[-1].rsplit("-", 1)[0]) + "\n"
            return 0, "healthy\n"
        if "--force-recreate" in a and a[-1] == "desk":
            self.stack.provider_broken = env.get(pr.COMPOSE_FAULT_VARIABLE) == pr.PARKED_FAULT
        elif a[-2:] == ("stop", "counterparty"):
            self.stack.counterparty_down = True
        elif a[-2:] == ("start", "counterparty"):
            self.stack.counterparty_down = False
        elif a[-2:] == ("stop", "tick"):
            self.tick = "exited"
        elif a[-1] == "tick" and "up" in a:
            self.tick = "running"
        return 0, ""


def compose_phase(stack: FakeStack, runner: FakeCompose, clock: Clock | None = None) -> tuple[pr.Opened, Any, Any]:
    """A session with the eval_ro count of the fake stack, and the write phase's switches and ticks on it."""
    opened = pr.open_compose(
        ENV,
        transport=stack,
        read_secret=lambda name: TICK_SECRET,
        remote_open=stack.open_rounds.get,
        sleep=lambda seconds: None,
        clock=clock or Clock(),
    )
    control = pr.ComposeControl(runner, ENV, commit=lambda: "", sleep=lambda s: None, monotonic=lambda: 0.0)
    ticks = pr.compose_ticks(control.status, control.project, control.files)
    return opened, pr.compose_switches(control, opened.session), ticks


class WritePhaseTest(unittest.TestCase):
    """The parked case and the vendor wait written on the production images: each failure set around its own upload
    and taken away after it, the ticks paused first and left paused for the drill.

    Checks: T-DEP-05, T-DEP-06, T-DEP-07"""

    def setUp(self) -> None:
        patcher = mock.patch.object(compose_up, "PROJECT", PROJECT)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.stack = FakeStack()
        self.runner = FakeCompose(self.stack)

    def test_one_run_writes_every_kind_with_each_failure_around_its_own_upload(self) -> None:
        opened, switches, ticks = compose_phase(self.stack, self.runner)
        printed = io.StringIO()
        with contextlib.redirect_stderr(printed):
            record = pr.write(
                opened.session, (*pr.BASE_KINDS, pr.A2A_KIND), a2a_claimed=True, switches=switches, ticks=ticks
            )
        self.assertTrue(record["passed"], record["not_written"])
        self.assertTrue(record["complete"])
        self.assertTrue(record["faults_removed"])
        by_kind = {entry["kind"]: entry for entry in record["probes"]}
        self.assertEqual(self.stack.cases[by_kind["parked_case"]["id"]]["status"], "parked")
        wait = self.stack.cases[by_kind["vendor_wait"]["id"]]
        self.assertEqual((wait["status"], wait["park_reason"]), ("parked", "dependency_unavailable"))
        self.assertEqual(by_kind["vendor_wait"]["state"]["open_rounds_read_as_eval_ro"], 1)
        self.assertFalse(self.stack.provider_broken)
        self.assertFalse(self.stack.counterparty_down)
        self.assertEqual(self.runner.tick, "exited")
        self.assertTrue(record["ticks"]["left_paused"])
        self.assertIn("resume them by hand", printed.getvalue())
        self.assertEqual([journal["kind"] for journal in record["faults"]], ["vendor_wait", "parked_case"])
        model = record["faults"][1]
        self.assertEqual(model["applied"]["fault_injection"], {"model_provider": "http_5xx"})
        self.assertIsNone(model["removed"]["fault_injection"])
        self.assertTrue(model["applied"]["passed"] and model["removed"]["passed"])
        recreate = [index for index, call in enumerate(self.runner.calls) if "--force-recreate" in call]
        self.assertEqual(
            self.runner.calls[recreate[0]],
            (*PRODUCTION, "up", "-d", "--no-deps", "--no-build", "--force-recreate", "desk"),
        )
        self.assertEqual(self.runner.envs[recreate[0]][pr.COMPOSE_FAULT_VARIABLE], pr.PARKED_FAULT)
        self.assertNotIn(pr.COMPOSE_FAULT_VARIABLE, self.runner.envs[recreate[1]])
        self.assertTrue(self.runner.envs[recreate[1]]["A4_IMAGE_DIGEST_DESK"].startswith("sha256:"))
        stop = self.runner.calls.index((*PRODUCTION, "stop", "tick"))
        self.assertEqual(stop, 0)
        self.assertNotIn(PASSWORD, json.dumps(record))

    def test_the_drill_then_sees_both_states_and_the_resumed_tick_completes_them_once(self) -> None:
        opened, switches, ticks = compose_phase(self.stack, self.runner)
        with contextlib.redirect_stderr(io.StringIO()):
            record = pr.write(
                opened.session, (*pr.BASE_KINDS, pr.A2A_KIND), a2a_claimed=True, switches=switches, ticks=ticks
            )
        probes = [pr.probe_of(entry) for entry in record["probes"]]
        back = pr.read_back(opened.session, probes, tick=False)
        self.assertTrue(back["passed"], back["reads"])
        ticks.resume()
        self.assertEqual(self.runner.tick, "running")
        done = pr.measure_completion(opened.session, probes, rounds=2, every=0.0)
        self.assertTrue(done["passed"], done["cases"])
        self.assertEqual(done["resends"], 0)
        wait = next(row for row in done["cases"] if row["kind"] == "vendor_wait")
        self.assertEqual(wait["open_rounds_read_as_eval_ro"], 0)

    def test_a_wait_with_a_round_still_open_in_the_database_is_not_complete(self) -> None:
        opened, switches, _ = compose_phase(self.stack, self.runner)
        with contextlib.redirect_stderr(io.StringIO()):
            record = pr.write(opened.session, [pr.A2A_KIND], a2a_claimed=True, switches=switches, partial=True)
        probe = pr.probe_of(record["probes"][0])
        self.stack.cases[probe.id]["status"] = "waiting_approval"
        done = pr.measure_completion(opened.session, [probe], rounds=0, every=0.0)
        self.assertFalse(done["passed"])
        self.assertEqual(done["cases"][0]["open_rounds_read_as_eval_ro"], 1)

    def test_a_failure_that_is_not_removed_fails_the_write_and_resumes_the_ticks(self) -> None:
        runner = FakeCompose(self.stack, fail="start")
        opened, switches, ticks = compose_phase(self.stack, runner)
        printed = io.StringIO()
        with contextlib.redirect_stderr(printed):
            record = pr.write(
                opened.session, (*pr.BASE_KINDS, pr.A2A_KIND), a2a_claimed=True, switches=switches, ticks=ticks
            )
        self.assertFalse(record["passed"])
        self.assertFalse(record["faults_removed"])
        self.assertIn("was not removed", printed.getvalue())
        self.assertFalse(record["ticks"]["left_paused"])
        self.assertEqual(record["ticks"]["resume"][0]["action"], "start")

    def test_a_failure_that_cannot_be_set_writes_nothing_for_its_kind(self) -> None:
        runner = FakeCompose(self.stack, fail="--force-recreate")
        opened, switches, _ = compose_phase(self.stack, runner)
        with contextlib.redirect_stderr(io.StringIO()):
            record = pr.write(opened.session, ["parked_case"], a2a_claimed=False, switches=switches, partial=True)
        self.assertFalse(record["passed"])
        self.assertIn("could not be set", record["not_written"][0]["note"])
        self.assertEqual(sum(1 for case in self.stack.cases.values() if case["kind"] == "parked-case"), 0)

    def test_ticks_that_cannot_be_paused_write_nothing(self) -> None:
        runner = FakeCompose(self.stack, fail="stop")
        opened, switches, ticks = compose_phase(self.stack, runner)
        with contextlib.redirect_stderr(io.StringIO()):
            record = pr.write(opened.session, pr.BASE_KINDS, a2a_claimed=False, switches=switches, ticks=ticks)
        self.assertFalse(record["passed"])
        self.assertEqual(self.stack.cases, {})
        self.assertTrue(all("could not be paused" in entry["note"] for entry in record["not_written"]))

    def test_an_error_inside_the_write_removes_the_failure_and_resumes_the_ticks(self) -> None:
        opened, switches, ticks = compose_phase(self.stack, self.runner)
        with (
            mock.patch.object(pr, "write_parked", side_effect=RuntimeError("boom")),
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(RuntimeError),
        ):
            pr.write(opened.session, ["parked_case"], a2a_claimed=False, switches=switches, ticks=ticks, partial=True)
        self.assertFalse(self.stack.provider_broken)
        self.assertEqual(self.runner.tick, "running")

    def test_a_write_without_a_parked_case_or_a_wait_pauses_no_tick(self) -> None:
        opened, switches, ticks = compose_phase(self.stack, self.runner)
        record = pr.write(
            opened.session, ["pending_approval"], a2a_claimed=False, switches=switches, ticks=ticks, partial=True
        )
        self.assertTrue(record["passed"])
        self.assertIsNone(record["ticks"])
        self.assertEqual(self.runner.calls, [])


class FakeGcloud:
    """A recording test double for gcloud: desk's revisions under --update-env-vars and --remove-env-vars (the fake
    provider fails while A4_FAULTS is set), counterparty's ingress (desk's calls refused while it is internal, unless
    the change is slow), its describe, the migration job's db_report probes executions with their log lines, and the
    two scheduler jobs. events, when given, is a shared journal of the gcloud commands, the sleeps and the uploads."""

    def __init__(
        self,
        stack: FakeStack,
        *,
        paused: set[str] | None = None,
        refuse: str = "",
        events: list[tuple[str, str]] | None = None,
        slow_ingress: bool = False,
        failed_restores: int = 0,
        ingress_revision: bool = False,
    ) -> None:
        self.stack = stack
        self.calls: list[tuple[str, ...]] = []
        self.revision = 7
        self.paused: set[str] = set(paused or ())
        self.refuse = refuse
        self.events = events if events is not None else []
        self.slow_ingress, self.failed_restores, self.ingress_revision = slow_ingress, failed_restores, ingress_revision
        self.ingress = pr.INGRESS_OPEN
        self.counterparty_revision = 3
        self.executed: list[str] = []

    def describe(self) -> str:
        image = "us-central1-docker.pkg.dev/p/a4/counterparty@sha256:" + "d" * 64
        return json.dumps(
            {
                "metadata": {"annotations": {pr.INGRESS_ANNOTATION: self.ingress}},
                "spec": {"template": {"spec": {"containers": [{"image": image}]}}},
                "status": {"latestReadyRevisionName": f"{names.COUNTERPARTY}-{self.counterparty_revision:05d}-xyz"},
            }
        )

    def run(self, argv: Any, *, stdin: str | None = None) -> Outcome:
        a = tuple(argv)
        self.calls.append(a)
        if a[:5] == ("gcloud", "run", "services", "update", names.COUNTERPARTY):
            value = a[5].removeprefix("--ingress=")
            self.events.append(("gcloud", f"ingress {value}"))
            if value == pr.INGRESS_OPEN and self.failed_restores > 0:
                self.failed_restores -= 1
                return Outcome(1, "", "ERROR: try again")
            self.ingress = value
            self.counterparty_revision += 1 if self.ingress_revision else 0
            self.stack.counterparty_down = value == pr.INGRESS_CLOSED and not self.slow_ingress
            return Outcome(0, "", "")
        if a[:5] == ("gcloud", "run", "services", "describe", names.COUNTERPARTY):
            return Outcome(0, self.describe(), "")
        if a[:4] == ("gcloud", "run", "jobs", "execute"):
            case = a[5].rsplit(":", 1)[1]
            self.executed.append(case)
            self.events.append(("gcloud", "probes read"))
            return Outcome(0, f"{names.MIGRATE}-r{len(self.executed)}\n", "")
        if a[:3] == ("gcloud", "logging", "read"):
            case = self.executed[-1]
            tables = [
                {"table": "cases.cases", "rows": 1, "sha256": "e" * 64},
                {"table": pr.REMOTE_TASKS, "rows": self.stack.open_rounds.get(case, 0), "sha256": "f" * 64},
            ]
            line = {
                "record": db_report.RECORD,
                "mode": "probes",
                "ok": True,
                "probes": [{"kind": pr.A2A_KIND, "id": case, "found": True, "tables": tables}],
            }
            return Outcome(0, json.dumps([{"jsonPayload": line}]), "")
        if a[:4] == ("gcloud", "run", "services", "update"):
            self.revision += 1
            self.stack.provider_broken = f"--update-env-vars={pr.FAULT_VARIABLE}={pr.PARKED_FAULT}" in a
            return Outcome(0, "", "")
        if "--format=value(status.latestReadyRevisionName)" in a:
            return Outcome(0, f"{a[4]}-{self.revision:05d}-abc\n", "")
        if a[:3] == ("gcloud", "scheduler", "jobs"):
            if a[3] == "describe":
                return Outcome(0, ("PAUSED" if a[4] in self.paused else "ENABLED") + "\n", "")
            if a[3] == self.refuse or (a[3] == "pause" and a[4] in self.paused):
                return Outcome(1, "", "ERROR: refused")
            (self.paused.add if a[3] == "pause" else self.paused.discard)(a[4])
            self.events.append(("gcloud", f"scheduler {a[3]}"))
            return Outcome(0, "", "")
        return Outcome(2, "", "unexpected command")


class CloudPhaseTest(unittest.TestCase):
    """Checks: T-DEP-05, T-DEP-07"""

    def test_the_parked_case_is_written_under_a_desk_revision_with_the_fault_plan(self) -> None:
        stack = FakeStack()
        cloud = FakeGcloud(stack)
        live = Live("csci599-a4-tests", cloud)
        session = compose(stack).session
        switches = pr.cloud_switches(live, session)
        self.assertEqual(set(switches), {"parked_case", pr.A2A_KIND})
        with contextlib.redirect_stderr(io.StringIO()):
            record = pr.write(
                session, ["parked_case"], a2a_claimed=False, switches=switches, ticks=pr.cloud_ticks(live), partial=True
            )
        self.assertTrue(record["passed"], record["not_written"])
        updates = [call for call in cloud.calls if call[:4] == ("gcloud", "run", "services", "update")]
        self.assertEqual(updates[0][4:6], (names.DESK, f"--update-env-vars={pr.FAULT_VARIABLE}={pr.PARKED_FAULT}"))
        self.assertEqual(updates[1][4:6], (names.DESK, f"--remove-env-vars={pr.FAULT_VARIABLE}"))
        journal = record["faults"][0]
        self.assertEqual(journal["applied"]["revision"], f"{names.DESK}-00008-abc")
        self.assertEqual(journal["removed"]["revision"], f"{names.DESK}-00009-abc")
        self.assertFalse(stack.provider_broken)
        self.assertEqual(cloud.paused, set(names.SCHEDULER_JOBS))
        self.assertLess(
            cloud.calls.index(pr.scheduler_job("csci599-a4-tests", "pause", names.TICK_GATE)),
            cloud.calls.index(updates[0]),
        )

    def test_a_job_already_paused_counts_as_paused_and_a_failed_resume_is_printed(self) -> None:
        cloud = FakeGcloud(FakeStack(), paused={names.TICK_DESK}, refuse="resume")
        live = Live("csci599-a4-tests", cloud)
        steps: list[dict[str, Any]] = []
        touched: list[str] = []
        self.assertTrue(pr.pause_scheduler(live, steps, touched))
        self.assertEqual([step.get("state") for step in steps], ["PAUSED", None])
        printed = io.StringIO()
        with contextlib.redirect_stderr(printed):
            resumed = pr.resume_scheduler(live, touched)
        self.assertEqual([step["passed"] for step in resumed], [False, False])
        self.assertIn(f"gcloud scheduler jobs resume {names.TICK_DESK}", printed.getvalue())

    def test_a_scheduler_command_names_one_job_of_the_deployment(self) -> None:
        for verb, job in (("delete", names.TICK_DESK), ("pause", "another-job")):
            with self.subTest(verb=verb, job=job), self.assertRaises(ValueError):
                pr.scheduler_job("csci599-a4-tests", verb, job)
        with self.assertRaises(ValueError):
            pr.scheduler_state("csci599-a4-tests", "another-job")


CLOUD_PROJECT = "csci599-a4-tests"


class Journaled:
    """The fake stack as a transport that notes each intake upload in the shared journal."""

    def __init__(self, stack: FakeStack, events: list[tuple[str, str]]) -> None:
        self.stack, self.events = stack, events

    def send(self, method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float) -> Response:
        if url.endswith("/intake") and method == "POST":
            self.events.append(("http", "intake"))
        return self.stack.send(method, url, headers, body, timeout)


class CloudVendorWaitTest(unittest.TestCase):
    """The vendor wait on Cloud Run: counterparty's ingress set to internal around the vendor upload, restored in a
    finally, with the same revision and image digest.

    Checks: T-DEP-05, T-DEP-07"""

    def phase(self, **fake: Any) -> tuple[FakeStack, FakeGcloud, Any, list[tuple[str, str]], Any]:
        events: list[tuple[str, str]] = []
        stack = FakeStack()
        cloud = FakeGcloud(stack, events=events, **fake)
        live = Live(CLOUD_PROJECT, cloud)
        session = pr.open_compose(
            ENV,
            transport=Journaled(stack, events),
            read_secret=lambda name: TICK_SECRET,
            sleep=lambda seconds: events.append(("sleep", str(seconds))),
            clock=Clock(),
        ).session
        session.remote_open = pr.cloud_open_rounds(live, lambda: session.clerk, sleep=lambda seconds: None)
        return stack, cloud, session, events, live

    def write(
        self, session: Any, live: Live, kinds: Any = (pr.A2A_KIND,), **options: Any
    ) -> tuple[dict[str, Any], str]:
        printed = io.StringIO()
        with contextlib.redirect_stderr(printed):
            record = pr.write(
                session,
                kinds,
                a2a_claimed=True,
                switches=pr.cloud_switches(live, session),
                ticks=pr.cloud_ticks(live),
                partial=kinds != (*pr.BASE_KINDS, pr.A2A_KIND),
                **options,
            )
        return record, printed.getvalue()

    def test_the_order_pause_close_wait_upload_confirm_restore_and_the_ticks_stay_paused(self) -> None:
        stack, cloud, session, events, live = self.phase()
        record, printed = self.write(session, live)
        self.assertTrue(record["passed"], record["not_written"])
        steps = [event for event in events if event[0] != "sleep" or event[1] == str(pr.INGRESS_WAIT_SECONDS)]
        self.assertEqual(
            steps,
            [
                ("gcloud", "scheduler pause"),
                ("gcloud", "scheduler pause"),
                ("gcloud", f"ingress {pr.INGRESS_CLOSED}"),
                ("sleep", str(pr.INGRESS_WAIT_SECONDS)),
                ("http", "intake"),
                ("gcloud", "probes read"),
                ("gcloud", f"ingress {pr.INGRESS_OPEN}"),
            ],
        )
        self.assertEqual(cloud.paused, set(names.SCHEDULER_JOBS))
        self.assertTrue(record["ticks"]["left_paused"])
        wait = record["probes"][0]
        self.assertEqual(wait["state"]["open_rounds_read_as_eval_ro"], 1)
        self.assertTrue(wait["state"]["parked_for_pickup"])
        journal = record["faults"][0]
        self.assertEqual(journal["applied"]["before"]["ingress"], pr.INGRESS_OPEN)
        self.assertEqual(journal["applied"]["during"]["ingress"], pr.INGRESS_CLOSED)
        removed = journal["removed"]
        self.assertTrue(removed["passed"] and removed["revision_unchanged"] and removed["image_digest_unchanged"])
        self.assertEqual(removed["after"]["revision"], journal["applied"]["before"]["revision"])
        self.assertEqual(set(removed["after"]), {"ingress", "revision", "image_digest", "read"})
        self.assertEqual(cloud.ingress, pr.INGRESS_OPEN)
        self.assertFalse(stack.counterparty_down)
        self.assertNotIn(CLOUD_PROJECT, json.dumps(record))
        self.assertNotIn(CLOUD_PROJECT, printed)
        self.assertIn(pr.PROJECT_PLACEHOLDER, printed)

    def test_an_error_during_the_upload_still_restores_ingress_and_resumes_the_ticks(self) -> None:
        stack, cloud, session, _, live = self.phase()
        with (
            mock.patch.object(pr, "write_vendor_wait", side_effect=RuntimeError("upload broke")),
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(RuntimeError),
        ):
            pr.write(
                session,
                [pr.A2A_KIND],
                a2a_claimed=True,
                switches=pr.cloud_switches(live, session),
                ticks=pr.cloud_ticks(live),
                partial=True,
            )
        self.assertEqual(cloud.ingress, pr.INGRESS_OPEN)
        self.assertFalse(stack.counterparty_down)
        self.assertEqual(cloud.paused, set())
        updates = [
            call[5] for call in cloud.calls if call[:5] == ("gcloud", "run", "services", "update", names.COUNTERPARTY)
        ]
        self.assertEqual(updates, ["--ingress=internal", "--ingress=all"])

    def test_a_restore_is_tried_three_times_then_the_manual_command_is_printed(self) -> None:
        _, cloud, session, _, live = self.phase(failed_restores=3)
        record, printed = self.write(session, live)
        removed = record["faults"][0]["removed"]
        self.assertEqual(len(removed["attempts"]), pr.INGRESS_ATTEMPTS)
        self.assertFalse(removed["passed"])
        self.assertFalse(record["passed"])
        self.assertFalse(record["faults_removed"])
        self.assertFalse(record["ticks"]["left_paused"])
        manual = f"gcloud run services update {names.COUNTERPARTY} --ingress=all --region={names.REGION}"
        self.assertIn(f"{manual} --project={pr.PROJECT_PLACEHOLDER}", printed)
        self.assertNotIn(CLOUD_PROJECT, printed)
        self.assertEqual(cloud.ingress, pr.INGRESS_CLOSED)
        _, cloud, session, _, live = self.phase(failed_restores=2)
        record, _ = self.write(session, live)
        self.assertTrue(record["passed"], record["faults"])
        self.assertEqual(len(record["faults"][0]["removed"]["attempts"]), 3)

    def test_a_new_counterparty_revision_fails_the_switch(self) -> None:
        _, _, session, _, live = self.phase(ingress_revision=True)
        record, _ = self.write(session, live)
        removed = record["faults"][0]["removed"]
        self.assertTrue(removed["ingress_restored"])
        self.assertFalse(removed["revision_unchanged"])
        self.assertTrue(removed["image_digest_unchanged"])
        self.assertFalse(removed["passed"])
        self.assertFalse(record["passed"])

    def test_a_wait_not_observed_stops_the_write_and_a2a_claimed_requires_it(self) -> None:
        stack, cloud, session, events, live = self.phase(slow_ingress=True)
        stack.vendor_closes = True  # counterparty still answers and closes the round within the segment
        record, printed = self.write(session, live, kinds=(*pr.BASE_KINDS, pr.A2A_KIND))
        self.assertFalse(record["passed"])
        self.assertIn(pr.A2A_KIND, record["missing_kinds"])
        self.assertIn("was not observed", printed)
        notes = {entry["kind"]: entry.get("note", "") for entry in record["not_written"]}
        self.assertTrue(notes["parked_case"].startswith("not written: the vendor wait was not observed"))
        self.assertTrue(notes["pending_approval"].startswith("not written"))
        self.assertEqual(events.count(("gcloud", f"ingress {pr.INGRESS_CLOSED}")), 1)
        self.assertEqual(cloud.ingress, pr.INGRESS_OPEN)
        self.assertFalse(record["ticks"]["left_paused"])
        self.assertFalse(any(case["kind"] == "parked-case" for case in stack.cases.values()))

    def test_an_ingress_that_does_not_read_all_is_left_as_it_is(self) -> None:
        _, cloud, session, _, live = self.phase()
        cloud.ingress = "internal-and-cloud-load-balancing"
        record, _ = self.write(session, live)
        self.assertFalse(record["passed"])
        self.assertIn("did not read all", record["faults"][0]["applied"]["note"])
        self.assertEqual(record["faults"][0]["removed"]["note"], "ingress was not changed")
        self.assertFalse(any(call[:4] == ("gcloud", "run", "services", "update") for call in cloud.calls))

    def test_the_write_command_takes_the_ingress_wait_for_the_cloud_switch(self) -> None:
        _, _, session, events, live = self.phase()
        arguments = pr._parser().parse_args(
            ["write", "--target", "cloud", "--project", CLOUD_PROJECT, "--out", "x.json", "--ingress-wait", "5"]
        )
        opened = pr.Opened(session, pr.secret_redactor([]), live=live)
        switches, ticks = pr.write_controls(arguments, ENV, opened)
        self.assertIsNotNone(ticks)
        switches[pr.A2A_KIND].apply()
        self.assertIn(("sleep", "5.0"), events)
        switches[pr.A2A_KIND].remove()

    def test_the_cloud_count_of_rounds_is_unknown_once_the_panel_shows_a_task(self) -> None:
        stack, cloud, session, _, live = self.phase()
        count = pr.cloud_open_rounds(live, lambda: session.clerk, sleep=lambda seconds: None)
        stack.cases[ident("wait")] = {
            "kind": "vendor-wait",
            "status": "parked",
            "park_reason": "dependency_unavailable",
        }
        stack.open_rounds[ident("wait")] = 2
        self.assertEqual(count(ident("wait")), 2)
        stack.frames[ident("wait")] = [("SendMessage", TERMINAL, "task-2", "message-2")]
        self.assertIsNone(count(ident("wait")))
        self.assertEqual(cloud.executed, [ident("wait")])
        self.assertEqual(
            pr.ingress_update(CLOUD_PROJECT, pr.INGRESS_CLOSED)[4:6], (names.COUNTERPARTY, "--ingress=internal")
        )
        with self.assertRaises(ValueError):
            pr.ingress_update(CLOUD_PROJECT, "none")


class StackUpTest(unittest.TestCase):
    """Checks: T-DEP-06"""

    def setUp(self) -> None:
        patcher = mock.patch.object(compose_up, "PROJECT", PROJECT)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_stack_comes_up_with_compose_ups_environment_and_no_tick(self) -> None:
        runner = FakeCompose(FakeStack())
        summary = pr.stack_up(runner, ENV, commit=lambda: "")
        self.assertTrue(summary["passed"], summary)
        up = next(index for index, call in enumerate(runner.calls) if "up" in call)
        self.assertEqual(runner.calls[up], (*PRODUCTION, "up", "-d", "--no-build", "--scale", "tick=0"))
        env = runner.envs[up]
        self.assertEqual(env["A4_BUILD_ID"], "build-m10")
        self.assertEqual(env["A4_IMAGE_DIGEST_DESK"], FakeCompose.image_id(f"{PROJECT}-desk"))
        self.assertEqual(summary["tick"], "0 containers")
        with_tick = pr.stack_up(runner, ENV, tick=True, files=pr.FILE_SETS["eval"], commit=lambda: "")
        self.assertEqual(runner.calls[-4][-3:], ("up", "-d", "--no-build"))
        self.assertIn("deploy/compose/compose.eval.yaml", with_tick["compose_files"])

    def test_the_default_project_and_a_project_compose_up_did_not_read_are_refused(self) -> None:
        runner = FakeCompose(FakeStack())
        default = {key: value for key, value in ENV.items() if key != "A4_COMPOSE_PROJECT"}
        with self.assertRaises(demo_reset.ResetError):
            pr.stack_up(runner, default, commit=lambda: "")
        with mock.patch.object(compose_up, "PROJECT", "csci599-a4-other"), self.assertRaises(pr.ProbeError):
            pr.stack_up(runner, ENV, commit=lambda: "")
        self.assertEqual(runner.calls, [])

    def test_the_stack_up_command_prints_its_summary(self) -> None:
        runner = FakeCompose(FakeStack())
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed), mock.patch.object(pr, "source_commit", lambda: ""):
            status = pr.main(["stack-up"], env=ENV, compose_runner=runner)
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(printed.getvalue())["tick"], "0 containers")


class OpenRoundsTest(unittest.TestCase):
    def test_the_eval_ro_count_of_open_rounds_and_none_when_the_read_fails(self) -> None:
        seen: list[Mapping[str, Any]] = []

        class Counting:
            def execute(self, sql: str, params: Mapping[str, Any]) -> list[tuple[int]]:
                seen.append(params)
                return [(2,)]

        @contextlib.contextmanager
        def connect(env: Mapping[str, str]) -> Iterator[Counting]:
            yield Counting()

        count = pr.compose_open_rounds(ENV, connect=connect)
        self.assertEqual(count(ident("case")), 2)
        self.assertEqual(seen[0]["case"], ident("case"))
        self.assertEqual(set(seen[0]["terminal"]), pr.TERMINAL_STATES)

        def broken(env: Mapping[str, str]) -> contextlib.AbstractContextManager[Counting]:
            raise pr.ProbeError("no password")

        self.assertIsNone(pr.compose_open_rounds(ENV, connect=broken)(ident("case")))


class MainWritePhaseTest(unittest.TestCase):
    def test_a_compose_write_runs_the_write_phase_through_the_injected_runner(self) -> None:
        stack = FakeStack()
        runner = FakeCompose(stack)
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "probes.json"
            printed = io.StringIO()
            with (
                mock.patch.object(compose_up, "PROJECT", PROJECT),
                mock.patch.object(pr, "source_commit", lambda: ""),
                mock.patch.object(pr, "compose_open_rounds", lambda env: stack.open_rounds.get),
                contextlib.redirect_stdout(printed),
                contextlib.redirect_stderr(printed),
            ):
                status = pr.main(
                    ["write", "--target", "compose", "--out", str(out), "--a2a-claimed"],
                    env=ENV,
                    transport=stack,
                    read_secret=lambda name: TICK_SECRET,
                    sleep=lambda s: None,
                    compose_runner=runner,
                )
            record = json.loads(out.read_text(encoding="ascii"))
        self.assertEqual(status, 0, printed.getvalue())
        self.assertTrue(record["complete"])
        self.assertEqual(runner.tick, "exited")
        self.assertNotIn(TICK_SECRET, json.dumps(record))


if __name__ == "__main__":
    unittest.main()
