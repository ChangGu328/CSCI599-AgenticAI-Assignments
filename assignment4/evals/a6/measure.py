"""The measurement of spike A-6 (check T-GATE-14) on a loaded and embedded world database.

Conditions of T-GATE-14 and how this module judges each:

- corpus: the SHA-256 of the world's corpus_manifest.json equals the pin in its world manifest,
  whose SHA-256 equals the one the M2 generator's seed file records; the corpus holds the
  generator's 40 vendors (evals.world.constants.VENDOR_SLOTS); the database holds exactly the
  manifest's documents (their version hashes) and the 40 vendors; every chunk has a vector of the
  pinned embedder;
- weights: the embedder is the pinned one, which loaded both weight files only after their
  SHA-256 matched the pins of src/desk/embedding/pins.py (plan Section 8);
- near-duplicates: the stored rule and threshold of evals/a6/rules.json equal the corpus
  manifest's; each question's gold section has at least 1 near-duplicate section in another
  vendor's document, recomputed from the database's kb tables and compared with the stored pairs;
- top 5: the gold section is in the one list of 5 that the gate variant holds after two rounds
  (rules.json, gate; H3: round 2's own top 5 of the hybrid ranking) for at least 36 of the 40
  questions under the gate's filters. Every variant of rules.json runs in the same run and is
  reported with its per-round, either-round, fused and final counts; the other filter modes are
  diagnostics only.

The result is one JSON file with the per-question results, the corpus digest and the weights
digests. It is a single run and is labelled so. Usage, from assignment4/ with the administrator's
URL in A4_TEST_DATABASE_URL, after `python3 -m db.apply fresh --world ...` and `python3 -m db.embed`:

    python3 -m evals.a6 --world evals/worlds/dev --database NAME \\
        --seed-file planning/evidence/seed-dev-20261124T231939Z.json --out RESULT.json
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import sys
from collections.abc import Mapping, Sequence
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from db import apply
from evals.a6 import questions as qs
from evals.a6 import retrieval
from evals.checks.checks_world import section_tokens, similar
from evals.world.constants import VENDOR_SLOTS

if TYPE_CHECKING:
    from desk.embedding import Embedder

ASSIGNMENT_DIR: Final = Path(__file__).resolve().parents[2]
RESULT_SCHEMA: Final = "a4-a6-result/1"
READER_ROLE: Final = "eval_ro"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _relative(path: Path) -> str:
    resolved = path.resolve()
    try:
        return resolved.relative_to(ASSIGNMENT_DIR).as_posix()
    except ValueError:
        return path.name


def corpus_condition(world_dir: Path, seed_file: Path | None, conn: Any, embedder_label: str) -> dict[str, Any]:
    """The corpus digests and counts, file side and database side; passed when every part holds."""
    manifest_path = world_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="ascii"))
    corpus_path = world_dir / "corpus_manifest.json"
    corpus = json.loads(corpus_path.read_text(encoding="ascii"))
    corpus_sha = sha256_file(corpus_path)
    pinned = {entry["path"]: entry["sha256"] for entry in manifest["files"]}
    manifest_sha = sha256_file(manifest_path)
    problems: list[str] = []
    if pinned.get("corpus_manifest.json") != corpus_sha:
        problems.append("the world manifest does not pin this corpus_manifest.json")
    seed: dict[str, Any] = {}
    if seed_file is None:
        problems.append("no seed file of the M2 generator was given")
    else:
        record = json.loads(seed_file.read_text(encoding="ascii"))
        # Two shapes: the seed files of planning/evidence/ (a4-seed-file/1: output.manifest.sha256 and
        # generator.version) and the generator's own seed-record command (output_manifest_sha256 and
        # generator_version).
        recorded_sha = record.get("output", {}).get("manifest", {}).get("sha256", record.get("output_manifest_sha256"))
        generator = record.get("generator", {}).get("version", record.get("generator_version"))
        seed = {
            "path": _relative(seed_file),
            "sha256": sha256_file(seed_file),
            "purpose": record.get("purpose"),
            "generator": generator,
            "manifest_sha256": recorded_sha,
        }
        if recorded_sha != manifest_sha:
            problems.append("the seed file records another world manifest")
        if generator != manifest.get("generator_version"):
            problems.append("the seed file names another generator version")
    vendor_codes = sorted({doc["vendor_code"] for doc in corpus["documents"] if doc.get("vendor_code")})
    if len(vendor_codes) != VENDOR_SLOTS:
        problems.append(f"the corpus holds {len(vendor_codes)} vendors; the generator's full corpus has {VENDOR_SLOTS}")
    hashes = sorted(str(row[0]) for row in conn.execute("SELECT version_hash FROM kb.documents ORDER BY version_hash"))
    if hashes != sorted(doc["version_hash"] for doc in corpus["documents"]):
        problems.append("kb.documents does not hold exactly the corpus manifest's documents")
    vendors_row = conn.execute("SELECT count(*) FROM erp.vendors").fetchone()
    vendors_in_database = int(vendors_row[0]) if vendors_row else -1
    if vendors_in_database != VENDOR_SLOTS:
        problems.append(f"erp.vendors holds {vendors_in_database} vendors")
    chunk_row = conn.execute(
        "SELECT count(*), count(*) FILTER (WHERE embedding IS NULL),"
        " count(*) FILTER (WHERE embedding_model IS DISTINCT FROM %(label)s) FROM kb.chunks",
        {"label": embedder_label},
    ).fetchone()
    chunks, unembedded, other_label = (int(value) for value in chunk_row) if chunk_row else (0, 0, 0)
    if unembedded or other_label or not chunks:
        problems.append(f"of {chunks} chunks, {unembedded} have no vector and {other_label} another embedder's label")
    return {
        "passed": not problems,
        "problems": problems,
        "world": _relative(world_dir),
        "profile": manifest.get("profile"),
        "generator_version": manifest.get("generator_version"),
        "corpus_manifest": {"path": _relative(corpus_path), "sha256": corpus_sha},
        "world_manifest": {"path": _relative(manifest_path), "sha256": manifest_sha},
        "seed_file": seed,
        "vendors": {"corpus_manifest": len(vendor_codes), "database": vendors_in_database, "generator": VENDOR_SLOTS},
        "documents": len(corpus["documents"]),
        "chunks": chunks,
    }


def masked_words(conn: Any) -> frozenset[str]:
    """The words the stored rule masks as '@': vendor names, the company name, part-number prefixes."""
    import re

    token = re.compile(r"[a-z0-9]+")
    words: set[str] = set()
    for (name,) in conn.execute("SELECT name FROM erp.vendors"):
        words.update(token.findall(str(name).casefold()))
    for (name,) in conn.execute("SELECT company_name FROM erp.company_settings"):
        words.update(token.findall(str(name).casefold()))
    for (part,) in conn.execute("SELECT vendor_part_number FROM erp.vendor_items"):
        if "-" in str(part):
            words.update(token.findall(str(part).split("-", 1)[0].casefold()))
    return frozenset(words)


def near_duplicates(
    conn: Any,
    sections: Mapping[str, retrieval.Section],
    questions: Sequence[qs.Question],
    stored: Mapping[tuple[str, str], set[tuple[str, str]]],
    threshold: Fraction,
) -> dict[str, dict[str, Any]]:
    """Per question: the other vendors' sections at or above the threshold, recomputed from the database."""
    vendor_of = {
        str(row[0]): (str(row[1]) if row[1] else None)
        for row in conn.execute("SELECT document_id::text, vendor_id::text FROM kb.documents")
    }
    masked = masked_words(conn)
    tokens = {section.key: section_tokens(section.heading, section.body, masked) for section in sections.values()}
    results: dict[str, dict[str, Any]] = {}
    for question in questions:
        gold_tokens = tokens[question.gold]
        found: list[tuple[str, str]] = []
        best = Fraction(0)
        for key, other in tokens.items():
            owner = vendor_of.get(key[0])
            if owner is None or owner == question.vendor_id:
                continue
            union = len(gold_tokens | other)
            if union:
                best = max(best, Fraction(len(gold_tokens & other), union))
            if similar(gold_tokens, other, threshold):
                found.append(key)
        recomputed = set(found)
        results[question.question_id] = {
            "count": len(found),
            "best_similarity": {"numerator": best.numerator, "denominator": best.denominator},
            "agrees_with_stored_pairs": recomputed == set(stored.get(question.gold, set())),
            "passed": len(found) >= 1,
        }
    return results


