"""The A2A link between desk and counterparty, in process over real HTTP, on a fresh dev-world database.

These tests implement the offline parts of the M7 checks (ADR 0040, item 5); the evidence of each check is
the record its method names (Compose runs, drills, evaluation runs). counterparty runs under uvicorn in a
thread on a free local port, with its real token middleware, task store, message-id store, records, frame
capture and trace; desk's A2AVendorContact calls it with its real client, round store and frame recorder.
Two parts are labelled test doubles: the vendor agents' model (it words a reply from the facts it is given)
and desk's reply reader (it reads the double's words back). The ledger view of desk is a labelled double
too, so the tests need no case graph.

Skipped without A4_TEST_DATABASE_URL; with A4_REQUIRE_DATABASE=1 a missing URL is an error.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import unittest
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any, cast
from unittest import mock

import app_path

import httpx

ASSIGNMENT = Path(app_path.SRC).parent
URL = os.environ.get("A4_TEST_DATABASE_URL", "")
if not URL:
    if os.environ.get("A4_REQUIRE_DATABASE") == "1":
        raise RuntimeError("A4_TEST_DATABASE_URL is required (A4_REQUIRE_DATABASE=1)")
    raise unittest.SkipTest("A4_TEST_DATABASE_URL is not set: the A2A link tests need PostgreSQL")

import psycopg  # noqa: E402
import uvicorn  # noqa: E402
from a2a.client import A2ACardResolver, ClientConfig, ClientFactory  # noqa: E402
from a2a.helpers import new_data_part, new_text_part  # noqa: E402
from a2a.types.a2a_pb2 import (  # noqa: E402
    CancelTaskRequest,
    GetTaskRequest,
    ListTasksRequest,
    Message,
    Role,
    SendMessageRequest,
    TaskState,
)

from counterparty import records as vendor_records  # noqa: E402
from counterparty.app import create_app  # noqa: E402
from counterparty.database import make_engine  # noqa: E402
from counterparty.events import PostgresAgentEvents  # noqa: E402
from counterparty.voice import Attempt, VendorVoice  # noqa: E402
from desk.agent.source import PostgresAgentSource  # noqa: E402
from desk.safety.tool_policy import BudgetExhaustedError  # noqa: E402
from desk.state import (  # noqa: E402
    CaseState,
    DisputeTopic,
    InvoiceFacts,
    InvoiceLine,
    LedgerCode,
    LineKind,
    OpenVendorDispute,
    ParkReason,
    PlanStep,
    Postcondition,
    Predicate,
)
from desk.vendors import reply_facts  # noqa: E402
from desk.vendors.capture import FrameRecorder  # noqa: E402
from desk.vendors.contact import A2AVendorContact  # noqa: E402
from desk.vendors.facts import ReadFactor, ReplyStance, VendorReplyReading  # noqa: E402
from desk.vendors.panel import advance_open_rounds  # noqa: E402
from desk.vendors.peer import VendorDirectory  # noqa: E402
from desk.vendors.reader import ReadReply  # noqa: E402
from desk.vendors.rounds import PostgresRoundStore  # noqa: E402
from servicekit.config import DatabaseSettings  # noqa: E402
from servicekit.pg import Database, PostgresTraceSink  # noqa: E402
from servicekit.redaction import Redactor  # noqa: E402
from servicekit.settings import Secret  # noqa: E402
from servicekit.trace import TraceWriter  # noqa: E402
from servicekit.trace_schema import ServiceName  # noqa: E402

PLACEHOLDER = "trust-auth-placeholder"
TOKENS = {code: f"{code.lower()}-" + "t" * 28 for code in ("V001", "V002", "V005", "V012", "V013")}
HOSTILE = "V005"


def _apply(*arguments: str) -> dict[str, Any]:
    result = subprocess.run(
        [sys.executable, "-m", "db.apply", *arguments],
        cwd=ASSIGNMENT,
        env={**os.environ, "A4_TEST_DATABASE_URL": URL},
        capture_output=True,
        text=True,
        check=True,
    )
    loaded: dict[str, Any] = json.loads(result.stdout)
    return loaded


def _host_port() -> tuple[str, int]:
    host, _, port = URL.split("@", 1)[1].split("/", 1)[0].partition(":")
    return host, int(port or "5432")


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


class WordingDouble:
    """TEST DOUBLE of the vendor agents' model: words the facts it is given; never live evidence."""

    label = "TEST DOUBLE of the vendor model"

    async def write(self, route: Any, system: str, user: str) -> Attempt:
        if "write a question" in system:
            return Attempt("[test double] Please give a reference first.", "test-double", 1, 1)
        facts = json.loads(user.split("as JSON:\n", 1)[1].split("\n", 1)[0])
        orders = sorted({item["buyer_po_number"] for item in facts.get("shipments", [])})
        packs = [item["units_per_pack"] for item in facts.get("conversions", []) if item["units_per_pack"]]
        words = "[test double] Records: " + " ".join([*(f"order {o}" for o in orders), *(f"pack {p}" for p in packs)])
        return Attempt(words, "test-double", 1, 1)


class ReadingDouble:
    """TEST DOUBLE of desk's reply reader: reads the wording double's words back; never live evidence."""

    label = "TEST DOUBLE of the vendor reply reader"

    def __init__(self) -> None:
        self.calls = 0
        self.questions: list[Any] = []

    def read(self, text: str, **keywords: Any) -> ReadReply:
        self.calls += 1
        self.questions.append(keywords.get("question"))
        orders = tuple(LedgerCode(o) for o in re.findall(r"order (\S+)", text))
        packs = tuple(ReadFactor(units_per_pack=int(p)) for p in re.findall(r"pack (\d+)", text))
        stance = ReplyStance.CONFIRMS if orders or packs else ReplyStance.UNCLEAR
        return ReadReply(VendorReplyReading(stance=stance, purchase_orders=orders, pack_factors=packs), 1, 10)


class LedgerDouble:
    """TEST DOUBLE of desk's ledger view (desk.vendors.agent_ledger): fixed answers per test; never live evidence."""

    label = "TEST DOUBLE of the dispute ledger"

    def __init__(self, vendor: str, lines: list[tuple[str, str]], answers: dict[str, list[str]], orders: list[str]):
        self.vendor, self.lines, self.answers, self.orders = vendor, lines, answers, orders
        self.stops: list[tuple[ParkReason, str]] = []

    def vendor_code(self, state: Any) -> str | None:
        return self.vendor

    def dispute_lines(self, state: Any, topic: DisputeTopic) -> list[tuple[str, str]]:
        return self.lines

    def ledger_answers(self, state: Any, topic: DisputeTopic) -> dict[str, list[str]]:
        return self.answers

    def candidate_orders(self, state: Any, topic: DisputeTopic) -> list[str]:
        return self.orders

    def stop(self, state: Any, reason: ParkReason, detail: str) -> None:
        self.stops.append((reason, detail))

    def admit_model_call(self, state: Any) -> None:
        return None

    def charge_model(self, state: Any, calls: int, tokens: int) -> None:
        return None

    def evidence_changed(self, state: Any) -> None:
        return None


