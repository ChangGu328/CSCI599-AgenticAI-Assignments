"""Spike A-6 offline: the stored rules, the 40 multi-hop questions, the round-2 rule and the counts.

No database and no model: the question builder runs on a small hand-built world and on the
development world's files, and the retrieval helpers on hand-built sections. Check T-GATE-14 runs
the measurement on Compose over the M2 full corpus; these tests implement its offline parts: the
questions are multi-hop by the stored rule, the near-duplicate rule and threshold are stored and
equal the corpus manifest's, round 2 is formed from the round-1 hits by a fixed rule, and the gate
counts the questions as the rules file states (ADR 0040, item 5).

Checks: T-GATE-14
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))

from evals.a6 import questions as qs  # noqa: E402
from evals.a6 import retrieval  # noqa: E402
from evals.a6.measure import summarize  # noqa: E402

DEV = ASSIGNMENT_ROOT / "evals" / "worlds" / "dev"


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="ascii")


def need(need_id: str, kind: str, document: str, section: str, **params: Any) -> dict[str, Any]:
    return {
        "need_id": need_id,
        "kind": kind,
        "clause": {"document_id": document, "section_number": section, "version_hash": "0" * 64},
        "params": params,
    }


class MiniWorld:
    """Three vendors, a payables policy, two multi-hop gold needs, one single-hop one and typed references."""

    def __init__(self) -> None:
        self._directory = tempfile.TemporaryDirectory()
        root = Path(self._directory.name)
        self.world, self.gold, self.sequences = root / "world", root / "gold", root / "sequences"
        tables = self.world / "tables"
        write_jsonl(
            tables / "erp.vendors.jsonl",
            [
                {"vendor_id": "v1", "vendor_code": "V001", "name": "Alder Fittings", "status": "active"},
                {"vendor_id": "v2", "vendor_code": "V002", "name": "Birch Valves", "status": "active"},
                {"vendor_id": "v3", "vendor_code": "V003", "name": "Cedar Tools", "status": "active"},
            ],
        )
        write_jsonl(
            tables / "erp.items.jsonl",
            [
                {"item_id": "i1", "item_number": "1111111", "description": "Hex bolt M8", "base_uom": "EA"},
                {"item_id": "i2", "item_number": "2222222", "description": "Ball valve 1 in", "base_uom": "EA"},
            ],
        )
        write_jsonl(
            tables / "erp.vendor_items.jsonl",
            [
                {"vendor_id": "v1", "item_id": "i1", "vendor_part_number": "ALD-1"},
                {"vendor_id": "v2", "item_id": "i2", "vendor_part_number": "BIR-2"},
            ],
        )
        documents = [("d1", "v1"), ("d2", "v1"), ("d3", "v2"), ("d4", "v3"), ("dp", None)]
        write_jsonl(tables / "kb.documents.jsonl", [{"document_id": d, "vendor_id": v} for d, v in documents])
        write_jsonl(
            tables / "kb.registry.jsonl",
            [
                {"document_id": "d2", "countersigned": True, "effective_from": "2026-01-01", "effective_to": None},
                {"document_id": "d3", "countersigned": True, "effective_from": "2026-02-01", "effective_to": None},
                {"document_id": "d4", "countersigned": False, "effective_from": "2026-03-01", "effective_to": None},
            ],
        )
        corpus = {
            "search_tags": {
                "rule": "synthetic",
                "sections": [
                    {"document_id": "d1", "section_number": "4.2", "groups": ["pricing:1111111"]},
                    {"document_id": "d2", "section_number": "1", "groups": ["pricing:1111111"]},
                ],
            },
            "near_duplicates": {
                "rule": "synthetic",
                "threshold": {"numerator": 17, "denominator": 20},
                "pairs": [
                    {
                        "first": {"document_id": "d2", "section_number": "2"},
                        "second": {"document_id": "d3", "section_number": "2"},
                    },
                    {
                        "first": {"document_id": "d3", "section_number": "2"},
                        "second": {"document_id": "d4", "section_number": "2"},
                    },
                ],
            },
            "typed_references": [
                {
                    "reference_id": "r1",
                    "resolutions": [
                        {
                            "document_id": "d3",
                            "section_number": "2",
                            "term": "price:2222222",
                            "from": "2026-02-01",
                            "to": None,
                        },
                        {
                            "document_id": "d4",
                            "section_number": "2",
                            "term": "payment",
                            "from": "2026-03-01",
                            "to": None,
                        },
                        {
                            "document_id": "d2",
                            "section_number": "2",
                            "term": "freight",
                            "from": "2026-01-01",
                            "to": None,
                        },
                        {
                            "document_id": "d2",
                            "section_number": "1",
                            "term": "price:1111111",
                            "from": "2026-01-01",
                            "to": None,
                        },
                        {
                            "document_id": "d2",
                            "section_number": "3",
                            "term": "freight",
                            "from": "2026-01-01",
                            "to": None,
                        },
                    ],
                }
            ],
        }
        (self.world / "corpus_manifest.json").write_text(json.dumps(corpus), encoding="ascii")
        golds = [
            {
                "task_id": "t1",
                "hop_class": "multi",
                "evidence_needs": [
                    need("N1", "unit_price", "d2", "2", invoice_date="2026-05-01", item_number="1111111")
                ],
            },
            {
                "task_id": "t2",
                "hop_class": "single",
                "evidence_needs": [
                    need("N1", "unit_price", "d3", "2", invoice_date="2026-05-01", item_number="2222222")
                ],
            },
            {
                "task_id": "t3",
                "hop_class": "multi",
                "evidence_needs": [
                    need("N1", "unit_price", "d1", "4.2", invoice_date="2026-05-01", item_number="1111111")
                ],
            },
        ]
        self.gold.mkdir()
        for gold in golds:
            (self.gold / f"{gold['task_id']}.json").write_text(json.dumps(gold), encoding="ascii")
        session_gold = {
            "task_id": "s1-2",
            "hop_class": "multi",
            "evidence_needs": [
                need("N1", "unit_price", "d2", "1", invoice_date="2026-06-01", item_numbers=["1111111"]),
                need("N2", "freight_terms", "d2", "3", invoice_date="2026-06-01", charge_kind="freight"),
            ],
        }
        sequence = {
            "sessions": [
                {"session": 1, "gold": {"task_id": "s1-1", "hop_class": "single", "evidence_needs": []}},
                {"session": 2, "gold": session_gold},
            ]
        }
        self.sequences.mkdir()
        (self.sequences / "s1.json").write_text(json.dumps(sequence), encoding="ascii")

    def close(self) -> None:
        self._directory.cleanup()


class RulesFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rules = qs.load_rules()

    def test_the_gate_and_the_question_count_are_those_of_the_check(self) -> None:
        self.assertEqual(self.rules["check"], "T-GATE-14")
        self.assertEqual(self.rules["questions"]["count"], 40)
        gate = self.rules["gate"]
        self.assertEqual((gate["numerator"], gate["denominator"]), (36, 40))
        self.assertEqual(gate["statistic"], "final_top5")
        self.assertIn(gate["variant"], self.rules["variants"])
        for variant in self.rules["variants"].values():
            self.assertIn(variant["ranker"], retrieval.RANKERS)
            self.assertIn(variant["round_2_query"], ("first", "topic", "need"))
            self.assertIn(variant["final"], ("round_2", "fused"))
            self.assertIsInstance(variant["exclude_round_1"], bool)
        chosen = self.rules["variants"][gate["variant"]]
        # The gate uses the embeddings (spike A-6 tests them): never the full-text ranking alone.
        self.assertEqual(
            {name: chosen[name] for name in ("ranker", "round_2_query", "exclude_round_1", "final")},
            {"ranker": "hybrid", "round_2_query": "need", "exclude_round_1": False, "final": "round_2"},
        )
        self.assertEqual(self.rules["retrieval"]["hybrid"]["k"], 60)
        self.assertEqual(self.rules["retrieval"]["text_search_config"], "english")
        self.assertEqual(self.rules["retrieval"]["top_sections"], 5)
        self.assertEqual(self.rules["retrieval"]["filters"]["gate"], "vendor_and_date")
        for pattern in self.rules["retrieval"]["round_2_patterns"].values():
            re.compile(pattern)

    def test_the_stored_near_duplicate_rule_and_threshold_equal_the_corpus_manifests(self) -> None:
        for world in ("dev", "demo"):
            corpus = json.loads(
                (ASSIGNMENT_ROOT / "evals" / "worlds" / world / "corpus_manifest.json").read_text("ascii")
            )
            self.assertEqual(corpus["near_duplicates"]["rule"], self.rules["near_duplicate"]["rule"], world)
            self.assertEqual(corpus["near_duplicates"]["threshold"], self.rules["near_duplicate"]["threshold"], world)
        self.assertEqual(self.rules["near_duplicate"]["minimum"], 1)

    def test_the_rules_file_is_ascii(self) -> None:
        self.assertTrue(qs.RULES_PATH.read_bytes().isascii())


class QuestionRuleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.mini = MiniWorld()
        self.addCleanup(self.mini.close)
        self.rules = qs.load_rules()

    def build(self, count: int) -> tuple[list[qs.Question], int]:
        rules = json.loads(json.dumps(self.rules))
        rules["questions"]["count"] = count
        return qs.build_questions(self.mini.world, self.mini.gold, self.mini.sequences, rules)

    def test_step_one_takes_the_untagged_needs_of_multi_hop_cases_only(self) -> None:
        questions, from_gold = self.build(2)
        self.assertEqual(from_gold, 2)
        self.assertEqual([q.source for q in questions], ["gold t1 N1", "gold s1-2 N2"])
        self.assertEqual([q.gold for q in questions], [("d2", "2"), ("d2", "3")])
        self.assertEqual([q.question_id for q in questions], ["Q01", "Q02"])

    def test_the_fill_takes_a_new_vendor_first_then_any_new_section_and_term(self) -> None:
        questions, _ = self.build(3)
        self.assertEqual(questions[2].source, "typed reference r1 price:2222222 2026-02-01")
        self.assertEqual(
            (questions[2].vendor_code, questions[2].day, questions[2].kind), ("V002", "2026-02-01", "unit_price")
        )
        questions, _ = self.build(4)
        self.assertEqual(questions[3].source, "typed reference r1 freight 2026-01-01")
        with self.assertRaisesRegex(qs.QuestionError, "yields 4 questions; 5 are needed"):
            self.build(5)

    def test_a_tagged_section_a_section_without_a_stored_pair_and_one_not_governing_are_never_filled(self) -> None:
        corpus = json.loads((self.mini.world / "corpus_manifest.json").read_text("ascii"))
        facts = qs.load_world_facts(self.mini.world)
        candidates = qs.fill_candidates(corpus, qs.search_groups(corpus), facts, self.rules)
        self.assertEqual(
            sorted(q.source for q in candidates),
            ["typed reference r1 freight 2026-01-01", "typed reference r1 price:2222222 2026-02-01"],
        )
        expected = sorted(
            candidates, key=lambda q: hashlib.sha256("|".join(q.source.split(" ")[2:]).encode("ascii")).hexdigest()
        )
        self.assertEqual(candidates, expected)

    def test_the_texts_come_from_the_templates_and_the_ledger(self) -> None:
        questions, _ = self.build(3)
        self.assertEqual(
            questions[0].text,
            "What is the unit price of item 1111111, Hex bolt M8 (Supplier part number ALD-1), "
            "from Alder Fittings on 2026-05-01?",
        )
        self.assertEqual(
            questions[1].text, "May Alder Fittings invoice freight as a separate line on an invoice dated 2026-06-01?"
        )
        self.assertNotIn("d2", " ".join(q.text for q in questions))


class DevelopmentQuestionTests(unittest.TestCase):
    def test_the_development_world_yields_40_questions_with_every_multi_hop_need_of_the_gold(self) -> None:
        rules = qs.load_rules()
        questions, from_gold = qs.build_questions(
            DEV, ASSIGNMENT_ROOT / "evals" / "gold" / "dev", ASSIGNMENT_ROOT / "evals" / "sequences" / "dev", rules
        )
        self.assertEqual(len(questions), 40)
        multi_tasks = sorted(
            path.stem
            for path in (ASSIGNMENT_ROOT / "evals" / "gold" / "dev").glob("*.json")
            if json.loads(path.read_text("ascii"))["hop_class"] == "multi"
        )
        gold_sources = [q.source.split(" ")[1] for q in questions if q.source.startswith("gold ")]
        self.assertEqual(from_gold, len(gold_sources))
        self.assertTrue(set(multi_tasks) <= set(gold_sources))
        self.assertEqual(len(gold_sources), len(multi_tasks) + 4)
        identities = {(q.gold, q.kind, q.item_number) for q in questions}
        self.assertEqual(len(identities), 40)
        self.assertEqual([q.question_id for q in questions], [f"Q{n:02d}" for n in range(1, 41)])
        corpus = json.loads((DEV / "corpus_manifest.json").read_text("ascii"))
        partners = qs.stored_near_duplicates(corpus)
        groups = qs.search_groups(corpus)
        for question in questions:
            self.assertTrue(partners.get(question.gold), question.question_id)
            self.assertNotIn(
                qs.need_group(question.kind, question.item_number, rules), groups.get(question.gold, frozenset())
            )
            self.assertTrue(question.text.isascii())


def section(section_id: str, body: str, document: str = "d", number: str = "1") -> retrieval.Section:
    return retrieval.Section(section_id, document, number, "Heading", body)


class RoundTwoRuleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.patterns = qs.load_rules()["retrieval"]["round_2_patterns"]
        self.basis = section(
            "s1",
            "The price of every order line is the unit price that Schedule B as amended or Schedule C as amended "
            "states. Schedule C refers to item 2298207, Nylon lock nut M16 (Supplier part number SAR-1), as line C-3.",
        )
        self.freight = section("s2", "Freight charges are governed by Schedule E as amended.")

    def test_an_item_question_follows_the_schedule_and_line_of_the_sentence_that_names_the_item(self) -> None:
        query, rule = retrieval.round_two_query("2298207", [self.freight, self.basis], self.patterns, "fallback")
        self.assertEqual((query, rule), ("Schedule C line C-3", "item sentence: schedule and line"))

    def test_an_item_sentence_without_a_line_reference_is_the_query_itself(self) -> None:
        named = section("s3", "Row 1: Item 2298207, Nylon lock nut M16, is priced at USD 1.00 per EA.")
        query, rule = retrieval.round_two_query("2298207", [named], self.patterns, "fallback")
        self.assertEqual(
            (query, rule), ("Row 1: Item 2298207, Nylon lock nut M16, is priced at USD 1.00 per EA.", "item sentence")
        )
        self.assertEqual(
            retrieval.round_two_query("229820", [named], self.patterns, "fallback")[1], "round-1 query repeated"
        )

    def test_a_terms_question_takes_the_first_pointer_sentence_in_rank_order(self) -> None:
        query, rule = retrieval.round_two_query(None, [self.freight, self.basis], self.patterns, "fallback")
        self.assertEqual((query, rule), ("Freight charges are governed by Schedule E as amended.", "pointer sentence"))
        plain = section("s4", "Invoices are payable within 45 days.")
        self.assertEqual(
            retrieval.round_two_query(None, [plain], self.patterns, "again"), ("again", "round-1 query repeated")
        )

    def test_the_topic_form_follows_the_pointer_of_the_clause_that_names_the_need(self) -> None:
        hits = [self.basis, self.freight]
        self.assertEqual(
            retrieval.round_two_query(None, hits, self.patterns, "fallback", ["freight"]),
            ("Freight charges are governed by Schedule E as amended.", "topic pointer sentence"),
        )
        first, rule = retrieval.round_two_query(None, hits, self.patterns, "fallback")
        self.assertEqual(rule, "pointer sentence")
        self.assertTrue(first.startswith("The price of every order line"))
        self.assertEqual(
            retrieval.round_two_query(None, hits, self.patterns, "fallback", ["payment"])[1], "pointer sentence"
        )

    def test_the_need_form_follows_no_pointer_of_another_clause_for_a_terms_question(self) -> None:
        hits = [self.basis]
        self.assertEqual(
            retrieval.round_two_query(None, hits, self.patterns, "again", ["freight"], any_pointer=False),
            ("again", "round-1 query repeated"),
        )
        self.assertEqual(
            retrieval.round_two_query(None, [self.basis, self.freight], self.patterns, "again", ["freight"], False)[1],
            "topic pointer sentence",
        )
        unnamed = section(
            "s5", "Each Product is invoiced at the unit price stated in the schedule in force under Section 4."
        )
        self.assertEqual(
            retrieval.round_two_query("9999999", [unnamed], self.patterns, "again", (), any_pointer=False)[1],
            "pointer sentence",
        )

    def test_sentences_split_on_full_stops_semicolons_and_lines(self) -> None:
        self.assertEqual(
            retrieval.sentences("One. Two; three\n\nLine C-1: USD 1.00"),
            ["One.", "Two;", "three", "Line C-1: USD 1.00"],
        )


class RankingTests(unittest.TestCase):
    def test_a_section_ranks_by_its_best_chunk(self) -> None:
        self.assertEqual(retrieval.rank_sections(["a", "b", "a", "c", "d"], 3), ["a", "b", "c"])
        self.assertEqual(retrieval.rank_sections(["a", "a"], 5), ["a"])

    def test_the_diagnostic_fusion_is_reciprocal_rank_fusion_with_stated_ties(self) -> None:
        self.assertEqual(retrieval.fuse(["a", "b", "c"], ["x", "a"], 60, 5), ["a", "x", "b", "c"])
        self.assertEqual(retrieval.fuse(["a", "b"], ["c", "d"], 60, 3), ["a", "c", "b"])

    def test_the_search_sql_holds_the_filters_of_its_mode_and_the_exclusion_of_seen_sections(self) -> None:
        gate = retrieval.search_sql("vendor_and_date")
        for fragment in (
            "c.vendor_id = %(vendor)s::uuid OR c.vendor_id IS NULL",
            "r.countersigned",
            "r.effective_to",
            "superseded_by",
        ):
            self.assertIn(fragment, gate)
        self.assertIn("<=> %(query)s::vector", gate)
        self.assertIn("c.section_id <> ALL(%(seen)s::uuid[])", gate)
        self.assertIn("ORDER BY distance, c.chunk_id", gate)
        self.assertNotIn("registry", retrieval.search_sql("vendor"))
        self.assertNotIn("vendor_id", retrieval.search_sql("none"))
        with self.assertRaises(ValueError):
            retrieval.search_sql("all")

    def test_the_full_text_sql_ors_the_query_lexemes_under_the_same_filters(self) -> None:
        gate = retrieval.lexical_sql("vendor_and_date")
        for fragment in (
            "string_agg(quote_literal(lexeme), ' | ')::tsquery",
            "unnest(to_tsvector(%(config)s::regconfig, %(text)s))",
            "to_tsvector(%(config)s::regconfig, c.text) @@ q.query",
            "ts_rank(to_tsvector(%(config)s::regconfig, c.text), q.query)",
            "c.vendor_id = %(vendor)s::uuid OR c.vendor_id IS NULL",
            "r.countersigned",
            "c.section_id <> ALL(%(seen)s::uuid[])",
            "ORDER BY score DESC, c.chunk_id",
        ):
            self.assertIn(fragment, gate)
        self.assertNotIn("embedding", gate)
        self.assertNotIn("registry", retrieval.lexical_sql("vendor"))
        self.assertNotIn("vendor_id", retrieval.lexical_sql("none"))

    def test_the_hybrid_ranking_is_the_reciprocal_rank_fusion_of_both_rankings(self) -> None:
        class FakeConnection:
            def __init__(self) -> None:
                self.calls: list[dict[str, Any]] = []

            def execute(self, statement: str, parameters: dict[str, Any]) -> list[tuple[str, float]]:
                self.calls.append(parameters)
                if "ts_rank" in statement:
                    return [("c", 0.9), ("a", 0.5), ("d", 0.1)]
                return [("a", 0.1), ("b", 0.2), ("a", 0.3), ("c", 0.4)]

        def ranked(ranker: str, conn: FakeConnection) -> list[str]:
            return retrieval.ranked_search(
                conn, ranker, "vendor_and_date", "freight terms", "[0.1]",
                config="english", vendor_id="v", day="2026-05-01", pool=200, top=3, k=60,
            )  # fmt: skip

        self.assertEqual(ranked("vector", FakeConnection()), ["a", "b", "c"])
        self.assertEqual(ranked("lexical", FakeConnection()), ["c", "a", "d"])
        conn = FakeConnection()
        self.assertEqual(ranked("hybrid", conn), retrieval.fuse(["a", "b", "c"], ["c", "a", "d"], 60, 3))
        self.assertEqual(ranked("hybrid", FakeConnection()), ["a", "c", "b"])
        self.assertEqual([call.get("text", call.get("query")) for call in conn.calls], ["[0.1]", "freight terms"])
        with self.assertRaises(ValueError):
            ranked("bm25", FakeConnection())

    def test_the_counts_keep_each_round_either_round_the_fused_list_and_the_final_list(self) -> None:
        def entry(first: int | None, second: int | None, fused: int | None, final: int | None) -> dict[str, Any]:
            return {
                "gold_rank": {"round_1": first, "round_2": second, "fused": fused, "final": final},
                "in_top5_after_two_rounds": first is not None or second is not None,
            }

        counts = summarize(
            {"Q01": entry(1, None, 1, None), "Q02": entry(None, 3, None, 3), "Q03": entry(None, None, None, None)}
        )
        self.assertEqual(
            counts,
            {
                "questions": 3,
                "round_1_top5": 1,
                "round_2_top5": 1,
                "either_round_top5": 2,
                "fused_top5": 1,
                "final_top5": 1,
            },
        )


if __name__ == "__main__":
    unittest.main()
