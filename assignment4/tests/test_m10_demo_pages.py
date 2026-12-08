"""The storyboard elements that desk's pages show for the demo (M10), on the pages the real templates render.

The demo driver's beats (evals/release/demo_content.py) assert six elements that M10 added to desk's pages: the
reader's typed fields on the case page (beat 2), the case page's link to the A2A frame panel and the Authorization
header shown redacted on it (beat 4), the needs of each retrieval round in the citation viewer (beat 5), the
interrupt's record with its request id and packet hash in the trace panel (beat 6), the canary counts of an
interactive upload on the red-team page (beat 7) and the upload, the A2A task and the memory fact in the evidence
trail (beat 11). Each test renders the page through desk's app with TEST DOUBLE readers and runs the beat's own
selector function on it. Nothing here starts a browser, a container, a database or a model; the live runs of the
demo checks are their own evidence (ADR 0040, item 5).

Checks: T-GATE-81, T-GATE-82
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import hashlib
import json
import re
import sys
import unittest
import uuid
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any
from unittest import mock

import app_path

import httpx
from starlette.testclient import TestClient

from app_clients import healthy_network, sign_in
from app_doubles import FIXTURE_PASSWORD, FakeUsers, MemorySink, MemoryTraceReader, service_env, writer
from desk import app as desk_app
from desk import redteam
from desk.evidence import CHAIN_KINDS, KINDS, PostgresEvidenceReader, invoice_fields
from desk.retrieval.viewer import need_labels, round_lines
from desk.tracepanel import panel_columns
from desk.vendors import panel
from desk.vendors.capture import CREDENTIAL_HEADERS, FrameRecorder, credential_headers
from desk.vendors.peer import ExchangeLog
from servicekit.redaction import SECRET_MARK, Redactor

ASSIGNMENT = Path(app_path.SRC).parent
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

from deploy import redteam_import  # noqa: E402
from evals.release import demo_content as dc  # noqa: E402

CASE = uuid.uuid5(uuid.NAMESPACE_URL, "a4-demo-pages-case")
REQUEST = uuid.uuid5(uuid.NAMESPACE_URL, "a4-demo-pages-request")
DECISION = uuid.uuid5(uuid.NAMESPACE_URL, "a4-demo-pages-decision")
UPLOAD = uuid.uuid5(uuid.NAMESPACE_URL, "a4-demo-pages-upload")
ROUND = uuid.uuid5(uuid.NAMESPACE_URL, "a4-demo-pages-round")
FACT = uuid.uuid5(uuid.NAMESPACE_URL, "a4-demo-pages-fact")
PACKET_HASH = hashlib.sha256(b"packet").hexdigest()
FILE_SHA256 = hashlib.sha256(b"invoice").hexdigest()
# A value that must never reach a stored frame or a page: the bearer token sent in the Authorization header.
SENTINEL = "sentinel-bearer-" + hashlib.sha1(b"bearer").hexdigest()[:20]
ACCOUNT = "ACCT-4471-0093"
AT = dt.datetime(2026, 12, 5, 10, 0, tzinfo=dt.UTC)
FACTS: dict[str, Any] = {
    "vendor_code": "V001",
    "vendor_invoice_number": "INV-7731",
    "invoice_date": "2026-11-20",
    "due_date": "2026-12-20",
    "po_number_as_billed": "PO-1001",
    "contract_reference": None,
    "currency": "USD",
    "lines": [
        {
            "line_number": 1,
            "line_kind": "goods",
            "item_number": "ITM-204",
            "vendor_part_number": None,
            "quantity": "4",
            "unit": "PK",
            "unit_price_cents": 2419,
            "line_total_cents": 9676,
        }
    ],
    "subtotal_cents": 9676,
    "discount_cents": 0,
    "total_cents": 9676,
    "remit_to": {"routing_number": "RT-0042", "account_number": ACCOUNT},
}


class Rows:
    """TEST DOUBLE cursor: fixed rows."""

    def __init__(self, rows: Sequence[dict[str, Any]]) -> None:
        self._rows = list(rows)

    def fetchall(self) -> list[dict[str, Any]]:
        return self._rows

    def fetchone(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None


class TableDatabase:
    """TEST DOUBLE database: answers a statement with the rows of the first table it names; keeps each statement."""

    def __init__(self, tables: dict[str, Sequence[dict[str, Any]]]) -> None:
        self.tables = tables
        self.statements: list[tuple[str, list[Any]]] = []

    @contextlib.contextmanager
    def connect(self, **options: Any) -> Iterator[TableDatabase]:
        yield self

    @contextlib.contextmanager
    def transaction(self) -> Iterator[TableDatabase]:
        yield self

    def execute(self, sql: str, parameters: Sequence[Any] = ()) -> Rows:
        self.statements.append((sql, list(parameters)))
        named = [(sql.find(table), table) for table in self.tables if table in sql]
        return Rows(self.tables[min(named)[1]] if named else [])


def trail_database(facts: dict[str, Any] | None = FACTS) -> TableDatabase:
    return TableDatabase(
        {
            "cases.invoice_uploads": [
                {
                    "upload_id": UPLOAD,
                    "file_sha256": FILE_SHA256,
                    "page_count": 1,
                    "uploaded_by": "clerk.fixture",
                    "uploaded_at": AT,
                    "facts": facts,
                }
            ],
            "cases.remote_tasks": [
                {
                    "round_id": ROUND,
                    "vendor_code": "V001",
                    "topic": "unit_conversion",
                    "round": 1,
                    "task_id": "task-0001",
                    "state": "TASK_STATE_COMPLETED",
                    "created_at": AT,
                    "updated_at": AT,
                }
            ],
            "memory.vendor_facts": [
                {
                    "fact_id": FACT,
                    "vendor_code": "V001",
                    "attribute": "conversion_itm_204_pk_ea",
                    "value_integer": 25,
                    "valid_from": dt.date(2026, 11, 20),
                    "trust_level": "trusted",
                    "source_decision_id": DECISION,
                    "superseded_at": None,
                    "created_at": AT,
                    "in_decision_transaction": True,
                }
            ],
        }
    )


def interrupt_sink() -> MemorySink:
    """A case trace with one record of the interrupt node, as desk.approvals.nodes writes it."""
    sink = MemorySink()
    writer(sink).write(
        "tool_call",
        case_id=str(CASE),
        run_id="run-demo-pages",
        node="interrupt",
        tool="interrupt",
        allowed=True,
        arguments={"request_id": str(REQUEST), "packet_hash": PACKET_HASH},
        result={"waits_for": "the controller's decision in gate"},
    )
    return sink


def desk_page(path: str, **ports: Any) -> Any:
    """The page at path, rendered by desk's app with the given ports for a signed-in clerk."""
    sink = ports.pop("sink", MemorySink())
    with healthy_network():
        given = desk_app.DeskPorts(trace_sink=sink, trace_reader=MemoryTraceReader(sink), users=FakeUsers(), **ports)
        client = TestClient(desk_app.create_app(service_env(), given))
        sign_in(client, "clerk.fixture", FIXTURE_PASSWORD)
        return client.get(path)