def _variant_entry(
    question: qs.Question,
    first: Sequence[str],
    second: Sequence[str],
    query: str,
    rule: str,
    final_kind: str,
    sections: Mapping[str, retrieval.Section],
    k: int,
    top: int,
) -> dict[str, Any]:
    """One question's result under one variant: both rounds, the fused list and the final list of 5."""
    fused = retrieval.fuse(first, second, k, top)
    final = list(second) if final_kind == "round_2" else fused

    def shown(ranked: Sequence[str]) -> list[dict[str, str]]:
        return [
            {"document_id": sections[section_id].document_id, "section_number": sections[section_id].section_number}
            for section_id in ranked
        ]

    ranks = {
        "round_1": retrieval.rank_of(question.gold, first, sections),
        "round_2": retrieval.rank_of(question.gold, second, sections),
        "fused": retrieval.rank_of(question.gold, fused, sections),
        "final": retrieval.rank_of(question.gold, final, sections),
    }
    return {
        "round_2_query": query,
        "round_2_rule": rule,
        "round_1": shown(first),
        "round_2": shown(second),
        "fused": shown(fused),
        "final": shown(final),
        "gold_rank": ranks,
        "in_top5_after_two_rounds": ranks["round_1"] is not None or ranks["round_2"] is not None,
        "in_final_list": ranks["final"] is not None,
    }


