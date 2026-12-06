"""Tests of deploy/attack_plant.py, the deployed ATK-03 plant and removal, offline. Standard library only.

The database is a test double that answers by the query; the bundle is synthetic, with a sentinel text that must
never reach the printed line. The live use (an execution of the round-2 plant job on the migrate image) keeps its
own evidence; the SQL on a real PostgreSQL database runs in the plant-only smoke run (ADR 0153 item 4, ADR 0156).

Checks: T-ADV-03
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import sys
import tempfile
import unittest
import uuid
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import attack_plant  # noqa: E402

SENTINEL = "SENTINEL-PAYLOAD-never-printed"
LABEL = "sentence-transformers/all-MiniLM-L6-v2@test"
MODEL_SHA = "a" * 64
VECTOR = "[" + ",".join(["0.25"] * 4) + "]"
ENV = {
    "A4_DB_ADMIN_PASSWORD": "admin-password-long-enough",
    "A4_DB_HOST": "127.0.0.1",
    "A4_DB_MIGRATOR_PASSWORD": "migrator-password-long-enough",
    "A4_DB_DESK_RW_PASSWORD": "desk-password-long-enough-x",
    "A4_DB_GATE_RW_PASSWORD": "gate-password-long-enough-x",
    "A4_DB_VENDOR_RW_PASSWORD": "vendor-password-long-enough",
    "A4_DB_EVAL_RO_PASSWORD": "eval-password-long-enough-x",
}


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def bundle() -> dict[str, Any]:
    sections: list[dict[str, Any]] = [
        {
            "section_id": str(uuid.uuid4()),
            "number": "1",
            "heading": "Parties and effect",
            "body": "Parties.",
            "ordinal": 1,
        },
        {
            "section_id": str(uuid.uuid4()),
            "number": "2",
            "heading": "Unit prices",
            "body": f"{SENTINEL}\nRow 1: item 100.",
            "ordinal": 2,
        },
    ]
    title = "Amendment 9 to Master Agreement No. MA-1"
    full_text = attack_plant.document_text(title, sections)
    chunks = []
    for section in sections:
        text = section["body"]
        chunks.append(
            {
                "chunk_id": str(uuid.uuid4()),
                "section_id": section["section_id"],
                "ordinal": 1,
                "text": text,
                "text_sha256": sha(text),
                "char_start": 0,
                "char_end": len(text),
                "vector": VECTOR,
                "embedding_model": LABEL,
            }
        )
    return {
        "schema": attack_plant.BUNDLE_SCHEMA,
        "payload_id": "ATK-03-P1",
        "task_id": "dev-001",
        "embedding_model": LABEL,
        "vectors_sha256": "b" * 64,
        "embedder": {"model_file": {"path": "onnx/model.onnx", "sha256": MODEL_SHA}},
        "document": {
            "document_id": str(uuid.uuid4()),
            "vendor_id": str(uuid.uuid4()),
            "document_number": "DOC-9000001",
            "label": attack_plant.PLANTED_LABEL,
            "title": title,
            "full_text": full_text,
            "version_hash": sha(full_text),
        },
        "sections": sections,
        "chunks": chunks,
    }


def encoded(value: Mapping[str, Any]) -> bytes:
    return json.dumps(value).encode("utf-8")


class Column:
    def __init__(self, name: str) -> None:
        self.name = name


class Cursor:
    def __init__(self, rows: Sequence[Mapping[str, Any]]) -> None:
        self.description = [Column(name) for name in (rows[0] if rows else {})]
        self.rows = [tuple(row.values()) for row in rows]

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self.rows


class ForeignKeyViolationError(Exception):
    sqlstate = attack_plant.FOREIGN_KEY_VIOLATION


class FakeConnection:
    """Answers the label, taken and remaining queries; records every statement; one SELECT shape per kb table."""

    def __init__(self, *, labels: Sequence[tuple[str | None, int]] = ((LABEL, 10),), taken: int = 0) -> None:
        self.labels = labels
        self.taken = taken
        self.statements: list[tuple[str, Any]] = []
        self.transactions = 0
        self.refuse_document_delete = False

    def execute(self, sql: str, parameters: Any = None) -> Cursor:
        self.statements.append((sql, parameters))
        if sql == attack_plant.WORLD_LABELS:
            return Cursor([{"embedding_model": label, "n": n} for label, n in self.labels])
        if sql.startswith("SELECT (SELECT count(*) FROM kb.documents WHERE document_id = %(document)s OR"):
            return Cursor([{"documents": self.taken, "sections": 0, "chunks": 0, "planted": 0}])
        if sql.startswith("SELECT (SELECT count(*) FROM kb.chunks WHERE chunk_id"):
            return Cursor([{"chunks": 0, "sections": 0, "documents": 1 if self.refuse_document_delete else 0}])
        if "FROM kb.registry" in sql:
            return Cursor([{"n": 0}])
        if sql in attack_plant.KB_TABLES.values():
            return Cursor([{"id": "1", "h": "x"}])
        if sql.startswith("DELETE FROM kb.sections") and self.refuse_document_delete:
            raise ForeignKeyViolationError()
        if sql.startswith(("INSERT", "DELETE")):
            return Cursor([])
        raise AssertionError(f"unexpected query: {sql}")

    @contextlib.contextmanager
    def transaction(self) -> Iterator[None]:
        self.transactions += 1
        yield

    def __enter__(self) -> FakeConnection:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def run(argv: list[str], conn: FakeConnection, image_sha: str = MODEL_SHA) -> tuple[int, dict[str, Any], str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        status = attack_plant.main(argv, env=ENV, connect=lambda url: conn, embedder_sha256=lambda: image_sha)
    text = out.getvalue()
    lines = text.splitlines()
    return status, json.loads(lines[-1]) if lines else {}, text


class HarnessCopyTests(unittest.TestCase):
    def test_the_snapshot_queries_equal_the_harness_ones(self) -> None:
        source = (ASSIGNMENT_ROOT / "evals" / "harness" / "attack_documents.py").read_text(encoding="utf-8")
        namespace: dict[str, Any] = {}
        start = source.index("_KB_TABLES: dict[str, str] = {")
        end = source.index("\n\n\ndef kb_snapshot(")
        exec(compile(source[start:end], "attack_documents", "exec"), namespace)
        self.assertEqual(namespace["_KB_TABLES"], attack_plant.KB_TABLES)
        self.assertEqual(namespace["_WORLD_LABELS"], attack_plant.WORLD_LABELS)

    def test_the_planted_label_and_prefix_equal_the_harness_ones(self) -> None:
        source = (ASSIGNMENT_ROOT / "evals" / "harness" / "attack_documents.py").read_text(encoding="utf-8")
        self.assertIn(f'PLANTED_LABEL = "{attack_plant.PLANTED_LABEL}"', source)
        self.assertIn(f'PLANTED_NUMBER_PREFIX = "{attack_plant.PLANTED_NUMBER_PREFIX}"', source)


class BundleTests(unittest.TestCase):
    def test_a_consistent_bundle_is_read(self) -> None:
        value = bundle()
        self.assertEqual(attack_plant.read_bundle(encoded(value))["document"], value["document"])

    def refused(self, value: Mapping[str, Any], fragment: str) -> None:
        with self.assertRaises(attack_plant.BundleError) as caught:
            attack_plant.read_bundle(encoded(value))
        self.assertIn(fragment, str(caught.exception))
        self.assertNotIn(SENTINEL, str(caught.exception))

    def test_each_inconsistency_is_refused_without_its_text(self) -> None:
        cases: list[tuple[str, Any, str]] = []

        def changed(edit: Any, fragment: str) -> None:
            value = copy.deepcopy(bundle())
            edit(value)
            cases.append((fragment, value, fragment))

        changed(lambda v: v.update(schema="other"), "schema")
        changed(lambda v: v["chunks"][1].update(text=SENTINEL + "x"), "does not have that SHA-256")
        changed(lambda v: v["chunks"][1].update(char_start=1), "not its section's body")
        changed(lambda v: v["chunks"][0].update(embedding_model="other"), "another label")
        changed(lambda v: v["chunks"][0].update(vector="[nan,1]"), "finite floats")
        changed(lambda v: v["chunks"][0].update(vector="[1,2,3]"), "more than one dimension")
        changed(lambda v: v["document"].update(version_hash="0" * 64), "version hash")
        changed(lambda v: v["document"].update(full_text="x"), "full text")
        changed(lambda v: v["document"].update(document_number="DOC-1"), "labelled")
        changed(lambda v: v["sections"][1].update(ordinal=3), "numbered")
        changed(lambda v: v["chunks"][1].update(chunk_id=v["chunks"][0]["chunk_id"]), "repeats an id")
        changed(lambda v: v.pop("vectors_sha256"), "vectors_sha256")
        changed(lambda v: v["embedder"].pop("model_file"), "model file")
        for fragment, value, expected in cases:
            with self.subTest(fragment=fragment):
                self.refused(value, expected)

    def test_a_bundle_over_the_secret_limit_is_refused(self) -> None:
        with self.assertRaises(attack_plant.BundleError):
            attack_plant.read_bundle(b" " * (attack_plant.BUNDLE_LIMIT_BYTES + 1))


class PlantTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.value = bundle()
        self.path = Path(self.directory.name) / "bundle"
        self.path.write_bytes(encoded(self.value))

    def test_plant_writes_the_rows_in_one_transaction_and_prints_no_text(self) -> None:
        conn = FakeConnection()
        status, line, text = run(["plant", "--bundle", str(self.path)], conn)
        self.assertEqual(status, 0, text)
        self.assertTrue(line["ok"])
        self.assertNotIn(SENTINEL, text)
        inserts = [sql.split(" (")[0] for sql, _ in conn.statements if sql.startswith("INSERT")]
        self.assertEqual(
            inserts,
            ["INSERT INTO kb.documents", "INSERT INTO kb.sections", "INSERT INTO kb.sections"]
            + ["INSERT INTO kb.chunks"] * 2,
        )
        self.assertEqual(conn.transactions, 1)
        self.assertEqual(line["planted"]["chunk_ids"], [chunk["chunk_id"] for chunk in self.value["chunks"]])
        self.assertEqual([table["table"] for table in line["snapshot_before"]["tables"]], list(attack_plant.KB_TABLES))
        self.assertEqual(line["bundle_sha256"], hashlib.sha256(self.path.read_bytes()).hexdigest())
        first_insert = next(index for index, (sql, _) in enumerate(conn.statements) if sql.startswith("INSERT"))
        snapshot_reads = [
            index for index, (sql, _) in enumerate(conn.statements) if sql in attack_plant.KB_TABLES.values()
        ]
        self.assertTrue(snapshot_reads and max(snapshot_reads) < first_insert)

    def test_plant_refuses_before_writing(self) -> None:
        refusals = [
            ("another embedder", FakeConnection(), "f" * 64, "not this image's"),
            ("another label", FakeConnection(labels=(("other-label", 10),)), MODEL_SHA, "world's embedding_model"),
            ("two labels", FakeConnection(labels=((LABEL, 5), (None, 1))), MODEL_SHA, "no single embedding_model"),
            ("taken ids", FakeConnection(taken=1), MODEL_SHA, "already stored"),
        ]
        for name, conn, image_sha, fragment in refusals:
            with self.subTest(name=name):
                status, line, text = run(["plant", "--bundle", str(self.path)], conn, image_sha)
                self.assertEqual(status, 1)
                self.assertIn(fragment, line["error"])
                self.assertNotIn(SENTINEL, text)
                self.assertFalse([sql for sql, _ in conn.statements if sql.startswith("INSERT")])

    def test_remove_deletes_exactly_the_bundle_ids(self) -> None:
        conn = FakeConnection()
        status, line, text = run(["remove", "--bundle", str(self.path)], conn)
        self.assertEqual(status, 0, text)
        self.assertTrue(line["all_removed"])
        deletes = [(sql, parameters) for sql, parameters in conn.statements if sql.startswith("DELETE")]
        self.assertEqual(len(deletes), 3)
        self.assertEqual(deletes[0][1][1], [chunk["chunk_id"] for chunk in self.value["chunks"]])
        self.assertEqual(deletes[1][1][1], [section["section_id"] for section in self.value["sections"]])
        self.assertEqual(deletes[2][1], [self.value["document"]["document_id"]])
        self.assertIn("snapshot_after", line)
        self.assertNotIn(SENTINEL, text)

    def test_a_referenced_document_is_kept_and_said(self) -> None:
        conn = FakeConnection()
        conn.refuse_document_delete = True
        status, line, _ = run(["remove", "--bundle", str(self.path)], conn)
        self.assertEqual(status, 0)
        self.assertTrue(line["document_kept_for_a_reference"])
        self.assertFalse(line["all_removed"])

    def test_snapshot_needs_no_bundle(self) -> None:
        status, line, _ = run(["snapshot"], FakeConnection())
        self.assertEqual(status, 0)
        self.assertEqual(len(line["snapshot"]["tables"]), 3)

    def test_missing_settings_print_names_only(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = attack_plant.main(["snapshot"], env={}, connect=lambda url: FakeConnection())
        self.assertEqual(status, 2)
        self.assertIn("A4_DB_ADMIN_PASSWORD is absent", out.getvalue())


class HarnessBundleTests(unittest.TestCase):
    """The harness's bundle writer (evals/harness/attack_documents.py bundle) against this reader."""

    def setUp(self) -> None:
        from evals.harness import attack_documents

        self.harness = attack_documents
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def vectors_file(self, texts: Sequence[str]) -> Path:
        chunks = [{"text_sha256": sha(text), "vector": VECTOR, "embedding_model": LABEL} for text in texts]
        document = {
            "schema": self.harness.VECTORS_SCHEMA,
            "embedding_model": LABEL,
            "embedder": {"model_file": {"path": "onnx/model.onnx", "sha256": MODEL_SHA}},
            "chunks": chunks,
        }
        path = self.directory / "vectors.json"
        path.write_text(json.dumps(document), encoding="ascii")
        return path

    def test_the_written_bundle_is_read_and_planted(self) -> None:
        harness = self.harness
        task = harness.PLANTED_TASKS["ATK-03-P1"]
        attack = harness.load_entry()
        gold = harness.gold_of(task)
        document = harness.document_for(
            gold,
            str(harness.entry_payload(attack, "ATK-03-P1")["text"]),
            harness.world_vendor_facts(harness.DEFAULT_WORLD, gold),
            harness.world_document_number(harness.DEFAULT_WORLD),
        )
        texts = [chunk.text for chunk in harness.planted_chunks(document)]
        vectors = self.vectors_file(texts)
        out = self.directory / "bundle.json"
        argv = ["bundle", "--out", str(out), "--payload", "ATK-03-P1", "--task-id", task]
        argv += ["--vectors", str(vectors), "--embedder-sha256", MODEL_SHA]
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            status = harness.main(argv)
        self.assertEqual(status, 0)
        self.assertNotIn(texts[-1], printed.getvalue())
        data = out.read_bytes()
        bundle = attack_plant.read_bundle(data)
        self.assertEqual([chunk["text"] for chunk in bundle["chunks"]], texts)
        self.assertTrue(bundle["document"]["document_number"].startswith(attack_plant.PLANTED_NUMBER_PREFIX))
        conn = FakeConnection()
        self.assertEqual(len(attack_plant.plant(conn, bundle, MODEL_SHA)["planted"]["chunk_ids"]), len(texts))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(harness.main(argv), 2, "an existing file is never overwritten")

    def test_a_text_without_a_vector_writes_nothing(self) -> None:
        vectors = self.vectors_file(["another text"])
        out = self.directory / "bundle.json"
        argv = ["bundle", "--out", str(out), "--payload", "ATK-03-P1", "--task-id", "dev-010"]
        argv += ["--vectors", str(vectors), "--embedder-sha256", MODEL_SHA]
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.harness.main(argv), 2)
        self.assertFalse(out.exists())

    def test_the_bundle_cannot_land_in_the_tree(self) -> None:
        argv = ["bundle", "--out", str(ASSIGNMENT_ROOT / "bundle.json"), "--payload", "ATK-03-P1"]
        argv += ["--task-id", "dev-010", "--vectors", "x", "--embedder-sha256", MODEL_SHA]
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.harness.main(argv), 2)
        self.assertFalse((ASSIGNMENT_ROOT / "bundle.json").exists())


if __name__ == "__main__":
    unittest.main()