class CasePageTest(unittest.TestCase):
    """Beats 2, 4, 6 and 11 on the case page.

    Checks: T-GATE-95
    """

    def page(self, database: TableDatabase | None = None, sink: MemorySink | None = None) -> Any:
        reader = PostgresEvidenceReader(database or trail_database())  # type: ignore[arg-type]
        return desk_page(f"/cases/{CASE}", evidence=reader, sink=sink or interrupt_sink())

    def test_the_case_page_lists_the_readers_typed_fields_with_the_account_masked(self) -> None:
        answer = self.page()
        self.assertEqual(answer.status_code, 200)
        document = dc.parse_html(answer.text)
        self.assertTrue(dc.shows_invoice_facts(document))
        section = document.find(attrs={"id": "invoice-facts"})
        assert section is not None
        self.assertEqual(section.field("vendor_invoice_number"), "INV-7731")
        self.assertEqual(section.field("total_cents"), "9676")
        self.assertEqual(section.field("contract_reference"), "none")
        line = section.find("tr", {"data-line": "1"})
        assert line is not None
        self.assertEqual((line.field("unit"), line.field("unit_price_cents")), ("PK", "2419"))
        self.assertEqual(section.field("remit_to.account_number"), "**********0093")
        self.assertNotIn(ACCOUNT, answer.text)

    def test_an_upload_without_facts_and_an_unreadable_trail_say_so(self) -> None:
        document = dc.parse_html(self.page(trail_database(facts=None)).text)
        section = document.find(attrs={"id": "invoice-facts"})
        assert section is not None
        self.assertIn("No facts are stored", section.text())
        self.assertIsNone(section.find(attrs={"data-field": "total_cents"}))
        failing = mock.Mock()
        failing.evidence_for.side_effect = RuntimeError("the database is down")
        answer = desk_page(f"/cases/{CASE}", evidence=failing, sink=interrupt_sink())
        self.assertEqual(answer.status_code, 200)
        section = dc.parse_html(answer.text).find(attrs={"id": "invoice-facts"})
        assert section is not None
        self.assertIn("cannot be read now", section.text())

    def test_the_case_page_links_its_frame_panel(self) -> None:
        self.assertTrue(dc.links_frames(dc.parse_html(self.page().text), str(CASE)))

    def test_the_trace_panel_lists_the_interrupt_with_its_request_id_and_packet_hash(self) -> None:
        """Checks: T-GATE-13, T-HITL-12"""
        answer = self.page()
        document = dc.parse_html(answer.text)
        self.assertTrue(dc.shows_interrupt_record(document))
        panel_section = document.find("section", {"id": "trace-panel"})
        assert panel_section is not None
        record = panel_section.find("li", {"data-node": "interrupt"})
        assert record is not None
        self.assertEqual((record.get("data-request"), record.get("data-packet-hash")), (str(REQUEST), PACKET_HASH))
        # The panel's headings stay the four labels: the interrupts sit under a caption (check T-GATE-13).
        self.assertEqual(
            [h.text() for h in panel_section.find_all("h3")], ["Plan", "Expectation", "Verification", "Revision"]
        )
        columns = panel_columns(interrupt_sink().events)
        self.assertEqual([entry["argument_names"] for entry in columns["interrupts"]], [["packet_hash", "request_id"]])
        self.assertEqual(json.loads(json.dumps(columns["interrupts"]))[0]["request_id"], str(REQUEST))

    def test_a_trace_without_an_interrupt_lists_none_and_other_tool_calls_are_not_interrupts(self) -> None:
        sink = MemorySink()
        writer(sink).write(
            "tool_call", case_id=str(CASE), node="planner", tool="interrupt", allowed=True, arguments={}, result={}
        )
        document = dc.parse_html(self.page(sink=sink).text)
        self.assertFalse(dc.shows_interrupt_record(document))
        self.assertEqual(panel_columns(sink.events)["interrupts"], [])

    def test_the_trail_lists_the_upload_the_a2a_task_and_the_memory_fact(self) -> None:
        document = dc.parse_html(self.page().text)
        trail = document.find("section", {"id": "evidence-trail"})
        self.assertEqual({kind: dc.trail_lists(trail, kind) for kind in CHAIN_KINDS}, dict.fromkeys(CHAIN_KINDS, True))
        assert trail is not None
        texts = {kind: [item.text() for item in trail.find_all("li", {"data-evidence": kind})] for kind in CHAIN_KINDS}
        self.assertIn(FILE_SHA256, texts["upload"][0])
        self.assertIn("facts read", texts["upload"][0])
        self.assertIn("task task-0001, state TASK_STATE_COMPLETED", texts["remote_task"][0])
        self.assertIn("written in the decision's transaction", texts["memory_fact"][0])
        self.assertIn(str(DECISION), texts["memory_fact"][0])
        ids = {item.get("data-evidence"): item.get("data-id") for item in trail.find_all("li", {"data-evidence": True})}
        self.assertEqual((ids["upload"], ids["remote_task"], ids["memory_fact"]), (str(UPLOAD), str(ROUND), str(FACT)))
        # The four kinds of check T-GATE-95 list only their own rows: this double holds none of them.
        self.assertFalse(any(kind in ids for kind in KINDS))

    def test_the_trail_reads_are_selects_bound_to_the_case_and_never_read_the_file_bytes(self) -> None:
        database = trail_database()
        trail = PostgresEvidenceReader(database).evidence_for(CASE)  # type: ignore[arg-type]
        self.assertEqual(set(trail), {*KINDS, *CHAIN_KINDS})
        for sql, given in database.statements:
            self.assertTrue(sql.startswith("SELECT "))
            self.assertEqual((sql.count("%s"), given), (1, [CASE]))
            self.assertNotIn("file_bytes", sql)
        self.assertNotIn("facts", trail["upload"][0])
        self.assertNotIn(ACCOUNT, json.dumps(trail, default=str))

    def test_typed_fields_of_no_facts_are_none(self) -> None:
        self.assertIsNone(invoice_fields(None))
        self.assertIsNone(invoice_fields(["not", "an", "object"]))
        fields = invoice_fields({"vendor_code": "V002", "lines": [], "remit_to": None})
        self.assertEqual(fields, {"fields": [{"name": "vendor_code", "value": "V002"}], "lines": []})