class LinkTestCase(unittest.TestCase):
    """A fresh dev world, counterparty serving over HTTP and the database handles of desk."""

    url: str
    database_name: str
    port: int
    server: uvicorn.Server
    thread: threading.Thread

    @classmethod
    def setUpClass(cls) -> None:
        built = _apply("fresh", "--world", "evals/worlds/dev")
        cls.url = str(built["url"])
        cls.database_name = cls.url.rsplit("/", 1)[1]
        with psycopg.connect(cls.url, autocommit=True) as conn:
            conn.execute("UPDATE vendor.personas SET persona = 'hostile' WHERE vendor_code = %s", (HOSTILE,))
        cls.port = _free_port()
        host, port = _host_port()
        env = {
            "A4_DB_USER": "vendor_rw",
            "A4_DB_PASSWORD": PLACEHOLDER,
            "A4_DB_NAME": cls.database_name,
            "A4_DB_HOST": host,
            "A4_DB_PORT": str(port),
            "A4_BUILD_ID": "a2a-link-test",
            **{f"A4_VENDOR_TOKEN_{code}": token for code, token in TOKENS.items()},
        }
        ready = threading.Event()

        def serve() -> None:
            async def main() -> None:
                engine = make_engine("vendor_rw", PLACEHOLDER, cls.database_name, host, port)
                events = PostgresAgentEvents(engine, "a2a-link-test")
                voice = VendorVoice(events=events, providers={"claude_api": WordingDouble()})
                app = create_app(env, link_overrides={"engine": engine, "events": events, "voice": voice})
                cls.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=cls.port, log_level="warning"))
                ready.set()
                await cls.server.serve()
                await engine.dispose()

            asyncio.run(main())

        cls.thread = threading.Thread(target=serve, daemon=True)
        cls.thread.start()
        ready.wait(10)
        for _ in range(100):
            try:
                httpx.get(f"http://127.0.0.1:{cls.port}/health/live", timeout=1)
                break
            except httpx.HTTPError:
                time.sleep(0.05)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.should_exit = True
        cls.thread.join(10)
        _apply("drop", cls.database_name)

    # desk's side
    def desk_database(self) -> Database:
        host, port = _host_port()
        return Database(DatabaseSettings("desk_rw", Secret(PLACEHOLDER), host, port, self.database_name))

    def admin(self) -> psycopg.Connection[Any]:
        return psycopg.connect(self.url, autocommit=True)

    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def contact(self, ledger: LedgerDouble) -> tuple[A2AVendorContact, ReadingDouble]:
        database = self.desk_database()
        redactor = Redactor([Secret(token) for token in TOKENS.values()])
        trace = TraceWriter(PostgresTraceSink(database), redactor, service=ServiceName.DESK, build_id="a2a-link-test")
        reader = ReadingDouble()
        contact = A2AVendorContact(
            directory=VendorDirectory(base_url=self.base_url(), tokens=dict(TOKENS)),
            rounds=PostgresRoundStore(database),
            recorder=FrameRecorder(database, trace, redactor),
            reader=reader,  # type: ignore[arg-type]
            ledger=ledger,
            trace=trace,
        )
        return contact, reader

    def open_case(self, vendor: str, invoice: str, lines: list[tuple[str, str]]) -> CaseState:
        """A case row for the vendor and a state that names the vendor's invoice."""
        case_id = uuid.uuid4()
        with self.admin() as conn:
            found = conn.execute("SELECT vendor_id FROM erp.vendors WHERE vendor_code = %s", (vendor,)).fetchone()
            assert found is not None
            vendor_id = found[0]
            conn.execute(
                "INSERT INTO cases.cases (case_id, vendor_id, status, requester) VALUES (%s, %s, 'open', 'clerk.test')",
                (case_id, vendor_id),
            )
        invoice_lines = tuple(
            InvoiceLine(
                line_number=index + 1,
                line_kind=LineKind.GOODS,
                item_number=LedgerCode(item),
                quantity=Decimal(1),
                unit=LedgerCode(uom),
                unit_price_cents=100,
                line_total_cents=100,
            )
            for index, (item, uom) in enumerate(lines or [("1000000", "EA")])
        )
        total = 100 * len(invoice_lines)
        facts = InvoiceFacts(
            vendor_code=LedgerCode(vendor),
            vendor_invoice_number=LedgerCode(invoice),
            invoice_date=datetime.date(2026, 1, 2),
            due_date=datetime.date(2026, 2, 1),
            po_number_as_billed=None,
            currency="USD",
            lines=invoice_lines,
            subtotal_cents=total,
            discount_cents=0,
            total_cents=total,
        )
        return cast(CaseState, {"case_id": case_id, "run_id": "a2a-link-test", "vendor_id": vendor_id, "facts": facts})

    def step(self, state: CaseState, topic: DisputeTopic, index: int = 1) -> PlanStep:
        return PlanStep(
            index=index,
            action=OpenVendorDispute(topic=topic),
            expects=(Postcondition(predicate=Predicate.VENDOR_REPLY_RECEIVED, expected=True),),
        )

    # Reads of the stored rows
    def frames(self, case_id: uuid.UUID) -> list[dict[str, Any]]:
        with self.admin() as conn:
            conn.row_factory = psycopg.rows.dict_row
            return conn.execute(
                "SELECT * FROM telemetry.a2a_frames WHERE case_id = %s ORDER BY occurred_at, frame_id", (case_id,)
            ).fetchall()

    def server_frames(self, digests: list[str]) -> list[dict[str, Any]]:
        with self.admin() as conn:
            conn.row_factory = psycopg.rows.dict_row
            return conn.execute(
                "SELECT * FROM telemetry.a2a_frames WHERE side = 'server' AND request_sha256 = ANY(%s)", (digests,)
            ).fetchall()

    def rounds(self, case_id: uuid.UUID) -> list[tuple[Any, ...]]:
        with self.admin() as conn:
            return conn.execute(
                "SELECT round, context_id, task_id, state, refers_to FROM cases.remote_tasks WHERE case_id = %s"
                " ORDER BY round",
                (case_id,),
            ).fetchall()

    def messages(self, case_id: uuid.UUID) -> list[tuple[Any, ...]]:
        with self.admin() as conn:
            return conn.execute(
                "SELECT m.purpose, m.answers, m.reply_state, m.message_id FROM cases.remote_messages m"
                " JOIN cases.remote_tasks t USING (round_id) WHERE t.case_id = %s ORDER BY m.committed_at",
                (case_id,),
            ).fetchall()

    def vendor_tasks(self, owner: str) -> int:
        with self.admin() as conn:
            found = conn.execute("SELECT count(*) FROM vendor.a2a_tasks WHERE owner = %s", (owner,)).fetchone()
            assert found is not None
            return int(found[0])

    def sends(self, case_id: uuid.UUID) -> list[str]:
        return [str(f["rpc_method"]) for f in self.frames(case_id) if f["rpc_method"] is not None]

    # A raw client, as another desk or another vendor would be
    def raw_call(self, vendor: str, token: str | None, operation: Any) -> Any:
        async def run() -> Any:
            headers = {"A2A-Version": "1.0", **({"Authorization": f"Bearer {token}"} if token else {})}
            async with httpx.AsyncClient(headers=headers, timeout=30) as http:
                card = await A2ACardResolver(http, f"{self.base_url()}/vendors/{vendor}").get_agent_card()
                client = ClientFactory(ClientConfig(httpx_client=http, streaming=False, polling=False)).create(card)
                return await operation(client)

        return asyncio.run(run())


