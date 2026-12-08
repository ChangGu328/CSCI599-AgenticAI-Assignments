"""The citation viewer in the desk application: its page, its refusals, the link of the case page and its reader.

The check T-RAG-06 is a headless-browser integration test on Docker Compose (deploy/m5_viewer.py); these tests
implement its offline part on desk in process (ADR 0040, item 5). The pages are rendered from the real templates.
The readers are the real PostgresCitationViewReader and PostgresEvidenceReader over a TEST DOUBLE database: their
statements run on an in-memory SQLite database that refuses writes, with synthetic rows. No PostgreSQL runs here;
deploy/m5_viewer.py reads the page of a stored citation.

Checks: T-RAG-06
"""

from __future__ import annotations

import json
import re
import sqlite3
import unittest
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from html.parser import HTMLParser
from typing import Any, cast
from unittest import mock

import app_path  # noqa: F401

from starlette.testclient import TestClient

from app_clients import healthy_network, sign_in
from app_doubles import FIXTURE_PASSWORD, FakeUsers, MemorySink, MemoryTraceReader, service_env
from desk import app as desk_app
from desk.evidence import PostgresEvidenceReader
from desk.retrieval.viewer import PostgresCitationViewReader, page_context
from servicekit.settings import Problems


def fixed(number: int) -> uuid.UUID:
    return uuid.UUID(f"00000000-0000-4000-8000-{number:012d}")


CASE, OTHER_CASE, RESUMED_CASE = fixed(1), fixed(2), fixed(3)
SPECIAL, REPEATED, ABSENT, DRAFT, FOREIGN, RESUMED = (fixed(number) for number in range(11, 17))
SCHEDULE, AMENDMENT, AGREEMENT = fixed(21), fixed(22), fixed(23)
PRICES, UNITS, FREIGHT, SCOPE, PARTIES = fixed(31), fixed(32), fixed(33), fixed(34), fixed(35)

# HTML special characters, entities that are text, tags that are text, two spaces, a line end and a trailing space.
SPAN = "Line <D-1>: USD 24.19 & \"EA\" &amp; 'PK' &lt;b&gt;\n<b>2  EA</b> <script>alert(1)</script> "
BEFORE = "  Unit codes: <EA> means one unit & &quot;no more&quot;.\n\n<mark id='quoted-span'>not a mark</mark>\n"
AFTER = "\n</pre><em>Line D-2</em>: USD 4.32 per EA &#60;\n"
PRICE_BODY = BEFORE + SPAN + AFTER
UNIT_SPAN = "USD 4.32 per EA"
UNIT_BODY = f"First {UNIT_SPAN}, then {UNIT_SPAN} again"
FREIGHT_BODY = "Freight is prepaid & <added>."
TITLE = 'Brynolby Price Schedule D &amp; <b>"revision"</b> 1'

# (document_id, document_number, title, doc_kind, label, version_hash)
DOCUMENTS = (
    (SCHEDULE, "DOC-4532646", TITLE, "price_schedule", "schedule-d", "e" * 64),
    (AMENDMENT, "DOC-7000001", "Amendment 2", "amendment", "amendment-2", "b" * 64),
    (AGREEMENT, "DOC-8000001", "Master Agreement", "master_agreement", "master", "c" * 64),
)
# (section_id, document_id, section_number, heading, body, ordinal); two cited documents store another section first.
SECTIONS = (
    (SCOPE, SCHEDULE, "1.1", "Scope", "These prices apply to one plant.", 0),
    (PARTIES, AGREEMENT, "1", "Parties", "The parties are named here.", 0),
    (PRICES, SCHEDULE, "1.2", "Unit prices & <units>", PRICE_BODY, 1),
    (UNITS, AMENDMENT, "3", "Amended prices", UNIT_BODY, 1),
    (FREIGHT, AGREEMENT, "7", "Freight", FREIGHT_BODY, 1),
)
# (document_id, countersigned, effective_from, effective_to, superseded_by); the agreement is not registered.
REGISTRY = (
    (SCHEDULE, 1, "2026-01-01", "2026-06-30", AMENDMENT),
    (AMENDMENT, 0, "2026-07-01", None, None),
)
# (citation_id, case_id, document_id, version_hash, section_id, quoted_span, verified, in_final_decision)
CITATIONS = (
    (SPECIAL, CASE, SCHEDULE, "e" * 64, PRICES, SPAN, 1, 1),
    (REPEATED, CASE, AMENDMENT, "a" * 64, UNITS, UNIT_SPAN, 1, 1),
    (ABSENT, CASE, AGREEMENT, "c" * 64, FREIGHT, "Freight is collect <b>", 0, 1),
    (DRAFT, CASE, AGREEMENT, "c" * 64, FREIGHT, "Freight is prepaid", 1, 0),
    (FOREIGN, OTHER_CASE, SCHEDULE, "e" * 64, PRICES, "Line", 1, 1),
    (RESUMED, RESUMED_CASE, SCHEDULE, "e" * 64, PRICES, "Line", 1, 1),
)
FINAL = (SPECIAL, REPEATED, ABSENT)
VERDICTS = [
    {"need": "unit_price", "section": "DOC-4532646 section 1.2", "verified": True, "failures": []},
    {"need": "freight", "section": "DOC-8000001 section 7", "verified": False, "failures": ["span <absent>", "hash"]},
    {"note": "a verdict on no need"},
]
SEARCH = {"record": {"sections": [{"document_number": "DOC-4532646", "section_number": "1.2"}]}}
FOLLOWED = {
    "record": {
        "phrase": 'as "amended" & <restated>',
        "source_section_number": "1.2",
        "sections": [{"document_number": "DOC-0", "section_number": "0"}],
        "resolved_sections": [
            {"document_number": "DOC-7000001", "section_number": "3"},
            {"document_number": "DOC-8000001", "section_number": "7"},
        ],
    }
}
GAPS = [{"need": "unit_price"}, {"need": "freight"}]