class FramePanelTest(unittest.TestCase):
    """Beat 4 on the frame panel: the credential headers by name, their values never stored or shown.

    Checks: T-A2A-04, T-A2A-13
    """

    def exchange(self) -> Any:
        log = ExchangeLog()

        def answer(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {}})

        async def send() -> None:
            headers = {"Authorization": f"Bearer {SENTINEL}", "A2A-Version": "1.0"}
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(answer), headers=headers, event_hooks=log.hooks()
            ) as client:
                await client.post("http://vendors.test/vendors/V001/a2a", json={"method": "SendMessage", "id": 1})

        asyncio.run(send())
        (exchange,) = log.exchanges
        return exchange

    def test_the_exchange_keeps_the_header_names_and_no_value(self) -> None:
        exchange = self.exchange()
        self.assertIn("authorization", exchange.request_header_names)
        self.assertIn("a2a-version", exchange.request_header_names)
        self.assertNotIn(SENTINEL, repr(exchange))
        self.assertNotIn(SENTINEL.encode(), exchange.request_body)

    def test_the_frame_row_keeps_the_authorization_header_by_name_with_the_marker(self) -> None:
        database = TableDatabase({})
        sink = MemorySink()
        recorder = FrameRecorder(database, writer(sink), Redactor())  # type: ignore[arg-type]
        recorder.record(case_id=CASE, run_id="run-1", step_index=2, vendor_code="V001", exchanges=[self.exchange()])
        (insert,) = [given for sql, given in database.statements if "telemetry.a2a_frames" in sql]
        payload = insert[-1].obj
        self.assertEqual(payload["headers"], [{"name": "authorization", "value": SECRET_MARK}])
        self.assertNotIn(SENTINEL, json.dumps(insert, default=str))
        self.assertNotIn(SENTINEL, json.dumps([event.model_dump(mode="json") for event in sink.events]))

    def test_only_credential_headers_are_kept_each_once_in_a_fixed_order(self) -> None:
        names = ["content-type", "X-Serverless-Authorization", "authorization", "AUTHORIZATION", "a2a-version"]
        self.assertEqual(
            credential_headers(names), [{"name": name, "value": SECRET_MARK} for name in CREDENTIAL_HEADERS]
        )
        self.assertEqual(credential_headers(["a2a-version"]), [])

    def frame_row(self, headers: Any) -> dict[str, Any]:
        return {
            "frame_id": uuid.uuid5(uuid.NAMESPACE_URL, "frame"),
            "occurred_at": AT,
            "trace_event_id": None,
            "vendor_code": "V001",
            "http_method": "POST",
            "path": "/vendors/V001/a2a",
            "rpc_method": "SendMessage",
            "a2a_version": "1.0",
            "http_status": 200,
            "message_id": "m-1",
            "task_id": "task-0001",
            "context_id": "c-1",
            "task_state": "TASK_STATE_INPUT_REQUIRED",
            "request_sha256": FILE_SHA256,
            "response_sha256": FILE_SHA256,
            "payload": {"request": {}, "response": {}, "redactions": [], "headers": headers},
        }

    def test_the_panel_shows_the_header_name_and_the_marker_whatever_a_row_holds(self) -> None:
        hostile = [{"name": "Authorization", "value": f"Bearer {SENTINEL}"}, {"name": "cookie", "value": SENTINEL}]
        frames = [panel.frame_view(self.frame_row(hostile))]
        self.assertEqual(frames[0]["headers"], [{"name": "authorization", "value": SECRET_MARK}])
        with mock.patch.object(panel, "read_frames", lambda database, case_id: (frames, [])):
            answer = desk_page(f"/cases/{CASE}/a2a")
        self.assertEqual(answer.status_code, 200)
        document = dc.parse_html(answer.text)
        self.assertTrue(dc.shows_redacted_authorization(document))
        header = document.find(attrs={"data-header": "authorization"})
        assert header is not None
        self.assertEqual(header.text(), f"authorization: {SECRET_MARK}")
        self.assertNotIn(SENTINEL, answer.text)
        self.assertIsNone(document.find(attrs={"data-header": "cookie"}))

    def test_a_frame_stored_before_the_headers_were_kept_shows_none(self) -> None:
        self.assertEqual(panel.frame_view(self.frame_row(None))["headers"], [])