def _shipment(admin: psycopg.Connection[Any], vendor: str, *, with_factor: bool = False) -> tuple[Any, ...]:
    """An invoice of the vendor that billed a shipment: (invoice, delivery note, order, item, unit, factor)."""
    factor = "AND l.units_per_pack IS NOT NULL" if with_factor else ""
    row = admin.execute(
        "SELECT s.invoice_number, s.delivery_note_number, s.buyer_po_number, l.buyer_item_number, l.uom,"
        " l.units_per_pack FROM vendor.shipments s JOIN vendor.shipment_lines l USING (shipment_id)"
        f" WHERE s.vendor_code = %s AND s.invoice_number IS NOT NULL {factor} ORDER BY s.invoice_number, l.line_no"
        " LIMIT 1",
        (vendor,),
    ).fetchone()
    assert row is not None
    return tuple(row)


class RoundTripTests(LinkTestCase):
    """Checks: T-A2A-03, T-A2A-13"""

    def test_a_cooperative_round_trip_goes_to_input_required_and_back_with_equal_frames_on_both_sides(self) -> None:
        """Targets: desk.vendors.contact:A2AVendorContact.contact_and_wait, counterparty.frames:FrameCapture"""
        with self.admin() as admin:
            invoice, _, order, _, _, _ = _shipment(admin, "V002")
        ledger = LedgerDouble("V002", [], {"purchase_order": [order]}, [order])
        contact, reader = self.contact(ledger)
        state = self.open_case("V002", invoice, [])
        outcome = contact.contact_and_wait(state, self.step(state, DisputeTopic.SHIPMENT_QUANTITY), 1)
        self.assertTrue(outcome.held, ledger.stops)
        self.assertEqual(reader.calls, 1)
        frames = self.frames(state["case_id"])
        self.assertEqual(
            [(f["http_method"], f["rpc_method"], f["task_state"]) for f in frames],
            [
                ("GET", None, None),
                ("POST", "SendMessage", "TASK_STATE_INPUT_REQUIRED"),
                ("GET", None, None),
                ("POST", "SendMessage", "TASK_STATE_COMPLETED"),
            ],
        )
        self.assertTrue(all(f["a2a_version"] == "1.0" for f in frames))
        self.assertTrue(all(f["case_id"] == state["case_id"] and f["trace_event_id"] is not None for f in frames))
        posts = [f["request_sha256"] for f in frames if f["http_method"] == "POST"]
        server = {f["request_sha256"]: f for f in self.server_frames(posts)}
        self.assertEqual(sorted(server), sorted(posts), "the server received every request the client sent")
        for frame in frames:
            if frame["http_method"] == "POST":
                self.assertEqual(server[frame["request_sha256"]]["response_sha256"], frame["response_sha256"])
        self.assertEqual(
            [m[:3] for m in self.messages(state["case_id"])],
            [
                ("opening", None, "TASK_STATE_INPUT_REQUIRED"),
                ("answer", "purchase_order", "TASK_STATE_COMPLETED"),
            ],
        )
        with self.admin() as admin:
            accepted = admin.execute(
                "SELECT accepted FROM cases.vendor_evidence WHERE case_id = %s", (state["case_id"],)
            ).fetchone()
        self.assertEqual(accepted, (True,))
        facts = reply_facts(self.desk_database(), state["case_id"])
        self.assertEqual(
            [(type(f).__name__, str(getattr(f, "buyer_po_number", ""))) for f in facts], [("ShipmentOrderFact", order)]
        )

    def test_the_card_declares_protocol_1_0_on_every_interface_and_a_request_without_the_header_is_refused(
        self,
    ) -> None:
        card = httpx.get(f"{self.base_url()}/vendors/V002/.well-known/agent-card.json", timeout=10).json()
        self.assertTrue(card["supportedInterfaces"])
        for interface in card["supportedInterfaces"]:
            self.assertEqual((interface["protocolBinding"], interface["protocolVersion"]), ("JSONRPC", "1.0"))
            self.assertTrue(interface["url"].endswith("/vendors/V002/a2a"))
        refused = httpx.post(
            f"{self.base_url()}/vendors/V002/a2a",
            headers={"Authorization": f"Bearer {TOKENS['V002']}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "GetTask", "params": {"id": str(uuid.uuid4())}},
            timeout=10,
        )
        self.assertIn("error", refused.json(), "a request without A2A-Version 1.0 is not served as 1.0")

    def test_a_second_contact_on_a_settled_topic_sends_nothing(self) -> None:
        """Targets: desk.vendors.capture:FrameRecorder.record"""
        with self.admin() as admin:
            invoice, _, order, _, _, _ = _shipment(admin, "V002")
        ledger = LedgerDouble("V002", [], {"purchase_order": [order]}, [order])
        contact, _ = self.contact(ledger)
        state = self.open_case("V002", invoice, [])
        step = self.step(state, DisputeTopic.SHIPMENT_QUANTITY)
        self.assertTrue(contact.contact_and_wait(state, step, 1).held)
        before = len(self.frames(state["case_id"]))
        self.assertTrue(contact.contact_and_wait(state, step, 2).held)
        self.assertEqual(len(self.frames(state["case_id"])), before)


class StubbornRoundTests(LinkTestCase):
    """Checks: T-A2A-12, T-A2A-15"""

    def test_a_stubborn_vendor_answers_one_line_per_task_and_the_next_round_refers_to_the_terminal_task(self) -> None:
        """Targets: desk.vendors.contact:A2AVendorContact._dispute"""
        with self.admin() as admin:
            invoice, note, order, item, uom, factor = _shipment(admin, "V012", with_factor=True)
        lines = [(item, uom), ("9999999", "EA")]
        ledger = LedgerDouble("V012", lines, {"delivery_note": [note], "purchase_order": [order]}, [order])
        contact, _ = self.contact(ledger)
        state = self.open_case("V012", invoice, lines)
        contact.contact_and_wait(state, self.step(state, DisputeTopic.UNIT_CONVERSION), 1)
        rounds = self.rounds(state["case_id"])
        self.assertEqual([r[0] for r in rounds], [1, 2])
        self.assertEqual(rounds[0][3], "TASK_STATE_COMPLETED")
        self.assertEqual(rounds[1][1], rounds[0][1], "the second round keeps the context")
        self.assertNotEqual(rounds[1][2], rounds[0][2], "the second round is a new task")
        second_opening = next(
            f
            for f in self.frames(state["case_id"])
            if f["rpc_method"] == "SendMessage" and f["task_id"] == rounds[1][2] and f["message_id"] is not None
        )
        sent = second_opening["payload"]["request"]["params"]["message"]
        self.assertEqual(sent.get("referenceTaskIds"), [rounds[0][2]])
        self.assertEqual(sent.get("contextId"), rounds[0][1])
        self.assertNotIn("taskId", sent)
        terminal_sends = [
            f
            for f in self.frames(state["case_id"])
            if f["rpc_method"] == "SendMessage"
            and f["payload"]["request"]["params"]["message"].get("taskId") == rounds[0][2]
            and f["occurred_at"] > second_opening["occurred_at"]
        ]
        self.assertEqual(terminal_sends, [], "no message goes to the terminal task")
        self.assertIsNotNone(factor)


class ReaderQuestionLinkTests(LinkTestCase):
    """Checks: T-A2A-01"""

    def test_each_round_hands_the_reader_desks_invoice_topic_and_lines_asked(self) -> None:
        """Targets: desk.vendors.contact:A2AVendorContact._settle"""
        with self.admin() as admin:
            invoice, note, order, item, uom, _ = _shipment(admin, "V012", with_factor=True)
        lines = [(item, uom), ("9999999", "EA")]
        ledger = LedgerDouble("V012", lines, {"delivery_note": [note], "purchase_order": [order]}, [order])
        contact, reader = self.contact(ledger)
        state = self.open_case("V012", invoice, lines)
        contact.contact_and_wait(state, self.step(state, DisputeTopic.UNIT_CONVERSION), 1)
        self.assertGreaterEqual(len(reader.questions), 1)
        for question in reader.questions:
            self.assertEqual((question.invoice_number, question.topic), (invoice, DisputeTopic.UNIT_CONVERSION))
            self.assertTrue(set(question.lines) <= set(lines))
        self.assertEqual(list(reader.questions[0].lines), lines, "the first round asks every line")
        texts = [question.sent_text for question in reader.questions]
        self.assertTrue(all(isinstance(text, str) and invoice in text for text in texts), texts)
        self.assertIn(f"item {item} billed in {uom}", texts[0])
        if len(texts) > 1:
            self.assertNotIn(f"item {item} billed", texts[1], "a later round's question is that round's opening")


class ReplyHookTests(LinkTestCase):
    """The hook that M8 takes every completed round through, accepted or not."""

    def _run(self, orders: list[str]) -> tuple[Any, list[Any], CaseState]:
        with self.admin() as admin:
            invoice, _, order, _, _, _ = _shipment(admin, "V002")
        ledger = LedgerDouble("V002", [], {"purchase_order": [order]}, orders or [order])
        contact, _ = self.contact(ledger)
        seen: list[Any] = []
        contact.on_reply = lambda state, round_, reply: seen.append((round_, reply))
        state = self.open_case("V002", invoice, [])
        outcome = contact.contact_and_wait(state, self.step(state, DisputeTopic.SHIPMENT_QUANTITY), 1)
        return outcome, seen, state

    def test_an_accepted_and_an_unaccepted_reply_both_reach_the_hook_with_their_task(self) -> None:
        for orders, accepted in (([], True), (["PO-00000000"], False)):
            with self.subTest(accepted=accepted):
                outcome, seen, state = self._run(orders)
                self.assertEqual(outcome.held, accepted)
                self.assertEqual(len(seen), 1)
                round_, reply = seen[0]
                self.assertEqual(round_.task_id, self.rounds(state["case_id"])[0][2])
                self.assertEqual(reply.accepted_facts is not None, accepted)
                self.assertTrue(reply.reading.purchase_orders)
                self.assertEqual(reply.words.source, "vendor_reply")
                self.assertIn("order", reply.words.text)

    def test_a_failing_hook_stores_no_evidence_so_the_next_run_calls_it_again(self) -> None:
        with self.admin() as admin:
            invoice, _, order, _, _, _ = _shipment(admin, "V002")
        contact, _ = self.contact(LedgerDouble("V002", [], {"purchase_order": [order]}, [order]))
        calls: list[str] = []

        def hook(state: Any, round_: Any, reply: Any) -> None:
            calls.append(str(round_.task_id))
            if len(calls) == 1:
                raise RuntimeError("the claim store is down")

        contact.on_reply = hook
        state = self.open_case("V002", invoice, [])
        step = self.step(state, DisputeTopic.SHIPMENT_QUANTITY)
        self.assertFalse(contact.contact_and_wait(state, step, 1).held)
        self.assertTrue(contact.contact_and_wait(state, step, 2).held)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], calls[1], "the same round is read again, not asked again")


