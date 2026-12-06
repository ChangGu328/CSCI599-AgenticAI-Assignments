"""The catalog-checked column repair on a fresh dev-world database (desk.columns, ADR 0130).

desk runs in process with the rules-only baseline and the layout reader, test-only wiring that makes no model call.
The layout reader is replaced, for dev-027 only, by the live reader's recorded misread on the merged build
(tests/test_app_m9_columns.py): the part numbers in the delivery notes and the item numbers in the part numbers.
Both ways a read reaches the case are taken, the upload and the tick's pickup of a case stored before its read:
the stored facts carry the item numbers and part numbers of the vendor's catalog, and the catalog desk reads as
desk_rw is the world's.

Skipped without A4_TEST_DATABASE_URL; with A4_REQUIRE_DATABASE=1 a missing URL is an error.

Checks: T-GATE-97
"""

from __future__ import annotations

import unittest
from typing import Any
from unittest import mock

import app_path  # noqa: F401

import test_app_m9_columns as columns
import test_app_segments as seg
from starlette.testclient import TestClient
from wiring.reader import LayoutReader

from app_doubles import EDGE_SECRET_TICK
from desk import app as desk_app
from desk.reading import ReadResult
from desk.state import InvoiceFacts
from desk.store import CaseStore, Ledger, NewUpload, UploadDates
from servicekit.config import DatabaseSettings
from servicekit.identity import EDGE_TOKEN_HEADER, hash_password
from servicekit.pg import Database
from servicekit.settings import Secret

GOLD_ITEMS = ["4572005", "1242552", "5138774"]
GOLD_PARTS = ["YAR-24145", "YAR-58145C", "YAR-26285B"]
original_read = LayoutReader.read


def misread(self: LayoutReader, pdf: bytes, **options: Any) -> ReadResult:
    """The layout read, but for dev-027 the live reader's recorded misread."""
    read = original_read(self, pdf, **options)
    if str(read.facts.vendor_invoice_number) != "INV/9262688":
        return read
    return ReadResult(facts=InvoiceFacts.model_validate(columns.RECORDED_DEV_027), untrusted=read.untrusted)


class ColumnRepairTest(unittest.TestCase):
    database: str
    url: str

    @classmethod
    def setUpClass(cls) -> None:
        built = seg._apply("fresh", "--world", "evals/worlds/dev")
        cls.url = str(built["url"])
        cls.database = cls.url.rsplit("/", 1)[1]
        import psycopg

        with psycopg.connect(cls.url, autocommit=True) as connection:
            connection.execute(
                "INSERT INTO cases.clerk_users (username, password_hash) VALUES (%s, %s)",
                [seg.CLERK, hash_password(seg.PASSWORD)],
            )

    @classmethod
    def tearDownClass(cls) -> None:
        seg._apply("drop", cls.database)

    def desk(self) -> TestClient:
        return TestClient(desk_app.create_app(seg._env(self.database, A4_READER="layout")), follow_redirects=False)

    def stored_lines(self, case_id: str) -> list[dict[str, Any]]:
        import psycopg

        with psycopg.connect(self.url, autocommit=True) as connection:
            row = connection.execute("SELECT facts FROM cases.invoice_uploads WHERE case_id = %s", [case_id]).fetchone()
        assert row is not None and row[0] is not None
        lines: list[dict[str, Any]] = row[0]["lines"]
        return lines

    def assert_repaired(self, case_id: str) -> None:
        lines = self.stored_lines(case_id)
        self.assertEqual([line["item_number"] for line in lines], GOLD_ITEMS)
        self.assertEqual([line["vendor_part_number"] for line in lines], GOLD_PARTS)
        self.assertEqual([line["delivery_note_numbers"] for line in lines], [[], [], []])

    def test_the_catalog_desk_reads_is_the_worlds(self) -> None:
        ledger = Ledger(self.desk_database())
        vendor = ledger.vendor_by_code("V013")
        assert vendor is not None
        self.assertEqual(ledger.vendor_catalog(vendor.vendor_id), columns.catalogs()["V013"])

    def test_an_upload_stores_the_repaired_lines(self) -> None:
        client = self.desk()
        page = client.get("/login").text
        client.post("/login", data={"form_token": seg._token(page), "username": seg.CLERK, "password": seg.PASSWORD})
        task, pdf = seg._task("dev-027")
        with mock.patch.object(LayoutReader, "read", misread):
            answer = client.post(
                "/intake",
                files={"invoice": ("invoice.pdf", pdf, "application/pdf")},
                data={
                    "clerk_instruction": task["clerk_instruction"],
                    **task["upload"],
                    "form_token": seg._token(client.get("/").text),
                },
            )
        self.assertEqual(answer.status_code, 201, answer.text)
        self.assert_repaired(answer.json()["case_id"])

    def test_a_case_read_on_its_pickup_stores_the_repaired_lines(self) -> None:
        task, pdf = seg._task("dev-027")
        upload = NewUpload(
            file_sha256=task["invoice_file"]["sha256"],
            file_bytes=pdf,
            page_count=1,
            clerk_instruction=task["clerk_instruction"],
            uploaded_by=seg.CLERK,
            dates=UploadDates(),
        )
        case_id = str(CaseStore(self.desk_database()).open_case(upload, None, None))
        with mock.patch.object(LayoutReader, "read", misread):
            answer = self.desk().post("/internal/tick", headers={EDGE_TOKEN_HEADER: EDGE_SECRET_TICK})
        self.assertEqual(answer.status_code, 200)
        taken = [item for item in answer.json()["items"] if item.get("case_id") == case_id]
        self.assertEqual(len(taken), 1, answer.json())
        self.assert_repaired(case_id)

    def desk_database(self) -> Database:
        host, port = seg._host_port()
        return Database(DatabaseSettings("desk_rw", Secret("trust-auth-placeholder"), host, int(port), self.database))


if __name__ == "__main__":
    unittest.main()