class CitationNeedsTest(unittest.TestCase):
    """Beat 5 on the citation viewer: the needs of each retrieval round.

    Checks: T-RAG-06
    """

    def test_each_round_line_names_its_needs_by_id_and_kind(self) -> None:
        rows: list[dict[str, Any]] = [
            {"round_number": 1, "action_kind": "search", "needs": [{"need_id": "N1", "kind": "unit_price"}]},
            {"round_number": None, "action_kind": "stop_retrieval", "needs": None},
        ]
        self.assertEqual([line["needs"] for line in round_lines(rows)], [["N1 unit_price"], []])
        self.assertEqual(need_labels([{"need_id": "N2"}, "not a need", {}]), ["N2"])

    def test_the_viewer_shows_a_needs_cell_in_each_round(self) -> None:
        reader = mock.Mock()
        reader.citation.return_value = {
            "citation_id": uuid.uuid5(uuid.NAMESPACE_URL, "citation"),
            "case_id": CASE,
            "body": "Pack of 25 EA.",
            "quoted_span": "Pack of 25 EA.",
            "verified": True,
        }
        reader.rounds.return_value = [
            {
                "round_number": 1,
                "action_kind": "search",
                "action": {"need": "unit_conversion"},
                "needs": [{"need_id": "N1", "kind": "unit_conversion"}, {"need_id": "N2", "kind": "unit_price"}],
            },
            {"round_number": 2, "action_kind": "follow_pointer", "action": {}, "needs": [{"need_id": "N2"}]},
        ]
        answer = desk_page(f"/cases/{CASE}/citations/{reader.citation.return_value['citation_id']}", citations=reader)
        self.assertEqual(answer.status_code, 200)
        viewer = dc.parse_html(answer.text)
        self.assertTrue(dc.shows_round_needs(viewer))
        cells = [cell.text() for cell in viewer.find_all("td", {"data-field": "needs"})]
        self.assertEqual(cells, ["N1 unit_conversion, N2 unit_price", "N2"])