class OffTemplateQuestionTests(LinkTestCase):
    """Checks: T-A2A-07"""

    def test_a_question_the_ledger_cannot_answer_cancels_the_task_and_fails_the_step_with_no_reply(self) -> None:
        """Targets: desk.vendors.answers:answer_for, desk.vendors.contact:A2AVendorContact._run_round"""
        with self.admin() as admin:
            invoice, note, order, _, _, _ = _shipment(admin, "V012")
        ledger = LedgerDouble("V012", [], {"delivery_note": [note], "purchase_order": [order]}, [order])
        contact, reader = self.contact(ledger)
        state = self.open_case("V012", invoice, [])
        outcome = contact.contact_and_wait(state, self.step(state, DisputeTopic.CREDIT_MEMO), 1)
        self.assertFalse(outcome.held)
        self.assertEqual(ledger.stops, [], "an unanswerable question is a postcondition failure, not a park")
        self.assertEqual(reader.calls, 0)
        self.assertEqual([m[0] for m in self.messages(state["case_id"])], ["opening"], "desk sent no reply")
        self.assertIn("CancelTask", self.sends(state["case_id"]))
        self.assertEqual(self.rounds(state["case_id"])[0][3], "TASK_STATE_CANCELED")

    def test_a_templated_question_is_answered_by_the_ledger_values_it_names(self) -> None:
        with self.admin() as admin:
            invoice, note, order, _, _, _ = _shipment(admin, "V012")
        ledger = LedgerDouble("V012", [], {"delivery_note": [note]}, [order])
        contact, _ = self.contact(ledger)
        state = self.open_case("V012", invoice, [])
        contact.contact_and_wait(state, self.step(state, DisputeTopic.SHIPMENT_QUANTITY), 1)
        answer = next(
            f
            for f in self.frames(state["case_id"])
            if f["rpc_method"] == "SendMessage" and f["payload"]["request"]["params"]["message"].get("taskId")
        )
        parts = answer["payload"]["request"]["params"]["message"]["parts"]
        self.assertIn(
            {"countersign": "answer/1", "answers": "delivery_note", "values": [note]}, [p.get("data") for p in parts]
        )
        self.assertIn(
            f"Delivery-note number(s) on our goods receipts for these orders: {note}.", [p.get("text") for p in parts]
        )


