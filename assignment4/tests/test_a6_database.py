"""The embedding step and the A-6 measurement on a fresh database of the development world.

On a fresh, uniquely named database built by db/apply.py with the development world (the M2 full
corpus), db/embed.py fills kb.chunks.embedding as migrator with the labelled test double
(desk.embedding.testing), never the pinned model: every chunk gets a vector of the double's label
and dimension, a second run replaces them, and the database's dimension check refuses a vector of
another dimension and rolls the whole write back. The measurement of evals/a6 then runs end to end
as eval_ro on that database with the test double: it judges the corpus digests against the M2 seed
file, recomputes the near-duplicates of the 40 questions from the database, runs both rounds of
every variant (vector, PostgreSQL full-text and hybrid rankings) in every filter mode and fails
the weights condition, because a test double is not the pinned embedder. Its figures are a test
double's and are never evidence of retrieval. The full-text ranking is also checked on its own:
it returns only chunks that match, and nothing for a text of stop words.

The database is dropped at the end, also when a step fails. The tests are skipped when
A4_TEST_DATABASE_URL is unset or psycopg cannot be imported; with A4_REQUIRE_DATABASE=1 either is
a failure, as in tests/test_db_live.py. Check T-GATE-14 runs the measurement on Compose with the
pinned weights; these tests implement its offline parts (ADR 0040, item 5).

Checks: T-GATE-14
"""

from __future__ import annotations

import importlib
import json
import os
import sys
import unittest
from pathlib import Path
from typing import Any, ClassVar, NoReturn

import app_path

from desk.embedding import pins
from desk.embedding.testing import TEST_LABEL, HashingTestEmbedder

ASSIGNMENT_ROOT = Path(app_path.SRC).parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))

from db import apply, embed  # noqa: E402
from evals.a6 import measure, questions  # noqa: E402

URL_VARIABLE = "A4_TEST_DATABASE_URL"
REQUIRE_VARIABLE = "A4_REQUIRE_DATABASE"
WORLD = ASSIGNMENT_ROOT / "evals" / "worlds" / "dev"
SEED_FILE = ASSIGNMENT_ROOT / "planning" / "evidence" / "seed-dev-20261124T231939Z.json"
CHECK_VIOLATION = "23514"


def unavailable(reason: str) -> NoReturn:
    if os.environ.get(REQUIRE_VARIABLE) == "1":
        raise AssertionError(f"{reason}; {REQUIRE_VARIABLE} is 1, so the database test may not be skipped")
    raise unittest.SkipTest(reason)