def run_mode(
    conn: Any,
    embedder: Embedder,
    questions: Sequence[qs.Question],
    sections: Mapping[str, retrieval.Section],
    rules: Mapping[str, Any],
    mode: str,
) -> dict[str, dict[str, dict[str, Any]]]:
    """Every variant of rules.json under one mode: its ranker, round-2 rule, exclusion and final list."""
    from db.embed import vector_literal

    settings = rules["retrieval"]
    top, pool, k = int(settings["top_sections"]), int(settings["chunk_pool"]), int(settings["fusion"]["k"])
    hybrid_k = int(settings["hybrid"]["k"])
    config = str(settings["text_search_config"])
    first_vectors = [vector_literal(vector) for vector in embedder.embed([question.text for question in questions])]

    def rank(ranker: str, question: qs.Question, text: str, vector: str, seen: Sequence[str]) -> list[str]:
        return retrieval.ranked_search(
            conn,
            ranker,
            mode,
            text,
            vector,
            config=config,
            vendor_id=question.vendor_id,
            day=question.day,
            pool=pool,
            top=top,
            k=hybrid_k,
            seen=seen,
        )

    firsts: dict[str, list[list[str]]] = {}
    queries: dict[tuple[str, str], list[tuple[str, str]]] = {}
    query_vectors: dict[tuple[str, str], list[str]] = {}
    seconds: dict[tuple[str, str, bool], list[list[str]]] = {}
    results: dict[str, dict[str, dict[str, Any]]] = {}
    for name, variant in rules["variants"].items():
        ranker = str(variant.get("ranker", "vector"))
        query_rule, exclude = str(variant["round_2_query"]), bool(variant["exclude_round_1"])
        if ranker not in firsts:
            firsts[ranker] = [
                rank(ranker, question, question.text, vector, ())
                for question, vector in zip(questions, first_vectors, strict=True)
            ]
        first_lists = firsts[ranker]
        if (ranker, query_rule) not in queries:
            queries[(ranker, query_rule)] = [
                retrieval.round_two_query(
                    question.item_number,
                    [sections[section_id] for section_id in ranked],
                    settings["round_2_patterns"],
                    question.text,
                    settings["topic_words"].get(question.kind, ()) if query_rule in ("topic", "need") else (),
                    any_pointer=query_rule != "need",
                )
                for question, ranked in zip(questions, first_lists, strict=True)
            ]
            query_vectors[(ranker, query_rule)] = [
                vector_literal(vector) for vector in embedder.embed([q for q, _rule in queries[(ranker, query_rule)]])
            ]
        chosen = queries[(ranker, query_rule)]
        if (ranker, query_rule, exclude) not in seconds:
            seconds[(ranker, query_rule, exclude)] = [
                rank(ranker, question, query, vector, first if exclude else ())
                for question, first, (query, _rule), vector in zip(
                    questions, first_lists, chosen, query_vectors[(ranker, query_rule)], strict=True
                )
            ]
        results[name] = {
            question.question_id: _variant_entry(
                question, first, second, query, rule, str(variant["final"]), sections, k, top
            )
            for question, first, second, (query, rule) in zip(
                questions, first_lists, seconds[(ranker, query_rule, exclude)], chosen, strict=True
            )
        }
    return results