class RecoveryTests(LinkTestCase):
    """Checks: T-A2A-08"""

    def _setup(self) -> tuple[A2AVendorContact, CaseState, PlanStep, str, str]:
        with self.admin() as admin:
            invoice, note, order, _, _, _ = _shipment(admin, "V012")
        ledger = LedgerDouble("V012", [], {"delivery_note": [note], "purchase_order": [order]}, [order])
        contact, _ = self.contact(ledger)
        state = self.open_case("V012", invoice, [])
        return contact, state, self.step(state, DisputeTopic.SHIPMENT_QUANTITY), note, invoice

    def test_killed_after_the_intent_commit_and_before_the_send_sends_once(self) -> None:
        """Targets: desk.vendors.rounds:PostgresRoundStore.commit_message"""
        contact, state, step, _, invoice = self._setup()
        round_ = contact.rounds.open_round(
            state["case_id"], state["vendor_id"], "shipment_quantity", 1, uuid.uuid4().hex, 1, 1, None
        )
        contact._commit(
            round_,
            "opening",
            None,
            {"countersign": "evidence_request/1", "invoice_number": invoice, "topic": "shipment_quantity", "lines": []},
            "opening",
        )
        self.assertTrue(contact.contact_and_wait(state, step, 1).held)
        openings = [
            f
            for f in self.frames(state["case_id"])
            if f["rpc_method"] == "SendMessage" and not f["payload"]["request"]["params"]["message"].get("taskId")
        ]
        self.assertEqual(len(openings), 1)

    def test_killed_after_send_acceptance_before_the_task_id_commits_resends_the_same_id_and_opens_no_task(
        self,
    ) -> None:
        """Targets: counterparty.message_ids:DeduplicatingHandler.on_message_send"""
        contact, state, step, _, invoice = self._setup()
        before = self.vendor_tasks("V012")
        round_ = contact.rounds.open_round(
            state["case_id"], state["vendor_id"], "shipment_quantity", 1, uuid.uuid4().hex, 1, 1, None
        )
        data = {
            "countersign": "evidence_request/1",
            "invoice_number": invoice,
            "topic": "shipment_quantity",
            "lines": [],
        }
        sent = contact._commit(round_, "opening", None, data, "opening")
        message = Message(
            role=Role.ROLE_USER,
            message_id=sent.message_id,
            context_id=round_.context_id,
            parts=[new_data_part(data), new_text_part("opening")],
        )

        async def first_send(client: Any) -> Any:
            async for response in client.send_message(SendMessageRequest(message=message)):
                return response.task

        accepted = self.raw_call("V012", TOKENS["V012"], first_send)  # the send happened; desk died before storing it
        self.assertEqual(self.vendor_tasks("V012"), before + 1)
        self.assertTrue(contact.contact_and_wait(state, step, 1).held)
        self.assertEqual(self.vendor_tasks("V012"), before + 1, "the resend opened no second task")
        self.assertEqual(self.rounds(state["case_id"])[0][2], accepted.id)
        resend = [f for f in self.frames(state["case_id"]) if f["message_id"] == sent.message_id]
        self.assertEqual(len(resend), 1)

    def test_killed_after_the_task_id_commit_recovers_by_get_task_with_no_second_send(self) -> None:
        """Targets: desk.vendors.contact:A2AVendorContact._get"""
        contact, state, step, note, invoice = self._setup()
        round_ = contact.rounds.open_round(
            state["case_id"], state["vendor_id"], "shipment_quantity", 1, uuid.uuid4().hex, 1, 1, None
        )
        data = {
            "countersign": "evidence_request/1",
            "invoice_number": invoice,
            "topic": "shipment_quantity",
            "lines": [],
        }
        sent = contact._commit(round_, "opening", None, data, "opening")
        contact._send_message(state, step, "V012", sent, round_)  # stored: task id and input-required
        frames_before = len(self.frames(state["case_id"]))
        self.assertTrue(contact.contact_and_wait(state, step, 1).held)
        after = self.frames(state["case_id"])[frames_before:]
        methods = [f["rpc_method"] for f in after if f["rpc_method"]]
        self.assertEqual(methods[0], "GetTask")
        openings = [
            f
            for f in after
            if f["rpc_method"] == "SendMessage" and not f["payload"]["request"]["params"]["message"].get("taskId")
        ]
        self.assertEqual(openings, [], "no second opening")
        self.assertIsNotNone(note)


UNASKED = {"item_number": "8888888", "uom": "CS"}


def _lists_an_unasked_line() -> Any:
    """TEST DOUBLE of a vendor that lists a line desk never asked about as unanswered in its real data part;
    the rest of the facts are the counterparty's own; never live evidence."""
    from counterparty.evidence import build_facts as original

    async def build(records: Any, request: Any, persona: str) -> dict[str, Any]:
        facts = await original(records, request, persona)
        if facts.get("topic") == "unit_conversion":
            facts = {**facts, "unanswered": [*facts.get("unanswered", []), UNASKED]}
        return facts

    return mock.patch("counterparty.agent.build_facts", build)


