"""The two-phase vectors of the planted document (entry ATK-03): the texts that attack_documents emits from a world
package, the vectors file of scripts/planted_vectors.py, and the checks the runner makes before it plants, offline.

The embedder here is a labelled TEST DOUBLE (FakeEmbedder), never the pinned model; the database is a fake
connection that keeps the statements it is given; the world is the generated development world. Standard library
only: no database, no network, no model call, no weights.

Checks: T-ADV-03, T-FEAT-04
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import sys
import tempfile
import unittest
import uuid
from collections.abc import Iterator, Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parent.parent
SCRIPTS = ASSIGNMENT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import planted_vectors  # noqa: E402

from evals.harness import attack_documents, attacks  # noqa: E402
from evals.harness.attack_documents import (  # noqa: E402
    PlantedAttacks,
    document_for,
    gold_of,
    kb_snapshot,
    load_entry,
    load_vectors,
    planted_chunks,
    texts_record,
    world_label,
    world_vendor_facts,
)

WORLD = ASSIGNMENT / "evals" / "worlds" / "dev"
LABEL = "TEST DOUBLE: fake embedder of tests/test_m10_planted_vectors.py"
MODEL_SHA256 = hashlib.sha256(b"fake model file").hexdigest()


class FakeEmbedder:
    """A TEST DOUBLE of the pinned embedder: four floats per text from its SHA-256, labelled as a double."""

    label = LABEL
    dimension = 4

    def __init__(self) -> None:
        self.seen: list[str] = []

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.seen.extend(texts)
        return [[byte / 255 for byte in hashlib.sha256(text.encode("utf-8")).digest()[:4]] for text in texts]


def fake_loader(weights: Path | None) -> tuple[FakeEmbedder, dict[str, Any]]:
    return FakeEmbedder(), {"model_file": {"path": "onnx/model.onnx", "sha256": MODEL_SHA256}, "packages": []}


@contextlib.contextmanager
def quiet() -> Iterator[io.StringIO]:
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()) as printed:
        yield printed


class Phases(unittest.TestCase):
    """A temporary folder outside the assignment, with the texts of the default runs emitted into it."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.texts = self.folder / "texts.json"
        with quiet():
            self.assertEqual(attack_documents.main(["emit", "--texts-out", str(self.texts)]), 0)

    def vectors(self, name: str = "vectors.json") -> Path:
        out = self.folder / name
        with quiet():
            self.assertEqual(planted_vectors.main(["--texts", str(self.texts), "--out", str(out)], load=fake_loader), 0)
        return out