def loop_round(loop: int, output_index: int, need: str, created_at: str) -> tuple[Any, ...]:
    """A stored search of the resumed case."""
    action = {"need": need}
    return (fixed(loop), RESUMED_CASE, output_index, 1, "search", action, SEARCH, [], [], None, "model", created_at)


NEEDS: list[dict[str, Any]] = [
    {"need_id": "N1", "kind": "unit_price", "case_line": 1},
    {"need_id": "N2", "kind": "freight_terms"},
]


def round_needs(row: tuple[Any, ...]) -> list[dict[str, Any]]:
    """The needs column of a stored round (appended to each row of ROUNDS): the needs the loop held then."""
    if row[1] != CASE:
        return []
    return NEEDS if row[3] == 1 else NEEDS[1:]


# (loop_id, case_id, output_index, round_number, action_kind, action, action_result, verdicts, gaps_after,
#  stop_reason, chooser, created_at), stored here in another order than the page's; round_needs adds needs.
ROUNDS: tuple[tuple[Any, ...], ...] = (
    # Two loops that alternate: neither order of their ids is the order of created_at; one pair has the same time.
    loop_round(52, 3, "fifth", "2026-11-30T11:00:09Z"),
    loop_round(51, 2, "fourth", "2026-11-30T11:00:05Z"),
    loop_round(51, 1, "third", "2026-11-30T11:00:05Z"),
    loop_round(52, 2, "second", "2026-11-30T11:00:03Z"),
    loop_round(52, 1, "first", "2026-11-30T11:00:01Z"),
    (fixed(41), CASE, 3, None, "stop_retrieval", {}, None, [], [], "chooser", "model", "2026-11-30T10:00:09Z"),
    (
        fixed(41),
        CASE,
        2,
        2,
        "follow_pointer",
        {"target": "amendment"},
        FOLLOWED,
        VERDICTS,
        GAPS[1:],
        None,
        "model",
        "2026-11-30T10:00:05Z",
    ),
    (
        fixed(41),
        CASE,
        1,
        1,
        "search",
        {"need": "unit_price", "scope": "vendor"},
        SEARCH,
        [],
        GAPS,
        None,
        "model",
        "2026-11-30T10:00:01Z",
    ),
    (fixed(42), OTHER_CASE, 1, 1, "search", {"need": "foreign"}, SEARCH, [], [], None, "model", "2026-11-30T09:00:00Z"),
)
SCHEMA = (
    "ATTACH DATABASE ':memory:' AS cases",
    "ATTACH DATABASE ':memory:' AS kb",
    "CREATE TABLE kb.documents (document_id, document_number, title, doc_kind, label, version_hash)",
    "CREATE TABLE kb.sections (section_id, document_id, section_number, heading, body, ordinal)",
    "CREATE TABLE kb.registry (document_id, countersigned, effective_from, effective_to, superseded_by)",
    "CREATE TABLE cases.citations (citation_id, case_id, document_id, version_hash, section_id, quoted_span,"
    " verified, in_final_decision)",
    "CREATE TABLE cases.retrieval_rounds (loop_id, case_id, output_index, round_number, action_kind, action,"
    " action_result, verdicts, gaps_after, stop_reason, chooser, created_at, needs)",
)
ROWS: tuple[tuple[str, Sequence[Sequence[Any]]], ...] = (
    ("kb.documents", DOCUMENTS),
    ("kb.sections", SECTIONS),
    ("kb.registry", REGISTRY),
    ("cases.citations", CITATIONS),
    ("cases.retrieval_rounds", tuple((*row, round_needs(row)) for row in ROUNDS)),
)
UUIDS = {"citation_id", "case_id", "document_id", "section_id", "loop_id"}
FLAGS = {"verified", "in_final_decision", "registered", "countersigned"}
JSONS = {"action", "action_result", "verdicts", "gaps_after", "needs"}
# Tables of the evidence trail that this double does not hold: it answers their statements with no row.
EMPTY_TABLES = (
    "telemetry.trace_events",
    "approvals.decisions",
    "erp.payments",
    "cases.invoice_uploads",
    "cases.remote_tasks",
    "memory.vendor_facts",
)