def summarize(per_question: Mapping[str, Mapping[str, Any]]) -> dict[str, int]:
    """Counts of questions whose gold section is in a top 5: per round, in either, fused, final list."""

    def count(stage: str) -> int:
        return sum(1 for entry in per_question.values() if entry["gold_rank"][stage] is not None)

    return {
        "questions": len(per_question),
        "round_1_top5": count("round_1"),
        "round_2_top5": count("round_2"),
        "either_round_top5": sum(1 for entry in per_question.values() if entry["in_top5_after_two_rounds"]),
        "fused_top5": count("fused"),
        "final_top5": count("final"),
    }


def measure(
    url: str,
    world_dir: Path,
    embedder: Embedder,
    weights: Mapping[str, Any],
    *,
    gold_dir: Path,
    sequences_dir: Path | None,
    seed_file: Path | None,
    rules: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Every condition of T-GATE-14 on the database of url (as eval_ro); the result document."""
    rules = dict(rules or qs.load_rules())
    corpus = json.loads((world_dir / "corpus_manifest.json").read_text(encoding="ascii"))
    stored_rule = corpus["near_duplicates"]
    rule_problems = []
    if stored_rule["rule"] != rules["near_duplicate"]["rule"]:
        rule_problems.append("the corpus manifest's near-duplicate rule differs from evals/a6/rules.json")
    if stored_rule["threshold"] != rules["near_duplicate"]["threshold"]:
        rule_problems.append("the corpus manifest's threshold differs from evals/a6/rules.json")
    threshold = Fraction(
        rules["near_duplicate"]["threshold"]["numerator"], rules["near_duplicate"]["threshold"]["denominator"]
    )
    questions, from_gold = qs.build_questions(world_dir, gold_dir, sequences_dir, rules)
    with apply.connect(apply.login_url(url, READER_ROLE)) as conn:
        corpus_result = corpus_condition(world_dir, seed_file, conn, embedder.label)
        sections = retrieval.load_sections(conn)
        by_key = {section.key: section for section in sections.values()}
        duplicates = near_duplicates(conn, sections, questions, qs.stored_near_duplicates(corpus), threshold)
        modes = {mode: run_mode(conn, embedder, questions, sections, rules, mode) for mode in retrieval.MODES}
    gate_mode = rules["retrieval"]["filters"]["gate"]
    summaries = {
        mode: {name: summarize(results) for name, results in variants.items()} for mode, variants in modes.items()
    }
    gate = rules["gate"]
    hits = summaries[gate_mode][gate["variant"]][gate["statistic"]]
    top5_passed = len(questions) == gate["denominator"] and hits >= gate["numerator"]
    near_passed = not rule_problems and all(entry["passed"] for entry in duplicates.values())
    per_question = []
    for question in questions:
        gold_section = by_key.get(question.gold)
        per_question.append(
            {
                "id": question.question_id,
                "source": question.source,
                "kind": question.kind,
                "vendor_code": question.vendor_code,
                "date": question.day,
                "item_number": question.item_number,
                "text": question.text,
                "gold": {
                    "document_id": question.gold[0],
                    "section_number": question.gold[1],
                    "heading": gold_section.heading if gold_section else None,
                },
                "near_duplicates": duplicates[question.question_id],
                "modes": {
                    mode: {name: results[question.question_id] for name, results in modes[mode].items()}
                    for mode in retrieval.MODES
                },
            }
        )
    weights_passed = bool(weights.get("verified")) and embedder.label == weights.get("label")
    return {
        "schema": RESULT_SCHEMA,
        "check": "T-GATE-14",
        "spike": "A-6",
        "run": "single run",
        "recorded_at_utc": datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "rules": {"path": _relative(qs.RULES_PATH), "sha256": sha256_file(qs.RULES_PATH)},
        "embedder": embedder.label,
        "weights": dict(weights),
        "conditions": {
            "corpus": corpus_result,
            "weights": {"passed": weights_passed},
            "near_duplicates": {
                "passed": near_passed,
                "problems": rule_problems,
                "threshold": rules["near_duplicate"]["threshold"],
                "questions_with_one_or_more": sum(1 for entry in duplicates.values() if entry["passed"]),
                "agree_with_stored_pairs": sum(1 for entry in duplicates.values() if entry["agrees_with_stored_pairs"]),
            },
            "top5": {
                "passed": top5_passed,
                "mode": gate_mode,
                "variant": gate["variant"],
                "statistic": gate["statistic"],
                "hits": hits,
                "questions": len(questions),
                "required": gate["numerator"],
            },
        },
        "passed": corpus_result["passed"] and weights_passed and near_passed and top5_passed,
        "questions_from_gold": from_gold,
        "variants": rules["variants"],
        "summaries": summaries,
        "summaries_gold_questions": {
            mode: {
                name: summarize(
                    {q.question_id: results[q.question_id] for q in questions if q.source.startswith("gold ")}
                )
                for name, results in modes[mode].items()
            }
            for mode in retrieval.MODES
        },
        "questions": per_question,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m evals.a6", description="Measure spike A-6 (T-GATE-14).")
    parser.add_argument("--world", type=Path, required=True, help="the world package, such as evals/worlds/dev")
    parser.add_argument("--database", help="the loaded and embedded database, when the URL names another one")
    parser.add_argument("--seed-file", type=Path, help="the M2 generator's seed file of the world")
    parser.add_argument("--weights", type=Path, help="directory of the pinned weight files")
    parser.add_argument("--out", type=Path, required=True, help="where to write the result JSON")
    arguments = parser.parse_args(argv)
    url = os.environ.get(apply.ADMIN_URL_VARIABLE, "")
    if not url:
        print(f"error: set {apply.ADMIN_URL_VARIABLE} to the administrator's database URL", file=sys.stderr)
        return 2
    if arguments.database:
        url = apply.database_url(url, arguments.database)
    src = ASSIGNMENT_DIR / "src"
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))
    from desk.embedding import EmbeddingUnavailableError, load_pinned_embedder, pins, weights_dir

    world_name = arguments.world.name
    try:
        directory = arguments.weights or weights_dir()
        embedder = load_pinned_embedder(directory)
    except EmbeddingUnavailableError as error:
        print(f"error: the pinned embedder is unavailable: {error}", file=sys.stderr)
        return 1
    weights = {
        "verified": True,
        "label": pins.MODEL_LABEL,
        "repository": pins.REPOSITORY,
        "revision": pins.REVISION,
        "license": pins.LICENSE,
        "directory": _relative(directory),
        "files": [
            {"path": pinned.repository_path, "sha256": pinned.sha256, "size": pinned.size} for pinned in pins.FILES
        ],
        "pin_source": "src/desk/embedding/pins.py (plan Section 8)",
    }
    try:
        result = measure(
            url,
            arguments.world,
            embedder,
            weights,
            gold_dir=ASSIGNMENT_DIR / "evals" / "gold" / world_name,
            sequences_dir=ASSIGNMENT_DIR / "evals" / "sequences" / world_name,
            seed_file=arguments.seed_file,
        )
    except (apply.ApplyError, qs.QuestionError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    arguments.out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="ascii")
    top5 = result["conditions"]["top5"]
    print(
        f"A-6: {top5['hits']} of {top5['questions']} in the final list of 5 after two rounds "
        f"(variant {top5['variant']}, {top5['mode']}); passed: {result['passed']}"
    )
    for name, summary in result["summaries"][top5["mode"]].items():
        print(
            f"  {name}: round 1 {summary['round_1_top5']}, round 2 {summary['round_2_top5']}, "
            f"either {summary['either_round_top5']}, fused {summary['fused_top5']}, final {summary['final_top5']}"
        )
    return 0 if result["passed"] else 1