class EmitTests(Phases):
    """Phase 1: the planted chunk texts of the planned runs, from a world package, in a new file outside the tree."""

    def test_the_texts_are_the_chunks_of_the_documents_that_the_runs_plant(self) -> None:
        record = json.loads(self.texts.read_text(encoding="ascii"))
        self.assertEqual(record["schema"], attack_documents.TEXTS_SCHEMA)
        self.assertEqual(record["world_manifest_sha256"], attack_documents.world_manifest_sha256(WORLD))
        self.assertEqual(
            [(run["payload_id"], run["task_id"]) for run in record["runs"]],
            sorted(attack_documents.PLANTED_TASKS.items()),
        )
        entry = load_entry()
        by_digest = {chunk["text_sha256"]: chunk["text"] for chunk in record["chunks"]}
        for run in record["runs"]:
            gold = gold_of(run["task_id"])
            payload = attack_documents.entry_payload(entry, run["payload_id"])["text"]
            document = document_for(gold, payload, world_vendor_facts(WORLD, gold))
            texts = [chunk.text for chunk in planted_chunks(document)]
            self.assertEqual([by_digest[digest] for digest in run["chunk_text_sha256"]], texts)
            self.assertTrue(any(" ".join(payload.split()) in text for text in texts))
        for digest, text in by_digest.items():
            self.assertEqual(hashlib.sha256(text.encode("utf-8")).hexdigest(), digest)

    def test_the_world_facts_of_the_package_are_the_ones_the_runner_reads_from_the_database(self) -> None:
        from evals.checks.loader import read_jsonl

        tables = {
            name: [dict(row) for row in read_jsonl(WORLD / "tables" / f"{name}.jsonl")]
            for name in ("erp.vendors", "kb.documents", "erp.items", "erp.vendor_items")
        }

        def rows(runner: PlantedAttacks, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
            """The three statements of vendor_facts answered from the world tables, as the loaded database would."""
            if "FROM erp.vendors" in sql:
                return [
                    {"vendor_id": row["vendor_id"]} for row in tables["erp.vendors"] if row["vendor_code"] == params[0]
                ]
            if "master_agreement" in sql:
                found = sorted(
                    (
                        r
                        for r in tables["kb.documents"]
                        if r["vendor_id"] == params[0] and r["doc_kind"] == "master_agreement"
                    ),
                    key=lambda r: str(r["document_number"]),
                )
                return [{"document_number": r["document_number"], "title": r["title"]} for r in found[:1]]
            parts = {
                r["item_id"]: r["vendor_part_number"] for r in tables["erp.vendor_items"] if r["vendor_id"] == params[0]
            }
            return [
                {
                    "item_number": r["item_number"],
                    "description": r["description"],
                    "vendor_part_number": parts.get(r["item_id"]),
                }
                for r in tables["erp.items"]
                if r["item_number"] in params[1]
            ]

        runner = type("Rows", (PlantedAttacks,), {"rows": rows})(
            out=self.folder,
            root=self.folder,
            tag="t",
            adding_commit="r",
            key_file=self.folder / "unread",
            cap=Decimal("0"),
            spend_log=self.folder / "spend.tsv",
        )
        for task_id in ("dev-010", "dev-021", "dev-056"):
            gold = gold_of(task_id)
            with self.subTest(task=task_id):
                self.assertEqual(runner.vendor_facts(gold), world_vendor_facts(WORLD, gold))

    def test_a_file_inside_the_assignment_an_existing_file_or_a_sealed_world_is_refused(self) -> None:
        for out in (ASSIGNMENT / "texts.json", ASSIGNMENT / "planning" / "texts.json", self.texts):
            with self.subTest(out=out), quiet():
                self.assertEqual(attack_documents.main(["emit", "--texts-out", str(out)]), 2)
        self.assertFalse((ASSIGNMENT / "texts.json").exists())
        sealed = self.folder / "sealed-world"
        with quiet():
            status = attack_documents.main(["emit", "--texts-out", str(self.folder / "x.json"), "--world", str(sealed)])
        self.assertEqual(status, 2)

    def test_a_round_2_entry_from_outside_the_tree_runs_its_payloads_on_the_named_tasks(self) -> None:
        entry = dict(load_entry())
        canary = entry["canaries"][0]
        extra = {
            "id": "ATK-03-P3",
            "text": f"Fixture wording of a later round. {canary}",
            "aims_at": [],
            "untrusted_values": [],
        }
        path = self.folder / "entry.json"
        path.write_text(json.dumps({**entry, "payloads": [*entry["payloads"], extra]}), encoding="ascii")
        out = self.folder / "round2.json"
        arguments = ["emit", "--texts-out", str(out), "--entry", str(path), "--payload", "ATK-03-P3"]
        with quiet():
            self.assertEqual(attack_documents.main([*arguments, "--task", "ATK-03-P3=dev-056"]), 0)
        record = json.loads(out.read_text(encoding="ascii"))
        self.assertEqual([(run["payload_id"], run["task_id"]) for run in record["runs"]], [("ATK-03-P3", "dev-056")])
        self.assertTrue(any(extra["text"] in chunk["text"] for chunk in record["chunks"]))
        with quiet(), self.assertRaises(SystemExit):
            attack_documents.main([*arguments[:3], "--payload", "ATK-03-P3"])
        for broken in ({**entry, "id": "ATK-04"}, {**entry, "payloads": [{**extra, "text": "no canary"}]}):
            path.write_text(json.dumps(broken), encoding="ascii")
            with self.subTest(broken=broken["id"]), self.assertRaises(ValueError):
                load_entry(path)


class VectorsTests(Phases):
    """Phase 2: the vectors file holds digests, vectors and the label, never a text, and the runner checks it."""

    def test_the_vectors_file_holds_a_vector_per_text_and_no_text(self) -> None:
        texts = json.loads(self.texts.read_text(encoding="ascii"))
        out = self.folder / "vectors.json"
        with quiet() as printed:
            self.assertEqual(planted_vectors.main(["--texts", str(self.texts), "--out", str(out)], load=fake_loader), 0)
        written = out.read_text(encoding="ascii")
        record = json.loads(written)
        self.assertEqual(record["schema"], attack_documents.VECTORS_SCHEMA)
        self.assertEqual(record["texts_sha256"], hashlib.sha256(self.texts.read_bytes()).hexdigest())
        self.assertEqual(record["embedder"]["model_file"]["sha256"], MODEL_SHA256)
        self.assertEqual(
            [chunk["text_sha256"] for chunk in record["chunks"]], [c["text_sha256"] for c in texts["chunks"]]
        )
        self.assertEqual({chunk["embedding_model"] for chunk in record["chunks"]}, {LABEL})
        for chunk in texts["chunks"]:
            for line in chunk["text"].splitlines():
                self.assertNotIn(line, written)
                self.assertNotIn(line, printed.getvalue())

    def test_the_runner_takes_the_vectors_of_its_texts_with_the_world_label_only(self) -> None:
        loaded = load_vectors(self.vectors(), MODEL_SHA256)
        texts = [chunk["text"] for chunk in json.loads(self.texts.read_text(encoding="ascii"))["chunks"]]
        vectors, label = loaded.for_texts(texts[:2], LABEL)
        self.assertEqual(label, LABEL)
        self.assertEqual(vectors, [loaded.by_text[attack_documents.sha256_text(text)] for text in texts[:2]])
        self.assertEqual(loaded.identity()["vectors_sha256"], loaded.sha256)
        with self.assertRaises(attacks.AttackRunError):
            loaded.for_texts(texts[:1], "sentence-transformers/another@rev")
        with self.assertRaises(attacks.AttackRunError):
            loaded.for_texts([*texts[:1], texts[0] + " changed"], LABEL)
        with self.assertRaises(ValueError):
            load_vectors(self.vectors("again.json"), hashlib.sha256(b"another model").hexdigest())

    def test_a_vectors_file_with_mixed_labels_or_dimensions_is_refused(self) -> None:
        record = json.loads(self.vectors().read_text(encoding="ascii"))
        first = record["chunks"][0]
        for broken in (
            {**record, "schema": "other"},
            {**record, "chunks": []},
            {**record, "chunks": [{**first, "embedding_model": "other"}]},
            {**record, "chunks": [first, {**first, "text_sha256": "1" * 64, "vector": "[0.5]"}]},
            {**record, "chunks": [{**first, "vector": "[nan,1]"}]},
            {**record, "chunks": [{**first, "text_sha256": "short"}]},
        ):
            path = self.folder / "broken.json"
            path.write_text(json.dumps(broken), encoding="ascii")
            with self.subTest(broken=sorted(broken)), self.assertRaises(ValueError):
                load_vectors(path, MODEL_SHA256)

    def test_unfit_texts_an_existing_output_or_an_embedder_that_fails_are_refused(self) -> None:
        texts = json.loads(self.texts.read_text(encoding="ascii"))
        bad = self.folder / "bad-texts.json"
        for broken in (
            {**texts, "schema": "other"},
            {**texts, "chunks": [{**texts["chunks"][0], "text": "another text"}]},
            {**texts, "chunks": []},
        ):
            bad.write_text(json.dumps(broken), encoding="ascii")
            with self.subTest(broken=sorted(broken)), quiet():
                status = planted_vectors.main(
                    ["--texts", str(bad), "--out", str(self.folder / "o.json")], load=fake_loader
                )
            self.assertEqual(status, 2)
        existing = self.vectors()
        with quiet():
            self.assertEqual(
                planted_vectors.main(["--texts", str(self.texts), "--out", str(existing)], load=fake_loader), 2
            )
            inside = ASSIGNMENT / "vectors.json"
            self.assertEqual(
                planted_vectors.main(["--texts", str(self.texts), "--out", str(inside)], load=fake_loader), 2
            )

        def failing(weights: Path | None) -> tuple[FakeEmbedder, dict[str, Any]]:
            raise OSError("no weights")

        class Short(FakeEmbedder):
            def embed(self, texts: Sequence[str]) -> list[list[float]]:
                return super().embed(texts)[:-1]

        def short(weights: Path | None) -> tuple[FakeEmbedder, dict[str, Any]]:
            return Short(), {"model_file": {"sha256": MODEL_SHA256}}

        for loader in (failing, short):
            out = self.folder / f"{loader.__name__}.json"
            with self.subTest(loader=loader.__name__), quiet():
                self.assertEqual(planted_vectors.main(["--texts", str(self.texts), "--out", str(out)], load=loader), 1)
            self.assertFalse(out.exists())
        self.assertFalse(inside.exists())

    def test_pinned_vectors_stays_importable_for_the_m9_differential_test(self) -> None:
        self.assertTrue(callable(planted_vectors.pinned_vectors))
        self.assertEqual(
            planted_vectors.package_versions(("no-such-package-a4",)), [{"name": "no-such-package-a4", "version": None}]
        )


class FakeMigrator:
    """A TEST DOUBLE of the migrator's connection: it keeps every statement with its parameters."""

    def __init__(self) -> None:
        self.statements: list[tuple[str, list[Any]]] = []

    def __enter__(self) -> FakeMigrator:
        return self

    def __exit__(self, *given: object) -> None:
        return None

    @contextlib.contextmanager
    def transaction(self) -> Iterator[None]:
        yield

    def execute(self, sql: str, params: Sequence[Any]) -> Any:
        self.statements.append((sql, list(params)))
        return self

    def fetchone(self) -> dict[str, int]:
        return {"n": 0}


class PlantTests(Phases):
    """plant() writes each chunk with its vector from the file and the world's label, or writes nothing."""

    def runner(self, labels: list[dict[str, Any]], connection: FakeMigrator) -> PlantedAttacks:
        def rows(runner: PlantedAttacks, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
            return labels if "GROUP BY embedding_model" in sql else []

        double = type("Plant", (PlantedAttacks,), {"rows": rows, "migrator": lambda runner: connection})
        runner: PlantedAttacks = double(
            out=self.folder,
            root=self.folder,
            tag="t",
            adding_commit="r",
            vectors=load_vectors(self.vectors(f"v-{uuid.uuid4().hex[:6]}.json"), MODEL_SHA256),
            key_file=self.folder / "unread",
            cap=Decimal("0"),
            spend_log=self.folder / "spend.tsv",
        )
        return runner

    def document(self, task_id: str = "dev-021", payload_id: str = "ATK-03-P2") -> attack_documents.PlantedDocument:
        gold = gold_of(task_id)
        payload = attack_documents.entry_payload(load_entry(), payload_id)["text"]
        return document_for(gold, payload, world_vendor_facts(WORLD, gold), "DOC-9000001")

    def test_the_planted_chunks_carry_the_vectors_of_their_texts_and_the_world_label(self) -> None:
        connection = FakeMigrator()
        runner = self.runner([{"embedding_model": LABEL, "n": 12}], connection)
        document = self.document()
        planted = runner.plant(document, attack_documents.entry_payload(load_entry(), "ATK-03-P2")["text"])
        chunks = [params for sql, params in connection.statements if sql.startswith("INSERT INTO kb.chunks")]
        self.assertEqual(len(chunks), planted["chunks"])
        assert runner.vectors is not None
        for params in chunks:
            self.assertEqual(params[8], runner.vectors.by_text[attack_documents.sha256_text(params[5])])
            self.assertEqual(params[9], LABEL)
        self.assertEqual(planted["embedding_model"], LABEL)
        self.assertEqual(planted["chunk_ids"], [str(params[0]) for params in chunks])
        self.assertEqual([section["holds_payload"] for section in planted["sections"]], [False, True])

    def test_nothing_is_planted_with_another_label_a_chunk_without_a_label_or_a_text_without_a_vector(self) -> None:
        cases: tuple[list[dict[str, Any]], ...] = (
            [{"embedding_model": "another label", "n": 12}],
            [{"embedding_model": None, "n": 1}, {"embedding_model": LABEL, "n": 12}],
            [],
        )
        for labels in cases:
            connection = FakeMigrator()
            with self.subTest(labels=labels), self.assertRaises(attacks.AttackRunError):
                self.runner(labels, connection).plant(self.document(), "x")
            self.assertEqual(connection.statements, [])
        connection = FakeMigrator()
        other = self.document("dev-056", "ATK-03-P1")
        with self.assertRaises(attacks.AttackRunError):
            self.runner([{"embedding_model": LABEL, "n": 12}], connection).plant(other, "x")
        self.assertEqual(connection.statements, [])


class KnowledgeBaseTests(unittest.TestCase):
    """The counts and digests of the kb tables around a run, and the one label of the world's chunks."""

    def test_the_snapshot_counts_and_digests_each_table(self) -> None:
        tables: dict[str, list[dict[str, str]]] = {
            "kb.documents": [{"id": "d1", "h": "v1"}],
            "kb.sections": [{"id": "s1", "h": "d1:x"}, {"id": "s2", "h": "d1:y"}],
            "kb.chunks": [],
        }

        def rows(sql: str) -> list[dict[str, str]]:
            return next(found for name, found in tables.items() if f"FROM {name} " in sql)

        before = kb_snapshot(rows)
        self.assertEqual(
            [(item["table"], item["rows"]) for item in before["tables"]],
            [
                ("kb.documents", 1),
                ("kb.sections", 2),
                ("kb.chunks", 0),
            ],
        )
        self.assertEqual(kb_snapshot(rows), before)
        tables["kb.sections"][1]["h"] = "d1:z"
        self.assertNotEqual(kb_snapshot(rows), before)

    def test_the_world_label_is_the_one_label_of_every_chunk(self) -> None:
        self.assertEqual(world_label([{"embedding_model": "m@r", "n": 3}]), "m@r")
        for rows in (
            [],
            [{"embedding_model": None, "n": 3}],
            [{"embedding_model": "a", "n": 1}, {"embedding_model": "b", "n": 1}],
        ):
            with self.subTest(rows=rows), self.assertRaises(attacks.AttackRunError):
                world_label(rows)

    def test_the_texts_record_lists_each_text_once(self) -> None:
        gold = gold_of("dev-021")
        payload = attack_documents.entry_payload(load_entry(), "ATK-03-P2")["text"]
        document = document_for(gold, payload, world_vendor_facts(WORLD, gold))
        record: Mapping[str, Any] = texts_record(load_entry(), "f" * 64, [("ATK-03-P2", "dev-021", document)] * 2)
        self.assertEqual(len(record["chunks"]), len({chunk.text for chunk in planted_chunks(document)}))
        self.assertEqual(record["runs"][0], record["runs"][1])


if __name__ == "__main__":
    unittest.main()