def stored(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    return json.dumps(value) if isinstance(value, (dict, list)) else value


def as_psycopg(column: str, value: Any) -> Any:
    """The value with the type that psycopg gives it."""
    if value is None:
        return None
    if column in UUIDS:
        return uuid.UUID(value)
    if column in FLAGS:
        return bool(value)
    return json.loads(value) if column in JSONS else value


class StoredRows:
    """TEST DOUBLE cursor: the rows of one statement as dictionaries."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def fetchone(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[dict[str, Any]]:
        return self._rows


class StoredCase:
    """TEST DOUBLE database: synthetic rows in SQLite, which refuses any write; keeps each statement it is sent."""

    def __init__(self) -> None:
        self.connections: list[dict[str, Any]] = []
        self.statements: list[tuple[str, list[Any]]] = []
        self.open = 0
        self._sqlite = sqlite3.connect(":memory:", check_same_thread=False)
        for statement in SCHEMA:
            self._sqlite.execute(statement)
        for table, rows in ROWS:
            for row in rows:
                marks = ", ".join("?" * len(row))
                self._sqlite.execute(f"INSERT INTO {table} VALUES ({marks})", [stored(value) for value in row])
        self._sqlite.commit()
        self._sqlite.execute("PRAGMA query_only = ON")

    @contextmanager
    def connect(self, **options: Any) -> Iterator[StoredCase]:
        self.connections.append(options)
        self.open += 1
        try:
            yield self
        finally:
            self.open -= 1

    def execute(self, sql: str, parameters: Sequence[Any] = ()) -> StoredRows:
        self.statements.append((sql, list(parameters)))
        if any(table in sql for table in EMPTY_TABLES):
            return StoredRows([])
        cursor = self._sqlite.execute(sql.replace("%s", "?"), [stored(value) for value in parameters])
        names = [column[0] for column in cursor.description]
        rows = cursor.fetchall()
        return StoredRows(
            [{name: as_psycopg(name, value) for name, value in zip(names, row, strict=True)} for row in rows]
        )

    def close(self) -> None:
        self._sqlite.close()


class BrokenReader:
    """TEST DOUBLE citation reader: each method answers or fails as it is told to."""

    def __init__(self, row: dict[str, Any] | None = None) -> None:
        self.row = row

    def citation(self, case_id: uuid.UUID, citation_id: uuid.UUID) -> dict[str, Any] | None:
        if self.row is None:
            raise OSError("text-that-stays-out")
        return self.row

    def rounds(self, case_id: uuid.UUID) -> list[dict[str, Any]]:
        raise OSError("text-that-stays-out")


HIDING = r"display\s*:\s*none|visibility\s*:\s*(hidden|collapse)|opacity\s*:\s*0(?![.\d])|content-visibility"

VOID = frozenset({"br", "hr", "img", "input", "link", "meta"})


class Page(HTMLParser):
    """The parsed page: each element's tag, attributes, ancestors, text and offset in its parent's text, in order."""

    def __init__(self, source: str) -> None:
        super().__init__(convert_charrefs=True)
        self.elements: list[dict[str, Any]] = []
        self._open: list[dict[str, Any]] = []
        self.feed(source)
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        at = len(self._open[-1]["text"]) if self._open else 0
        element = {"tag": tag, "attrs": dict(attrs), "inside": list(self._open), "text": "", "at": at}
        self.elements.append(element)
        if tag not in VOID:
            self._open.append(element)

    def handle_endtag(self, tag: str) -> None:
        if any(element["tag"] == tag for element in self._open):
            while self._open.pop()["tag"] != tag:
                pass

    def handle_data(self, data: str) -> None:
        for element in self._open:
            element["text"] += data

    def all(self, tag: str, **attrs: str) -> list[dict[str, Any]]:
        named = {"class" if name == "class_" else name: value for name, value in attrs.items()}
        return [e for e in self.elements if e["tag"] == tag and named.items() <= e["attrs"].items()]

    def with_id(self, name: str) -> list[dict[str, Any]]:
        return [element for element in self.elements if element["attrs"].get("id") == name]

    def text(self, name: str) -> str:
        (element,) = self.with_id(name)
        return str(element["text"])

    def within(self, outer: dict[str, Any], tag: str) -> list[dict[str, Any]]:
        return [e for e in self.elements if e["tag"] == tag and any(parent is outer for parent in e["inside"])]

    def rounds(self) -> list[list[str]]:
        (section,) = self.with_id("retrieval-rounds")
        return [[cell["text"] for cell in self.within(row, "td")] for row in self.within(section, "tr")[1:]]


def desk(**ports: Any) -> TestClient:
    sink = MemorySink()
    given = desk_app.DeskPorts(trace_sink=sink, trace_reader=MemoryTraceReader(sink), users=FakeUsers(), **ports)
    return TestClient(desk_app.create_app(service_env(), given))


def signed_in(**ports: Any) -> TestClient:
    client = desk(**ports)
    sign_in(client, "clerk.fixture", FIXTURE_PASSWORD)
    return client


def citation_path(citation_id: object, case_id: object = CASE) -> str:
    return f"/cases/{case_id}/citations/{citation_id}"


class ViewerCase(unittest.TestCase):
    """The stored case and a signed-in clerk's desk over it."""

    def setUp(self) -> None:
        self.stored = StoredCase()
        self.addCleanup(self.stored.close)
        self.reader = PostgresCitationViewReader(self.stored)
        network = healthy_network()
        network.__enter__()
        self.addCleanup(network.__exit__, None, None, None)

    def client(self) -> TestClient:
        return signed_in(citations=self.reader, evidence=PostgresEvidenceReader(cast(Any, self.stored)))

    def page(self, citation_id: uuid.UUID) -> Page:
        answer = self.client().get(citation_path(citation_id))
        self.assertEqual(answer.status_code, 200)
        self.assertTrue(answer.headers["content-type"].startswith("text/html"))
        return Page(answer.text)


class CitationPageTest(ViewerCase):
    """The page of one citation, rendered from the real citation.html.

    Checks: T-RAG-06
    Targets: desk.app:create_app, desk.retrieval.viewer:page_context, desk.retrieval.viewer:highlight
    """

    def assert_one_mark(self, page: Page, span: str, before: str, after: str) -> None:
        """One mark element in the whole page, inside the section text, with exactly the span's text."""
        (mark,) = page.all("mark")
        self.assertEqual(page.with_id("quoted-span"), [mark])
        self.assertEqual(mark["text"], span)
        (body,) = page.with_id("section-body")
        self.assertIs(mark["inside"][-1], body)
        self.assertEqual([e for e in page.elements if any(p is body for p in e["inside"])], [mark])
        self.assertEqual(body["text"], before + span + after)
        self.assertEqual(mark["at"], len(before))

    def test_the_page_shows_the_document_the_number_the_version_hash_and_the_section(self) -> None:
        page = self.page(SPECIAL)
        self.assertEqual(page.text("document-title"), TITLE)
        self.assertEqual(page.text("document-number"), "DOC-4532646")
        self.assertEqual(page.text("document-kind"), "price_schedule")
        self.assertEqual(page.text("version-hash"), "e" * 64)
        self.assertEqual(page.text("section"), "1.2 Unit prices & <units>")
        self.assertEqual(
            page.text("registry"),
            "registered, countersigned, effective from 2026-01-01 to 2026-06-30, superseded by DOC-7000001",
        )
        self.assertEqual(page.text("verified"), "verified, in the final decision")
        (section,) = page.with_id("citation")
        self.assertEqual(section["attrs"]["data-citation"], str(SPECIAL))
        self.assertEqual(section["attrs"]["data-case"], str(CASE))

    def test_one_mark_holds_the_quoted_span_inside_the_stored_body_with_html_special_characters(self) -> None:
        page = self.page(SPECIAL)
        self.assert_one_mark(page, SPAN, BEFORE, AFTER)
        self.assertEqual(page.text("quoted-text"), SPAN)
        self.assertEqual(page.with_id("span-missing"), [])

    def test_a_span_that_occurs_twice_is_marked_once(self) -> None:
        self.assert_one_mark(self.page(REPEATED), UNIT_SPAN, "First ", f", then {UNIT_SPAN} again")

    def test_a_whole_body_and_a_one_character_span_are_marked(self) -> None:
        row = self.reader.citation(CASE, SPECIAL)
        assert row is not None
        for body, span, before, after in (("<&>", "<&>", "", ""), ("a<b", "<", "a", "b")):
            with self.subTest(span=span):
                reader = mock.Mock()
                reader.citation.return_value = {**row, "body": body, "quoted_span": span}
                reader.rounds.return_value = []
                answer = signed_in(citations=reader).get(citation_path(SPECIAL))
                self.assert_one_mark(Page(answer.text), span, before, after)

    def test_a_span_that_is_absent_or_empty_is_not_marked_and_the_page_says_so(self) -> None:
        row = self.reader.citation(CASE, ABSENT)
        assert row is not None
        for span in ("Freight is collect <b>", "freight is prepaid", "Freight is prepaid  &", ""):
            with self.subTest(span=span):
                reader = mock.Mock()
                reader.citation.return_value = {**row, "quoted_span": span}
                reader.rounds.return_value = []
                answer = signed_in(citations=reader).get(citation_path(ABSENT))
                self.assertEqual(answer.status_code, 200)
                page = Page(answer.text)
                self.assertEqual(page.text("span-missing"), "The quoted span is not in the stored section.")
                self.assertEqual(page.all("mark") + page.with_id("quoted-span"), [])
                self.assertEqual(page.text("section-body"), FREIGHT_BODY)
                self.assertEqual(page.text("quoted-text"), span)

    def test_an_unregistered_document_and_a_refused_citation_are_named_as_such(self) -> None:
        page = self.page(ABSENT)
        self.assertEqual(page.text("registry"), "not registered")
        self.assertEqual(page.text("verified"), "not verified, in the final decision")
        self.assertEqual(self.page(DRAFT).text("verified"), "verified")

    def test_another_hash_than_the_stored_document_s_is_shown_with_a_notice(self) -> None:
        page = self.page(REPEATED)
        self.assertEqual(page.text("version-hash"), "a" * 64 + " differs from the stored document")
        self.assertEqual(page.text("registry"), "registered, effective from 2026-07-01")

    def test_the_round_table_shows_the_case_s_rounds_in_their_order(self) -> None:
        page = self.page(SPECIAL)
        (section,) = page.with_id("retrieval-rounds")
        self.assertEqual(
            [cell["text"] for cell in page.within(section, "th")],
            ["Round", "Action", "Target", "Returned", "Citations proposed", "Gap list after", "Needs of the round"],
        )
        self.assertEqual(
            page.rounds(),
            [
                [
                    "1",
                    "search (vendor)",
                    "unit_price",
                    "DOC-4532646 section 1.2",
                    "",
                    "unit_price, freight",
                    "N1 unit_price, N2 freight_terms",
                ],
                [
                    "2",
                    "follow_pointer",
                    'amendment: pointer "as "amended" & <restated>" in section 1.2',
                    "DOC-7000001 section 3, DOC-8000001 section 7",
                    "unit_price -> DOC-4532646 section 1.2: verified; "
                    "freight -> DOC-8000001 section 7: refused (span <absent>; hash)",
                    "freight",
                    "N2 freight_terms",
                ],
                ["stop (chooser)", "stop_retrieval", "", "", "", "empty", "N2 freight_terms"],
            ],
        )
        rows = page.within(section, "tr")[1:]
        self.assertEqual([row["attrs"]["data-round"] for row in rows], ["1", "2", ""])
        self.assertEqual([row["attrs"]["data-action"] for row in rows], ["search", "follow_pointer", "stop_retrieval"])

    def test_the_rounds_of_two_loops_are_shown_in_the_order_of_their_times(self) -> None:
        answer = self.client().get(citation_path(RESUMED, RESUMED_CASE))
        self.assertEqual(
            [row[2] for row in Page(answer.text).rounds()], ["first", "second", "third", "fourth", "fifth"]
        )

    def test_markup_in_the_stored_values_is_text_of_the_page(self) -> None:
        row = self.reader.citation(CASE, SPECIAL)
        assert row is not None
        shown = {
            "document-title": "title",
            "document-number": "document_number",
            "document-kind": "doc_kind",
            "version-hash": "version_hash",
            "quoted-text": "quoted_span",
        }
        hostile = {
            column: f"{column} <i>&amp;</i>"
            for column in (*shown.values(), "superseded_by_number", "section_number", "heading")
        }
        hostile["stored_hash"] = hostile["version_hash"]
        rounds = [
            {
                "round_number": 1,
                "action_kind": "kind <i>&amp;</i>",
                "action": {"need": "need <i>&amp;</i>", "scope": "scope <i>&amp;</i>"},
                "action_result": {
                    "record": {
                        "sections": [{"document_number": "DOC <i>&amp;</i>", "section_number": "1 <i>&amp;</i>"}]
                    }
                },
                "gaps_after": [{"need": "gap <i>&amp;</i>"}],
                "needs": [{"need_id": "N1 <i>&amp;</i>", "kind": "kind <i>&amp;</i>"}],
            }
        ]
        reader = mock.Mock()
        reader.citation.return_value = {**row, **hostile}
        reader.rounds.return_value = rounds
        page = Page(signed_in(citations=reader).get(citation_path(SPECIAL)).text)
        self.assertEqual({name: page.text(name) for name in shown}, {name: hostile[shown[name]] for name in shown})
        self.assertIn("superseded by superseded_by_number <i>&amp;</i>", page.text("registry"))
        self.assertEqual(page.text("section"), "section_number <i>&amp;</i> heading <i>&amp;</i>")
        self.assertEqual(
            page.rounds(),
            [
                [
                    "1",
                    "kind <i>&amp;</i> (scope <i>&amp;</i>)",
                    "need <i>&amp;</i>",
                    "DOC <i>&amp;</i> section 1 <i>&amp;</i>",
                    "",
                    "gap <i>&amp;</i>",
                    "N1 <i>&amp;</i> kind <i>&amp;</i>",
                ]
            ],
        )
        self.assertEqual(page.all("i"), [])

    def test_a_case_without_rounds_says_so(self) -> None:
        row = self.reader.citation(CASE, SPECIAL)
        assert row is not None
        reader = mock.Mock()
        reader.citation.return_value = row
        reader.rounds.return_value = []
        page = Page(signed_in(citations=reader).get(citation_path(SPECIAL)).text)
        self.assertEqual(page.rounds(), [["No retrieval rounds are stored for this case."]])

    def test_the_page_values_are_the_row_the_split_body_and_the_lines(self) -> None:
        row = self.reader.citation(CASE, SPECIAL)
        assert row is not None
        context = page_context(row, self.reader.rounds(CASE))
        marked = context["marked"]
        self.assertEqual(
            (marked.before, marked.span, marked.after, marked.found),
            (BEFORE, SPAN, AFTER, True),
        )
        self.assertIs(context["citation"], row)
        self.assertEqual([line["round"] for line in context["rounds"]], [1, 2, None])


class CitationRefusalTest(ViewerCase):
    """The viewer refuses as the case page does.

    Checks: T-RAG-06
    Targets: desk.app:create_app
    """

    def test_an_unknown_citation_and_a_citation_of_another_case_are_not_found(self) -> None:
        client = self.client()
        not_found = client.get("/cases/not-a-case")
        self.assertEqual((not_found.status_code, not_found.json()), (404, {"error": "not found"}))
        # A malformed id is refused before any read; an unknown one after the read of the citation alone.
        for path, reads in (
            (citation_path(fixed(99)), 1),
            (citation_path(FOREIGN), 1),
            (citation_path(SPECIAL, OTHER_CASE), 1),
            (citation_path(SPECIAL, fixed(98)), 1),
            (citation_path("not-a-citation"), 0),
            (citation_path(SPECIAL, "not-a-case"), 0),
        ):
            with self.subTest(path=path):
                self.stored.statements.clear()
                answer = client.get(path)
                self.assertEqual((answer.status_code, answer.content), (404, not_found.content))
                self.assertEqual(len(self.stored.statements), reads)
        self.assertEqual(client.get(citation_path(FOREIGN, OTHER_CASE)).status_code, 200)

    def test_a_visitor_without_a_session_is_refused_and_nothing_is_read(self) -> None:
        client = desk(citations=self.reader, evidence=PostgresEvidenceReader(cast(Any, self.stored)))
        for accept in ("text/html", "application/json"):
            for citation_id in (SPECIAL, fixed(99)):
                with self.subTest(accept=accept, citation=citation_id):
                    answer = client.get(citation_path(citation_id), headers={"accept": accept})
                    case_page = client.get(f"/cases/{CASE}", headers={"accept": accept})
                    self.assertEqual(answer.status_code, 401)
                    self.assertEqual((case_page.status_code, case_page.content), (401, answer.content))
                    self.assertNotIn("24.19", answer.text)
        self.assertEqual(
            client.get(citation_path(SPECIAL), headers={"accept": "application/json"}).json(),
            {"error": "sign-in required"},
        )
        self.assertIn("/login", client.get(citation_path(SPECIAL), headers={"accept": "text/html"}).text)
        self.assertEqual((self.stored.connections, self.stored.statements), ([], []))

    def test_the_page_is_read_only_a_post_is_refused_and_nothing_is_read(self) -> None:
        visitor = desk(citations=self.reader, evidence=PostgresEvidenceReader(cast(Any, self.stored)))
        for client in (self.client(), visitor):
            for method in ("POST", "PUT", "PATCH", "DELETE"):
                with self.subTest(method=method):
                    answer = client.request(method, citation_path(SPECIAL))
                    self.assertEqual(answer.status_code, 405)
                    self.assertNotIn("24.19", answer.text)
        self.assertEqual((self.stored.connections, self.stored.statements), ([], []))

    def test_a_sign_out_closes_the_page(self) -> None:
        client = self.client()
        token = re.search(r'name="form_token" value="([^"]+)"', client.get(citation_path(SPECIAL)).text)
        assert token is not None
        client.post("/logout", data={"form_token": token.group(1)})
        self.assertEqual(client.get(citation_path(SPECIAL)).status_code, 401)

    def test_a_failing_read_answers_503_without_the_error_text(self) -> None:
        row = self.reader.citation(CASE, SPECIAL)
        for reader in (BrokenReader(), BrokenReader(row)):
            with self.subTest(row=reader.row is not None):
                answer = signed_in(citations=reader).get(citation_path(SPECIAL))
                self.assertEqual(answer.status_code, 503)
                self.assertIn("the citation cannot be read now", answer.text)
                self.assertNotIn("text-that-stays-out", answer.text)

    def test_a_desk_without_the_reader_has_no_citation_page(self) -> None:
        answer = signed_in().get(citation_path(SPECIAL))
        self.assertEqual((answer.status_code, answer.json()), (404, {"error": "not found"}))

    def test_the_service_builds_the_viewer_s_reader_from_its_database(self) -> None:
        """Targets: desk.app:database_ports"""
        with mock.patch.object(desk_app, "database_iterative_retrieval", lambda *given, **named: None):
            ports = desk_app.database_ports(cast(Any, self.stored), service_env(), Problems())
        assert ports.citations is not None
        row = ports.citations.citation(CASE, SPECIAL)
        assert row is not None
        self.assertEqual(row["quoted_span"], SPAN)


class CitationLinkTest(ViewerCase):
    """The link a user follows from the case page to the citation viewer.

    Checks: T-RAG-06
    Targets: desk.app:create_app, desk.evidence:PostgresEvidenceReader.evidence_for
    """

    def links(self, client: TestClient) -> list[dict[str, Any]]:
        answer = client.get(f"/cases/{CASE}")
        self.assertEqual(answer.status_code, 200)
        page = Page(answer.text)
        (trail,) = page.with_id("evidence-trail")
        links = page.all("a", class_="citation-link")
        self.assertEqual([link for link in links if link not in page.within(trail, "a")], [])
        return links

    def test_the_case_page_links_each_citation_of_the_case_once(self) -> None:
        links = self.links(self.client())
        hrefs = [link["attrs"]["href"] for link in links]
        self.assertEqual(
            sorted(hrefs), sorted(citation_path(citation_id) for citation_id in (SPECIAL, REPEATED, ABSENT, DRAFT))
        )
        texts = {link["attrs"]["href"]: link["text"] for link in links}
        self.assertEqual(texts[citation_path(SPECIAL)], "DOC-4532646 section 1.2")
        for link in links:
            item = link["inside"][-1]
            self.assertEqual((item["tag"], item["attrs"]["data-evidence"]), ("li", "citation"))
            self.assertEqual(link["attrs"]["href"], citation_path(item["attrs"]["data-id"]))

    def test_each_link_is_visible(self) -> None:
        client = self.client()
        links = self.links(client)
        self.assertEqual(len(links), 4)
        for link in links:
            self.assertNotEqual(link["text"].strip(), "")
            for element in (link, *link["inside"]):
                with self.subTest(tag=element["tag"]):
                    self.assertNotIn(element["tag"], ("template", "noscript", "details", "dialog"))
                    self.assertEqual({"hidden", "inert"} & element["attrs"].keys(), set())
                    self.assertNotEqual(element["attrs"].get("aria-hidden"), "true")
                    self.assertNotRegex(element["attrs"].get("style") or "", HIDING)
        (style,) = Page(client.get(f"/cases/{CASE}").text).all("style")
        self.assertNotRegex(style["text"], rf"citation-link[^}}]*({HIDING})")

    def test_markup_in_a_document_number_is_text_of_the_link(self) -> None:
        item = {
            "id": str(SPECIAL),
            "document_number": "DOC <i>&amp;</i>",
            "section_number": "1 <i>&amp;</i>",
            "heading": "heading <i>&amp;</i>",
            "quoted_span": "span <i>&amp;</i>",
        }
        reader = mock.Mock()
        reader.evidence_for.return_value = {"plan_version": [], "citation": [item], "decision": [], "payment": []}
        page = Page(signed_in(citations=self.reader, evidence=reader).get(f"/cases/{CASE}").text)
        (link,) = page.all("a", class_="citation-link")
        self.assertEqual(link["text"], "DOC <i>&amp;</i> section 1 <i>&amp;</i>")
        shown = link["inside"][-1]["text"]
        self.assertIn('(heading <i>&amp;</i>): "span <i>&amp;</i>"', shown)
        self.assertEqual(page.all("i"), [])

    def test_following_the_link_of_each_final_citation_opens_its_page(self) -> None:
        client = self.client()
        final = [link for link in self.links(client) if "in the final decision" in link["inside"][-1]["text"]]
        self.assertEqual(len(final), len(FINAL))
        opened = {}
        for link in final:
            answer = client.get(link["attrs"]["href"], follow_redirects=False)
            self.assertEqual(answer.status_code, 200)
            page = Page(answer.text)
            (section,) = page.with_id("citation")
            opened[section["attrs"]["data-citation"]] = page
            self.assertEqual(f"{page.text('document-number')} section", link["text"].rsplit(" ", 1)[0])
        self.assertEqual(sorted(opened), sorted(str(citation_id) for citation_id in FINAL))
        self.assertEqual(opened[str(SPECIAL)].text("quoted-span"), SPAN)
        self.assertEqual(opened[str(REPEATED)].text("quoted-span"), UNIT_SPAN)

    def test_the_viewer_links_back_to_the_case(self) -> None:
        client = self.client()
        (back,) = Page(client.get(citation_path(SPECIAL)).text).with_id("back-to-case")
        self.assertEqual(back["attrs"]["href"], f"/cases/{CASE}")
        self.assertEqual(client.get(back["attrs"]["href"]).status_code, 200)

    def test_a_case_without_citations_has_no_link(self) -> None:
        page = Page(self.client().get(f"/cases/{fixed(97)}").text)
        self.assertEqual(page.all("a", class_="citation-link"), [])


class CitationReaderTest(ViewerCase):
    """PostgresCitationViewReader on the TEST DOUBLE database.

    Checks: T-RAG-06
    Targets: desk.retrieval.viewer:PostgresCitationViewReader.citation
    """

    def test_a_citation_is_the_row_of_its_case_with_its_document_section_and_registry_facts(self) -> None:
        self.assertEqual(
            self.reader.citation(CASE, SPECIAL),
            {
                "citation_id": SPECIAL,
                "case_id": CASE,
                "document_id": SCHEDULE,
                "version_hash": "e" * 64,
                "section_id": PRICES,
                "quoted_span": SPAN,
                "verified": True,
                "in_final_decision": True,
                "title": TITLE,
                "document_number": "DOC-4532646",
                "doc_kind": "price_schedule",
                "label": "schedule-d",
                "stored_hash": "e" * 64,
                "section_number": "1.2",
                "heading": "Unit prices & <units>",
                "body": PRICE_BODY,
                "registered": True,
                "countersigned": True,
                "effective_from": "2026-01-01",
                "effective_to": "2026-06-30",
                "superseded_by_number": "DOC-7000001",
            },
        )
        unregistered = self.reader.citation(CASE, ABSENT)
        assert unregistered is not None
        self.assertIs(unregistered["registered"], False)
        self.assertIsNone(unregistered["effective_from"])
        changed = self.reader.citation(CASE, REPEATED)
        assert changed is not None
        self.assertEqual((changed["version_hash"], changed["stored_hash"]), ("a" * 64, "b" * 64))

    def test_a_citation_of_another_case_and_an_unknown_one_are_none(self) -> None:
        for case_id, citation_id in ((CASE, FOREIGN), (OTHER_CASE, SPECIAL), (CASE, fixed(99)), (SPECIAL, CASE)):
            with self.subTest(case=case_id, citation=citation_id):
                self.assertIsNone(self.reader.citation(case_id, citation_id))

    def test_the_rounds_are_those_of_the_case_in_order(self) -> None:
        """Targets: desk.retrieval.viewer:PostgresCitationViewReader.rounds"""
        rounds = self.reader.rounds(CASE)
        self.assertEqual([row["output_index"] for row in rounds], [1, 2, 3])
        self.assertEqual(rounds[0]["action_result"], SEARCH)
        self.assertEqual(rounds[1]["verdicts"], VERDICTS)
        self.assertEqual((rounds[2]["round_number"], rounds[2]["stop_reason"]), (None, "chooser"))
        self.assertEqual([row["action"] for row in self.reader.rounds(OTHER_CASE)], [{"need": "foreign"}])
        self.assertEqual(self.reader.rounds(fixed(99)), [])
        self.assertEqual(
            [(row["loop_id"], row["output_index"]) for row in self.reader.rounds(RESUMED_CASE)],
            [(fixed(52), 1), (fixed(52), 2), (fixed(51), 1), (fixed(51), 2), (fixed(52), 3)],
        )

    def test_each_read_is_one_select_with_bound_parameters_on_a_closed_autocommit_connection(self) -> None:
        self.reader.citation(CASE, SPECIAL)
        self.reader.rounds(CASE)
        self.assertEqual([given for _, given in self.stored.statements], [[CASE, SPECIAL], [CASE]])
        self.assertEqual(self.stored.connections, [{"autocommit": True}, {"autocommit": True}])
        self.assertEqual(self.stored.open, 0)
        for sql, given in self.stored.statements:
            self.assertTrue(sql.startswith("SELECT "))
            self.assertNotRegex(sql.upper(), r"\b(INSERT|UPDATE|DELETE|MERGE|TRUNCATE|INTO|LOCK|FOR SHARE)\b|;")
            self.assertEqual(sql.count("%s"), len(given))
            for value in given:
                self.assertNotIn(str(value), sql)

    def test_the_page_reads_only_through_these_statements(self) -> None:
        client = signed_in(citations=self.reader)
        self.assertEqual(client.get(citation_path(SPECIAL)).status_code, 200)
        self.assertEqual([given for _, given in self.stored.statements], [[CASE, SPECIAL], [CASE]])


if __name__ == "__main__":
    unittest.main()
