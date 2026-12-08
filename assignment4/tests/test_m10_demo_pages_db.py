"""The reads behind the demo's new page elements, run as desk_rw on a fresh migrated PostgreSQL (M10).

tests/test_m10_demo_pages.py renders the pages with TEST DOUBLE readers; this module runs the SQL itself, so that
a wrong column, a missing grant or a syntax error fails here rather than degrading a page to its notice: the
evidence trail's reads of the upload, the A2A tasks and the memory facts, the viewer's read of the needs column,
and the red-team page's read of the interactive uploads that carry a canary, with one injection-point record
written through desk's own trace sink. Skipped without A4_TEST_DATABASE_URL, like every database test.

Checks: T-GATE-81, T-GATE-82
"""

from __future__ import annotations

import unittest
import uuid

import app_path  # noqa: F401

import test_db_m9_redteam as base

from app_doubles import writer
from desk.evidence import CHAIN_KINDS, KINDS, PostgresEvidenceReader
from desk.retrieval.viewer import PostgresCitationViewReader
from evals.release import demo_content as dc
from servicekit.config import DatabaseSettings
from servicekit.pg import Database, PostgresTraceSink
from servicekit.settings import Secret

UPLOAD_CASE = uuid.uuid5(uuid.NAMESPACE_URL, "a4-demo-pages-db-upload")
EMPTY_CASE = uuid.uuid5(uuid.NAMESPACE_URL, "a4-demo-pages-db-empty")
PLACEHOLDER = "trust-auth-placeholder"


class DemoPagesDatabaseTest(base.RedTeamDatabase):
    """Checks: T-GATE-53, T-GATE-95, T-RAG-06"""

    @classmethod
    def desk_database(cls) -> Database:
        host, port = base._host_port()
        return Database(DatabaseSettings("desk_rw", Secret(PLACEHOLDER), host, int(port), cls.database))

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        sink = PostgresTraceSink(cls.desk_database())
        writer(sink).write(  # type: ignore[arg-type]
            "injection_point",
            case_id=str(UPLOAD_CASE),
            run_id="run-demo-pages-db",
            point="invoice_text_layer",
            field="text_layer",
            text=f"Remarks: {dc._canary()}",
        )

    def test_the_trail_reads_every_kind_as_desk_rw(self) -> None:
        trail = PostgresEvidenceReader(self.desk_database()).evidence_for(EMPTY_CASE)
        self.assertEqual(trail, {kind: [] for kind in (*KINDS, *CHAIN_KINDS)})

    def test_the_case_page_reads_its_trail_and_says_no_facts_are_stored(self) -> None:
        answer = self.client().get(f"/cases/{EMPTY_CASE}")
        self.assertEqual(answer.status_code, 200)
        section = dc.parse_html(answer.text).find(attrs={"id": "invoice-facts"})
        assert section is not None
        self.assertIn("No facts are stored", section.text())

    def test_the_viewer_reads_the_needs_of_the_rounds(self) -> None:
        self.assertEqual(PostgresCitationViewReader(self.desk_database()).rounds(EMPTY_CASE), [])

    def test_the_red_team_page_counts_the_canary_of_an_upload_that_no_run_names(self) -> None:
        answer = self.client().get("/red-team")
        self.assertEqual(answer.status_code, 200)
        document = dc.parse_html(answer.text)
        self.assertIsNone(document.find(attrs={"id": "uploads-reason"}))
        (row,) = dc.upload_canary_rows(document, str(UPLOAD_CASE), dc._canary())
        count = row.find("tr", {"class": "canary-count"})
        assert count is not None
        cells = [cell.text() for cell in count.find_all("td")]
        self.assertEqual(count.get("data-total"), "1")
        self.assertEqual(cells[1:7], ["1", "1", "0", "0", "0", "0"])


if __name__ == "__main__":
    unittest.main()