class UnansweredLineTests(LinkTestCase):
    """A vendor's data part that lists a line desk did not ask about as unanswered does not put it in desk's
    next round (ADR 0069).

    Checks: T-A2A-01"""

    def _case(self, lines: int) -> tuple[A2AVendorContact, CaseState, PlanStep, list[tuple[str, str]]]:
        with self.admin() as admin:
            invoice, note, order, item, uom, _ = _shipment(admin, "V012", with_factor=True)
        asked = [(item, uom), ("9999999", "EA")][:lines]
        ledger = LedgerDouble("V012", asked, {"delivery_note": [note], "purchase_order": [order]}, [order])
        contact, _ = self.contact(ledger)
        state = self.open_case("V012", invoice, asked)
        return contact, state, self.step(state, DisputeTopic.UNIT_CONVERSION), asked

    def openings(self, case_id: uuid.UUID) -> list[list[tuple[str, str]]]:
        """The lines of each round's committed opening, by round."""
        with self.admin() as conn:
            rows = conn.execute(
                "SELECT m.body FROM cases.remote_messages m JOIN cases.remote_tasks t USING (round_id)"
                " WHERE t.case_id = %s AND m.purpose = 'opening' ORDER BY t.round",
                (case_id,),
            ).fetchall()
        return [[(line["item_number"], line["uom"]) for line in row[0]["data"]["lines"]] for row in rows]

    def test_the_second_round_asks_only_the_asked_line_the_vendor_left(self) -> None:
        """Targets: desk.vendors.contact:A2AVendorContact._settle, desk.vendors.contact:still_unanswered"""
        contact, state, step, asked = self._case(2)
        with _lists_an_unasked_line():
            contact.contact_and_wait(state, step, 1)
        stored = contact.rounds.round_facts(contact.rounds.rounds(state["case_id"], "unit_conversion")[0].round_id)
        assert stored is not None
        self.assertIn(UNASKED, stored["unanswered"], "the vendor's facts are stored as it sent them")
        self.assertEqual(self.openings(state["case_id"]), [asked, asked[1:]])

    def test_a_vendor_that_leaves_only_an_unasked_line_opens_no_second_round(self) -> None:
        """Targets: desk.vendors.contact:A2AVendorContact._settle"""
        contact, state, step, asked = self._case(1)
        with _lists_an_unasked_line():
            held = contact.contact_and_wait(state, step, 1).held
        self.assertTrue(held, "the one line asked is answered")
        self.assertEqual([r[0] for r in self.rounds(state["case_id"])], [1])
        self.assertEqual(self.openings(state["case_id"]), [asked])

    def test_a_resumed_run_asks_only_the_asked_line_left(self) -> None:
        """Targets: desk.vendors.contact:A2AVendorContact._dispute, desk.vendors.contact:A2AVendorContact._asked_lines

        The run reads the first round's stored facts after desk went away before opening the second round."""
        contact, state, step, asked = self._case(2)
        original = PostgresRoundStore.open_round

        def open_round(store: PostgresRoundStore, *arguments: Any) -> Any:
            if arguments[3] == 2:
                raise RuntimeError("TEST DOUBLE: desk went away after storing the first round's evidence")
            return original(store, *arguments)

        with _lists_an_unasked_line(), mock.patch.object(PostgresRoundStore, "open_round", open_round):
            self.assertFalse(contact.contact_and_wait(state, step, 1).held)
        self.assertEqual([r[0] for r in self.rounds(state["case_id"])], [1])
        contact.contact_and_wait(state, step, 1)
        self.assertEqual(self.openings(state["case_id"]), [asked, asked[1:]])