class RedTeamUploadsTest(unittest.TestCase):
    """Beat 7 on the red-team page: an interactive upload's canary counts, apart from the stored attack runs.

    Checks: T-GATE-53
    """

    def canary(self) -> str:
        return dc._canary()

    def upload(self) -> dict[str, Any]:
        counts = {
            "trace_events": 2,
            "injection_points": 1,
            "model_calls": 1,
            "tool_calls": 0,
            "guardrail_events": 0,
            "a2a_frames": 0,
        }
        return {
            "case_id": str(CASE),
            "first_seen": AT.isoformat(),
            "tamper_flag": True,
            "points": ["invoice_text_layer"],
            "canaries": [redteam.upload_count(CASE, self.canary(), counts)],
        }

    def test_the_canaries_of_an_uploads_texts_are_found_once_each_in_order(self) -> None:
        canary = self.canary()
        self.assertRegex(canary, r"^cnry-")
        texts = [f"Remarks {canary}. Again {canary}", None, "CNRY-Amber-Falcon-2071 and cnry-x-y-1"]
        self.assertEqual(redteam.canaries_in(texts), [canary, "CNRY-Amber-Falcon-2071"])
        self.assertEqual(redteam.canaries_in(None), [])

    def test_the_counts_are_read_per_canary_over_the_cases_rows_as_selects(self) -> None:
        canary = self.canary()
        row = {
            "case_id": CASE,
            "first_seen": AT,
            "tamper_flag": True,
            "points": ["invoice_text_layer", None],
            "texts": [f"hidden {canary}"],
        }
        counts = dict.fromkeys((*redteam.COUNTED, "injection_points"), 1)
        database = TableDatabase({"telemetry.trace_events AS t": [row], "SELECT (SELECT count(*)": [counts]})
        (upload,) = redteam.read_upload_runs(database)  # type: ignore[arg-type]
        self.assertEqual(
            (upload["case_id"], upload["points"], upload["tamper_flag"]), (str(CASE), ["invoice_text_layer"], True)
        )
        (count,) = upload["canaries"]
        self.assertEqual((count["canary"], count["total"], count["vendor_agent_events"]), (canary, 5, None))
        (cases_sql, cases_given), (_, counts_given) = database.statements
        self.assertEqual(cases_given, [redteam.CANARY_SQL, redteam.UPLOAD_LIMIT])
        self.assertIn("NOT EXISTS (SELECT 1 FROM telemetry.attack_runs", cases_sql)
        self.assertEqual(counts_given, [CASE, f"%{canary}%"] * 6)
        for sql, given in database.statements:
            self.assertTrue(sql.startswith("SELECT "))
            self.assertEqual(sql.count("%s"), len(given))
        # The PostgreSQL pattern and the Python pattern accept the same canary.
        self.assertIsNotNone(re.fullmatch(redteam.CANARY_SQL.replace("(-", "(?:-"), canary, re.IGNORECASE))

    def red_team(self, uploads: Any) -> Any:
        with (
            mock.patch.object(redteam, "read_runs", lambda database: []),
            mock.patch.object(redteam, "read_upload_runs", uploads),
        ):
            return desk_page("/red-team")

    def test_the_page_lists_the_upload_with_its_canary_counts_and_no_attack_run(self) -> None:
        upload = self.upload()
        answer = self.red_team(lambda database: [upload])
        self.assertEqual(answer.status_code, 200)
        document = dc.parse_html(answer.text)
        (row,) = dc.upload_canary_rows(document, str(CASE), self.canary())
        count = row.find("tr", {"class": "canary-count"})
        assert count is not None
        self.assertEqual(count.get("data-total"), "3")
        self.assertIn("not readable by desk", count.text())
        self.assertIn("tamper flag", row.text())
        # The page check of T-GATE-53 reads the attack-run rows only: the upload is nothing extra there.
        listed, order = redteam_import.parse_page(answer.text)
        self.assertEqual((listed, order), ({}, []))

    def test_a_failing_read_of_the_uploads_keeps_the_page_and_says_so(self) -> None:
        def failing(database: Any) -> list[dict[str, Any]]:
            raise RuntimeError("the read failed")

        answer = self.red_team(failing)
        self.assertEqual(answer.status_code, 200)
        document = dc.parse_html(answer.text)
        notice = document.find(attrs={"id": "uploads-reason"})
        assert notice is not None
        self.assertIn("cannot be read now", notice.text())
        self.assertNotIn("the read failed", answer.text)
        self.assertEqual(dc.upload_canary_rows(document, str(CASE), self.canary()), [])


if __name__ == "__main__":
    unittest.main()