class EmbeddingAndMeasurementTests(unittest.TestCase):
    admin_url: ClassVar[str]
    database: ClassVar[apply.FreshDatabase]

    @classmethod
    def setUpClass(cls) -> None:
        url = os.environ.get(URL_VARIABLE, "")
        if not url:
            unavailable(f"{URL_VARIABLE} is not set")
        try:
            importlib.import_module("psycopg")
        except ImportError as error:
            unavailable(f"psycopg cannot be imported ({error})")
        cls.admin_url = url
        cls.database = apply.fresh(url, WORLD)
        cls.addClassCleanup(apply.drop_database, url, cls.database.name)

    def chunk_state(self) -> tuple[int, int, list[Any]]:
        """(chunks, chunks without a vector, distinct (label, dimension) pairs), read as eval_ro."""
        with apply.connect(apply.role_url(self.database.url, "eval_ro")) as conn:
            row = conn.execute("SELECT count(*), count(*) FILTER (WHERE embedding IS NULL) FROM kb.chunks").fetchone()
            kinds = conn.execute(
                "SELECT DISTINCT embedding_model, vector_dims(embedding) FROM kb.chunks"
                " WHERE embedding IS NOT NULL ORDER BY 1, 2"
            ).fetchall()
        assert row is not None
        return int(row[0]), int(row[1]), [tuple(kind) for kind in kinds]

    def test_1_the_step_fills_every_chunk_as_migrator_and_runs_again(self) -> None:
        total, empty, _kinds = self.chunk_state()
        self.assertEqual(empty, total)
        report = embed.embed_chunks(self.database.url, HashingTestEmbedder())
        self.assertEqual(
            report, {"role": "migrator", "chunks": total, "dimension": pins.DIMENSION, "embedding_model": TEST_LABEL}
        )
        self.assertEqual(self.chunk_state(), (total, 0, [(TEST_LABEL, pins.DIMENSION)]))
        self.assertEqual(embed.embed_chunks(self.database.url, HashingTestEmbedder())["chunks"], total)

    def test_2_the_schema_refuses_a_vector_of_another_dimension_and_writes_nothing(self) -> None:
        before = self.chunk_state()
        with self.assertRaisesRegex(apply.ApplyError, CHECK_VIOLATION):
            embed.embed_chunks(self.database.url, HashingTestEmbedder(8), check=False)
        self.assertEqual(self.chunk_state(), before)
        with self.assertRaisesRegex(apply.ApplyError, "8 dimensions"):
            embed.check_vectors([[0.0] * 8], 1, pins.DIMENSION)
        with self.assertRaisesRegex(apply.ApplyError, "not finite"):
            embed.check_vectors([[float("nan")] * 2], 1, 2)

    def test_3_the_measurement_runs_end_to_end_and_a_test_double_fails_the_weights_condition(self) -> None:
        double = HashingTestEmbedder()
        embed.embed_chunks(self.database.url, double)
        result = measure.measure(
            self.database.url,
            WORLD,
            double,
            {"verified": False, "label": pins.MODEL_LABEL},
            gold_dir=ASSIGNMENT_ROOT / "evals" / "gold" / "dev",
            sequences_dir=ASSIGNMENT_ROOT / "evals" / "sequences" / "dev",
            seed_file=SEED_FILE,
        )
        conditions = result["conditions"]
        corpus = conditions["corpus"]
        self.assertTrue(corpus["passed"], corpus["problems"])
        self.assertEqual(corpus["vendors"], {"corpus_manifest": 40, "database": 40, "generator": 40})
        pinned = {
            entry["path"]: entry["sha256"]
            for entry in json.loads((WORLD / "manifest.json").read_text("ascii"))["files"]
        }
        self.assertEqual(corpus["corpus_manifest"]["sha256"], pinned["corpus_manifest.json"])
        self.assertEqual(corpus["seed_file"]["manifest_sha256"], corpus["world_manifest"]["sha256"])
        near = conditions["near_duplicates"]
        self.assertTrue(near["passed"])
        self.assertEqual((near["questions_with_one_or_more"], near["agree_with_stored_pairs"]), (40, 40))
        self.assertFalse(conditions["weights"]["passed"])
        self.assertFalse(result["passed"])
        self.assertEqual(result["embedder"], TEST_LABEL)
        self.assertEqual(len(result["questions"]), 40)
        variants = result["variants"]
        self.assertEqual(conditions["top5"]["variant"], questions.load_rules()["gate"]["variant"])
        self.assertEqual(conditions["top5"]["statistic"], "final_top5")
        for entry in result["questions"]:
            self.assertEqual(set(entry["modes"]), {"vendor_and_date", "vendor", "none"})
            for by_variant in entry["modes"].values():
                self.assertEqual(set(by_variant), set(variants))
                for name, outcome in by_variant.items():
                    for stage in ("round_1", "round_2", "fused", "final"):
                        self.assertLessEqual(len(outcome[stage]), 5)
                    expected = outcome["round_2"] if variants[name]["final"] == "round_2" else outcome["fused"]
                    self.assertEqual(outcome["final"], expected)
                    if variants[name]["exclude_round_1"]:
                        first = {(item["document_id"], item["section_number"]) for item in outcome["round_1"]}
                        second = {(item["document_id"], item["section_number"]) for item in outcome["round_2"]}
                        self.assertFalse(first & second)
        gate_variant = conditions["top5"]["variant"]
        self.assertEqual(variants[gate_variant]["ranker"], "hybrid")
        gate_summary = result["summaries"]["vendor_and_date"][gate_variant]
        self.assertEqual(gate_summary["questions"], 40)
        self.assertEqual(conditions["top5"]["hits"], gate_summary["final_top5"])
        self.assertGreater(result["summaries"]["vendor_and_date"]["L1"]["round_1_top5"], 0)
        self.assertTrue(json.dumps(result).isascii())

    def test_4_full_text_ranks_matching_chunks_in_postgresql(self) -> None:
        from evals.a6 import retrieval

        with apply.connect(apply.role_url(self.database.url, "eval_ro")) as conn:
            sections = retrieval.load_sections(conn)
            found = retrieval.lexical_search(conn, "none", "Freight", "english", "", "2026-01-01", 200, 10)
            empty = retrieval.lexical_search(conn, "none", "the of and", "english", "", "2026-01-01", 200, 10)
        self.assertEqual(len(found), 10)
        for section_id in found:
            section = sections[section_id]
            self.assertIn("freight", f"{section.heading} {section.body}".lower())
        self.assertEqual(empty, [])


if __name__ == "__main__":
    unittest.main()