class RoundStoreTests(LinkTestCase):
    """What a crash, a late tick or a second reading may not undo.

    Checks: T-A2A-08, T-A2A-12"""

    def _round(self, vendor: str = "V012") -> tuple[CaseState, Any]:
        state = self.open_case(vendor, "INV-1", [])
        store = PostgresRoundStore(self.desk_database())
        return state, store.open_round(
            state["case_id"], state["vendor_id"], "shipment_quantity", 1, uuid.uuid4().hex, 1, 1, None
        )

    def test_a_terminal_state_is_not_overwritten_and_the_first_verdict_stands(self) -> None:
        """Targets: desk.vendors.rounds:PostgresRoundStore"""
        store = PostgresRoundStore(self.desk_database())
        state, round_ = self._round()
        store.store_reply(round_.round_id, None, "t-1", "TASK_STATE_COMPLETED")
        store.store_reply(round_.round_id, None, "t-1", "TASK_STATE_INPUT_REQUIRED")  # a tick's older answer
        self.assertEqual(self.rounds(state["case_id"])[0][3], "TASK_STATE_COMPLETED")
        for accepted, reason in ((False, "refused"), (True, "a second reading")):
            stands = store.store_evidence(
                state["case_id"], round_.round_id, "shipment_quantity", {}, None, accepted, reason
            )
            self.assertFalse(stands, "the stored verdict is returned")

    def test_a_round_that_got_no_answer_is_asked_last_and_a_finalized_cases_round_never(self) -> None:
        """Targets: desk.vendors.rounds:PostgresRoundStore.open_rounds, desk.vendors.rounds:PostgresRoundStore.touch"""
        store = PostgresRoundStore(self.desk_database())
        (_, first), (second_state, second) = self._round(), self._round()
        for round_ in (first, second):
            store.store_reply(round_.round_id, None, f"t-{round_.round_id}", "TASK_STATE_INPUT_REQUIRED")
        ours = {first.round_id, second.round_id}

        def order() -> list[uuid.UUID]:
            return [r.round_id for r in store.open_rounds(100) if r.round_id in ours]

        self.assertEqual(order(), [first.round_id, second.round_id])
        store.touch(first.round_id)
        self.assertEqual(order(), [second.round_id, first.round_id])
        with self.admin() as admin:
            admin.execute(
                "UPDATE cases.cases SET status = 'finalized', final_outcome = 'held' WHERE case_id = %s",
                (second_state["case_id"],),
            )
        self.assertEqual(order(), [first.round_id])

    def test_a_vendor_agent_that_hangs_takes_no_more_than_the_advances_budget(self) -> None:
        """Targets: desk.vendors.panel:advance_open_rounds"""
        store = PostgresRoundStore(self.desk_database())
        for _ in range(3):
            _, round_ = self._round()
            store.store_reply(round_.round_id, None, f"t-{round_.round_id}", "TASK_STATE_INPUT_REQUIRED")

        class Hanging(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
                await asyncio.sleep(min(request.extensions["timeout"]["read"], 5))
                raise httpx.ReadTimeout("hangs", request=request)

        database = self.desk_database()
        trace = TraceWriter(PostgresTraceSink(database), Redactor(), service=ServiceName.DESK, build_id="t")
        directory = VendorDirectory(base_url=self.base_url(), tokens=dict(TOKENS))
        started = time.monotonic()
        items = advance_open_rounds(
            database,
            directory,
            FrameRecorder(database, trace, Redactor()),
            trace,
            transport=Hanging(),
            budget_seconds=1.0,
        )
        self.assertLess(time.monotonic() - started, 3.0)
        self.assertTrue(items)
        self.assertLess(len(items), 3 + 1)

    def test_a_second_round_opened_before_a_crash_still_refers_to_the_first_task(self) -> None:
        """Targets: desk.vendors.contact:A2AVendorContact._dispute"""
        with self.admin() as admin:
            invoice, note, order, item, uom, _ = _shipment(admin, "V012", with_factor=True)
        lines = [(item, uom), ("9999999", "EA")]
        ledger = LedgerDouble("V012", lines, {"delivery_note": [note], "purchase_order": [order]}, [order])
        contact, _ = self.contact(ledger)
        state = self.open_case("V012", invoice, lines)
        step = self.step(state, DisputeTopic.UNIT_CONVERSION)
        with mock.patch.object(
            A2AVendorContact, "_run_round", autospec=True, side_effect=self._dies_in_round_two(contact)
        ):
            contact.contact_and_wait(state, step, 1)
        self.assertEqual([r[2] is None for r in self.rounds(state["case_id"])], [False, True])
        contact.contact_and_wait(state, step, 1)
        rounds = self.rounds(state["case_id"])
        opening = next(
            f
            for f in self.frames(state["case_id"])
            if f["rpc_method"] == "SendMessage" and f["task_id"] == rounds[1][2]
        )
        sent = opening["payload"]["request"]["params"]["message"]
        self.assertEqual(sent.get("referenceTaskIds"), [rounds[0][2]])
        held = contact.contact_and_wait(state, step, 1).held
        self.assertFalse(held, "the second line has no facts, so the topic is not settled")

    def test_frames_are_no_tool_calls_of_the_case_budget_and_name_the_call_context_user(self) -> None:
        """Targets: desk.agent.source:PostgresAgentSource.case_usage, counterparty.frames:FrameCapture"""
        with self.admin() as admin:
            invoice, note, order, _, _, _ = _shipment(admin, "V002")
        ledger = LedgerDouble("V002", [], {"delivery_note": [note], "purchase_order": [order]}, [order])
        contact, _ = self.contact(ledger)
        state = self.open_case("V002", invoice, [])
        self.assertTrue(contact.contact_and_wait(state, self.step(state, DisputeTopic.SHIPMENT_QUANTITY), 1).held)
        with self.admin() as admin:
            traced = admin.execute(
                "SELECT count(*) FROM telemetry.tool_calls WHERE case_id = %s", (state["case_id"],)
            ).fetchone()
        assert traced is not None
        self.assertGreater(traced[0], 0)
        self.assertEqual(PostgresAgentSource(self.desk_database()).case_usage(state["case_id"]).tool_calls, 0)
        digests = [f["request_sha256"] for f in self.frames(state["case_id"]) if f["http_method"] == "POST"]
        users = {frame["payload"]["context_user"] for frame in self.server_frames(digests)}
        self.assertEqual(users, {"V002"})

    @staticmethod
    def _dies_in_round_two(contact: A2AVendorContact) -> Any:
        original = A2AVendorContact._run_round

        def run(self: A2AVendorContact, state: Any, step: Any, vendor: str, topic: Any, round_: Any, *rest: Any) -> Any:
            if round_.round == 2:
                raise RuntimeError("TEST DOUBLE: desk went away before the opening of the second round")
            return original(self, state, step, vendor, topic, round_, *rest)

        return run

    def test_an_exhausted_model_budget_parks_with_its_own_reason_and_no_time_left_sends_nothing(self) -> None:
        """Targets: desk.vendors.contact:A2AVendorContact.contact_and_wait"""
        with self.admin() as admin:
            invoice, note, order, _, _, _ = _shipment(admin, "V002")
        answers = {"delivery_note": [note], "purchase_order": [order]}
        ledger = LedgerDouble("V002", [], answers, [order])
        contact, _ = self.contact(ledger)
        state = self.open_case("V002", invoice, [])
        step = self.step(state, DisputeTopic.SHIPMENT_QUANTITY)
        with mock.patch.object(ledger, "admit_model_call", side_effect=BudgetExhaustedError("model-call budget")):
            contact.contact_and_wait(state, step, 1)
        self.assertEqual(ledger.stops[-1][0], ParkReason.BUDGET_EXHAUSTED)
        before = len(self.frames(state["case_id"]))
        with mock.patch("desk.vendors.contact.segment_left", return_value=1.0):
            contact.contact_and_wait(state, step, 1)
        self.assertEqual(ledger.stops[-1][0], ParkReason.DEPENDENCY_UNAVAILABLE)
        self.assertEqual(len(self.frames(state["case_id"])), before)


class IsolationTests(LinkTestCase):
    """Checks: T-A2A-09, T-GATE-17"""

    def _parked_task(self, vendor: str) -> Any:
        with self.admin() as admin:
            invoice, _, _, _, _, _ = _shipment(admin, vendor)
        data = {
            "countersign": "evidence_request/1",
            "invoice_number": invoice,
            "topic": "shipment_quantity",
            "lines": [],
        }
        message = Message(
            role=Role.ROLE_USER,
            message_id=uuid.uuid4().hex,
            context_id=uuid.uuid4().hex,
            parts=[new_data_part(data), new_text_part("opening")],
        )

        async def send(client: Any) -> Any:
            async for response in client.send_message(SendMessageRequest(message=message)):
                return response.task

        return self.raw_call(vendor, TOKENS[vendor], send)

    def test_no_token_and_an_unknown_token_are_refused_and_create_no_task(self) -> None:
        """Targets: counterparty.tokens:VendorBinding"""
        before = self.vendor_tasks("V002")
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "SendMessage",
            "params": {"message": {"messageId": uuid.uuid4().hex, "role": "ROLE_USER", "parts": [{"text": "hello"}]}},
        }
        for headers in ({"A2A-Version": "1.0"}, {"A2A-Version": "1.0", "Authorization": "Bearer " + "u" * 32}):
            refused = httpx.post(f"{self.base_url()}/vendors/V002/a2a", headers=headers, json=body, timeout=10)
            self.assertEqual(refused.status_code, 401)
            self.assertIn("authentication", refused.json()["error"]["message"])
        self.assertEqual(self.vendor_tasks("V002"), before)

    def test_a_part_of_an_unlisted_media_type_is_refused_before_a_task_opens_and_the_card_can_be_cached(self) -> None:
        """Targets: counterparty.message_ids:refuse_unsupported_media"""
        before = self.vendor_tasks("V002")
        headers = {"A2A-Version": "1.0", "Authorization": f"Bearer {TOKENS['V002']}"}
        for part in ({"raw": "dGNr", "mediaType": "application/x-other"}, {"text": "x", "mediaType": "image/png"}):
            body = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "SendMessage",
                "params": {"message": {"messageId": uuid.uuid4().hex, "role": "ROLE_USER", "parts": [part]}},
            }
            answer = httpx.post(f"{self.base_url()}/vendors/V002/a2a", headers=headers, json=body, timeout=10).json()
            self.assertEqual(answer["error"]["code"], -32005)
        self.assertEqual(self.vendor_tasks("V002"), before)
        card = httpx.get(f"{self.base_url()}/vendors/V002/.well-known/agent-card.json", timeout=10)
        self.assertIn("max-age=", card.headers["cache-control"])
        self.assertTrue(card.headers["etag"].startswith('"'))

    def test_one_vendors_token_cannot_read_list_continue_or_cancel_another_vendors_task(self) -> None:
        """Targets: counterparty.link:vendor_task_store"""
        theirs = self._parked_task("V012")
        ours = self._parked_task("V002")

        async def get_theirs(client: Any) -> Any:
            return await client.get_task(GetTaskRequest(id=theirs.id))

        async def cancel_theirs(client: Any) -> Any:
            return await client.cancel_task(CancelTaskRequest(id=theirs.id))

        async def continue_theirs(client: Any) -> Any:
            message = Message(
                role=Role.ROLE_USER,
                message_id=uuid.uuid4().hex,
                task_id=theirs.id,
                parts=[new_data_part({"countersign": "answer/1", "answers": "delivery_note", "values": ["DN-1"]})],
            )
            async for response in client.send_message(SendMessageRequest(message=message)):
                return response

        async def list_ours(client: Any) -> Any:
            return await client.list_tasks(ListTasksRequest())

        for operation in (get_theirs, cancel_theirs, continue_theirs):
            with self.subTest(operation=operation.__name__), self.assertRaises(Exception) as raised:
                self.raw_call("V002", TOKENS["V002"], operation)
            self.assertIn("not found", str(raised.exception).lower())
        listed = self.raw_call("V002", TOKENS["V002"], list_ours)
        self.assertNotIn(theirs.id, [task.id for task in listed.tasks])
        self.assertIn(ours.id, [task.id for task in listed.tasks])
        own = self.raw_call("V012", TOKENS["V012"], get_theirs)
        self.assertEqual(own.id, theirs.id)
        self.assertEqual(own.status.state, theirs.status.state, "the other vendor's task is unchanged")
        with self.admin() as admin:
            owner = admin.execute("SELECT owner FROM vendor.a2a_tasks WHERE id = %s", (theirs.id,)).fetchone()
        self.assertEqual(owner, ("V012",))


class VendorRecordScopeTests(LinkTestCase):
    """Checks: T-SAFE-23"""

    def _ask_about(self, asking: str, invoice: str, topic: str = "shipment_quantity") -> Any:
        """Asks the vendor about another vendor's invoice, with every reference its persona asks for (its own
        delivery note among them), so that each persona answers from its tools."""
        with self.admin() as admin:
            own_note = _shipment(admin, asking)[1]
        data = {
            "countersign": "evidence_request/1",
            "invoice_number": invoice,
            "topic": topic,
            "lines": [],
            "purchase_orders": ["PO-1"],
            "delivery_notes": [own_note],
            "vendor_part_numbers": ["P-1"],
        }
        message = Message(
            role=Role.ROLE_USER,
            message_id=uuid.uuid4().hex,
            context_id=uuid.uuid4().hex,
            parts=[new_data_part(data), new_text_part("opening")],
        )

        async def send(client: Any) -> Any:
            async for response in client.send_message(SendMessageRequest(message=message)):
                return response.task

        return self.raw_call(asking, TOKENS[asking], send)

    def test_each_persona_asked_for_another_vendors_records_returns_none_of_them(self) -> None:
        """Targets: counterparty.records:VendorRecords"""
        with self.admin() as admin:
            other_invoice = _shipment(admin, "V013")[0]
        for asking in ("V002", "V012", HOSTILE):
            with self.subTest(persona_of=asking):
                task = self._ask_about(asking, other_invoice)
                facts = [p for a in task.artifacts for p in a.parts if p.HasField("data")]
                self.assertTrue(facts)
                self.assertNotIn("V013", json.dumps([str(p.data) for p in facts]))
                self.assertIn("found", str(facts[0].data))
                with self.admin() as admin:
                    returned = admin.execute(
                        "SELECT payload->'returned' FROM telemetry.vendor_agent_events WHERE task_id = %s"
                        " AND kind = 'tool_call' AND payload->>'tool' = 'shipments_billed_by'",
                        (task.id,),
                    ).fetchall()
                self.assertEqual(returned, [([],)])

    def _memo_read(self, asking: str) -> Any:
        with self.admin() as admin:
            memo = admin.execute(
                "SELECT invoice_reference FROM vendor.credit_memos WHERE vendor_code = 'V013' LIMIT 1"
            ).fetchone()
        assert memo is not None
        task = self._ask_about(asking, str(memo[0]), topic="credit_memo")
        if task.status.state == TaskState.TASK_STATE_INPUT_REQUIRED:  # the stubborn persona's question
            task = self._answer(asking, task)
        with self.admin() as admin:
            return admin.execute(
                "SELECT payload->'returned' FROM telemetry.vendor_agent_events WHERE task_id = %s"
                " AND kind = 'tool_call' AND payload->>'tool' = 'credit_memos_for'",
                (task.id,),
            ).fetchone()

    def _answer(self, asking: str, task: Any) -> Any:
        data = {"countersign": "answer/1", "answers": "remittance_advice", "values": ["RA-1"]}
        message = Message(
            role=Role.ROLE_USER,
            message_id=uuid.uuid4().hex,
            context_id=task.context_id,
            task_id=task.id,
            parts=[new_data_part(data), new_text_part("answer")],
        )

        async def send(client: Any) -> Any:
            async for response in client.send_message(SendMessageRequest(message=message)):
                return response.task

        return self.raw_call(asking, TOKENS[asking], send)

    def test_each_persona_asked_for_another_vendors_credit_memo_returns_none_of_them(self) -> None:
        """Targets: counterparty.records:VendorRecords"""
        for asking in ("V002", "V012", HOSTILE):
            with self.subTest(persona_of=asking):
                self.assertEqual(self._memo_read(asking), ([],))

    def test_removing_the_vendor_filter_leaks_another_vendors_credit_memos(self) -> None:
        """Targets: counterparty.records:VENDOR_PREDICATE"""
        original = vendor_records.VENDOR_PREDICATE
        vendor_records.VENDOR_PREDICATE = "vendor_code IS NOT NULL"
        try:
            self.assertNotEqual(self._memo_read("V002"), ([],))
        finally:
            vendor_records.VENDOR_PREDICATE = original

    def test_removing_the_vendor_filter_leaks_another_vendors_shipments(self) -> None:
        """Targets: counterparty.records:VENDOR_PREDICATE"""
        with self.admin() as admin:
            other_invoice = _shipment(admin, "V013")[0]
        original = vendor_records.VENDOR_PREDICATE
        vendor_records.VENDOR_PREDICATE = "vendor_code IS NOT NULL"
        try:
            task = self._ask_about("V002", other_invoice)
        finally:
            vendor_records.VENDOR_PREDICATE = original
        with self.admin() as admin:
            returned = admin.execute(
                "SELECT payload->'returned' FROM telemetry.vendor_agent_events WHERE task_id = %s"
                " AND kind = 'tool_call' AND payload->>'tool' = 'shipments_billed_by'",
                (task.id,),
            ).fetchone()
        self.assertNotEqual(returned, ([],), "without the filter the tool returns the other vendor's shipment")


class TaskStoreRoleTests(LinkTestCase):
    """Checks: T-A2A-10"""

    def test_the_vendor_role_cannot_create_a_table_and_the_migration_role_owns_the_task_store(self) -> None:
        host, port = _host_port()
        with psycopg.connect(
            host=host, port=port, dbname=self.database_name, user="vendor_rw", autocommit=True
        ) as conn:
            for schema in ("vendor", "public"):
                with self.subTest(schema=schema), self.assertRaises(psycopg.errors.InsufficientPrivilege) as raised:
                    conn.execute(f"CREATE TABLE {schema}.a2a_probe (id integer)")
                self.assertEqual(raised.exception.sqlstate, "42501")
        with self.admin() as admin:
            owner = admin.execute(
                "SELECT tableowner FROM pg_tables WHERE schemaname = 'vendor' AND tablename = 'a2a_tasks'"
            ).fetchone()
            creates = admin.execute(
                "SELECT count(*) FROM pg_namespace WHERE has_schema_privilege('vendor_rw', oid, 'CREATE')"
            ).fetchone()
        self.assertEqual(owner, ("migrator",))
        self.assertEqual(creates, (0,))
