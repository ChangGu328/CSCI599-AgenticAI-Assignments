"""M9a frozen set and report rules, offline (T-EVAL-01; ADR 0061 Section 6).

No index, network, or provider is needed: these tests read the committed set, its
freeze record, the development sets, and plain dictionaries.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from eval_doubles import frozen_set, question

from src.eval.frozen_set import (
    ComparedItem,
    FrozenSetError,
    compared_items,
    grader_tasks,
    heading_problems,
    load_frozen_set,
    overlap_flags,
    sha256_of,
    type_counts,
    verify_freeze,
)
from src.eval.report import metric_summary, percentile, routing_distribution

ROOT = Path(__file__).resolve().parents[2]
# The set the scored run uses (v2, ADR 0068) and the superseded v1 with its records.
SET = ROOT / "evaluation" / "m9" / "ragas_questions_v2.json"
FREEZE = ROOT / "planning" / "evidence" / "m9a-ragas-set-freeze-v2-20261028.json"
SET_V1 = ROOT / "evaluation" / "m9" / "ragas_questions.json"
FREEZE_V1 = ROOT / "planning" / "evidence" / "m9a-ragas-set-freeze-20261028.json"


def test_committed_set_matches_its_freeze_record_and_shape() -> None:
    assert verify_freeze(SET, FREEZE) == sha256_of(SET)
    data = load_frozen_set(SET)
    questions = data["questions"]
    assert len(questions) == 25
    assert type_counts(questions) == {"fact": 11, "rationale": 5, "multi": 5, "summary": 4}
    record = json.loads(FREEZE.read_text(encoding="utf-8"))
    assert record["questions"] == 25 and record["edits_by_this_session"].startswith("None")
    for path in (ROOT / "evaluation" / "m9").rglob("*"):
        if path.is_file():
            assert path.read_bytes().isascii(), path


def test_the_superseded_v1_set_is_refused_and_differs_only_in_r20() -> None:
    # ADR 0068: v1 stays unchanged with its records, but the runner refuses it.
    with pytest.raises(FrozenSetError, match="Superseded"):
        verify_freeze(SET_V1, FREEZE_V1)
    old = load_frozen_set(SET_V1)["questions"]
    new = load_frozen_set(SET)["questions"]
    assert [a["id"] for a, b in zip(old, new, strict=True) if a != b] == ["R20"]
    record = json.loads(FREEZE.read_text(encoding="utf-8"))
    assert record["supersedes"]["questions_sha256"] == sha256_of(SET_V1)


def test_round_one_set_is_kept_but_never_frozen() -> None:
    first = ROOT / "evaluation" / "m9" / "authoring" / "ragas_questions_round1.json"
    record = json.loads(FREEZE_V1.read_text(encoding="utf-8"))
    assert sha256_of(first) == record["authorship"]["rounds"][0]["set_sha256"]
    assert sha256_of(first) != record["questions_sha256"]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda q: q.update(id="R09"), "IDs"),
        (lambda q: q.update(reference=""), "reference"),
        (lambda q: q.update(question_type="opinion"), "question_type"),
        (lambda q: q.update(sources=[]), "sources"),
        (lambda q: q.update(sources=[{"pep": "8", "section": "x"}]), "pep"),
    ],
)
def test_shape_problems_are_refused(tmp_path: Path, change: object, message: str) -> None:
    item = question("R01")
    change(item)  # type: ignore[operator]
    path, _ = frozen_set(tmp_path, [item])
    with pytest.raises(FrozenSetError, match=message):
        load_frozen_set(path)


def test_non_ascii_set_and_a_changed_file_are_refused(tmp_path: Path) -> None:
    path, record = frozen_set(tmp_path, [question("R01")])
    path.write_bytes(path.read_bytes().replace(b"spaces", ("espa" + chr(0xE7) + "os").encode()))
    with pytest.raises(FrozenSetError, match="ASCII"):
        load_frozen_set(path)
    with pytest.raises(FrozenSetError, match="freeze record"):
        verify_freeze(path, record)


def test_heading_check_needs_an_exact_heading_of_an_admitted_pep() -> None:
    questions = [question("R01", section="Indentation"), question("R02", pep=9)]
    problems = heading_problems(questions, {1: ["Indentation", "Line Length"]})
    assert problems == ["R02: PEP 9 is not in the admitted corpus"]
    problems = heading_problems([question("R01", section="indentation")], {1: ["Indentation"]})
    assert problems == ["R01: PEP 1 has no heading 'indentation'"]


def test_overlap_flags_equal_text_jaccard_and_shared_labels() -> None:
    mine = [question("R01")]
    compared = [
        ComparedItem("a", "x1", "How many spaces per indentation level?"),
        ComparedItem("b", "x2", "Spaces per indentation level in PEP 8"),
        ComparedItem("c", "x3", "Unrelated wording", frozenset({(1, "indentation")})),
        ComparedItem("d", "x4", "What is a wheel archive?"),
    ]
    flags = {f["compared_id"]: f["reasons"] for f in overlap_flags(mine, compared)}
    assert "equal text" in flags["x1"]
    assert any(r.startswith("jaccard") for r in flags["x2"])
    assert flags["x3"] == ["shared labels PEP 1 'indentation'"]
    assert "x4" not in flags


def test_comparison_sets_cover_every_pre_registered_source() -> None:
    items = compared_items(ROOT)
    sources = {item.source for item in items}
    # The expected count comes from the files the author-inputs record pre-registered,
    # read as they are now (GT rows can be added later, ADR 0067), never a pinned number.
    inputs = json.loads(
        (ROOT / "planning/evidence/m9a-ragas-author-inputs-20261028.json").read_text("utf-8")
    )
    expected = 0
    for name in inputs["pre_registered_post_checks"]["overlap_check"]["compared_sets"]:
        if name.endswith(".json"):
            data = json.loads((ROOT / name).read_text(encoding="utf-8"))
            expected += len(data.get("questions") or data.get("queries") or [])
    expected += len(grader_tasks(ROOT / "planning" / "TEST_PLAN.md"))
    assert len(items) == expected
    assert sources == {
        "evaluation/m2/dev_retrieval_questions.json",
        "evaluation/m2/acceptance_retrieval_questions.json",
        "evaluation/m2/dev_ragas_dry_run.json",
        "evaluation/m4/dev_live_queries.json",
        "evaluation/m4/dev_live_queries_v2.json",
        "evaluation/m4/dev_live_queries_v3.json",
        "planning/TEST_PLAN.md",
    }
    tasks = grader_tasks(ROOT / "planning" / "TEST_PLAN.md")
    ids = [t.item_id for t in tasks]
    assert ids[:15] == [f"GT-{n:02d}" for n in range(1, 16)]  # GT-01 to GT-15 at least
    assert ids == [f"GT-{n:02d}" for n in range(1, len(ids) + 1)]
    dry_run = [i for i in items if i.source.endswith("dev_ragas_dry_run.json")]
    assert all(i.labels for i in dry_run)  # 'PEP 8: A > B' strings parse to labels


# ------------------------------------------------------------------ report rules


def _entry(qid: str, status: str = "answered", **scores: float) -> dict:
    return {
        "question_id": qid,
        "question_type": "fact",
        "configuration": "routed",
        "status": status,
        "record": {},
        "judges": {"anthropic": {"scores": scores}} if scores else {},
    }


def test_metric_summary_applies_the_nan_and_failure_rules() -> None:
    entries = [
        _entry("R01", faithfulness=1.0),
        _entry("R02", faithfulness=0.5),
        _entry("R03", faithfulness=math.nan),
        _entry("R04", status="failed"),
    ]
    summary = metric_summary(entries, "anthropic", "faithfulness", total=5)
    assert summary["mean"] == 0.75 and summary["n"] == 2
    assert summary["nan_ids"] == ["R03"] and summary["failed_ids"] == ["R04"]
    assert summary["conservative_mean"] == 0.3  # 1.5 over 5 questions: NaN, failed, missing = 0
    empty = metric_summary([_entry("R01", status="failed")], "anthropic", "faithfulness", 1)
    assert empty["mean"] is None and empty["conservative_mean"] == 0.0


def test_percentile_is_nearest_rank() -> None:
    assert percentile([], 50) is None
    assert percentile([3.0, 1.0, 2.0], 50) == 2.0
    assert percentile([float(n) for n in range(1, 21)], 95) == 19.0


def test_routing_distribution_counts_first_attempts_fallbacks_and_silent_rules() -> None:
    decisions = [
        {"attempt": 1, "provider": "google", "rule_id": "supervisor.fast"},
        {"attempt": 1, "provider": "openai", "rule_id": "research.grounded"},
        {
            "attempt": 2,
            "provider": "anthropic",
            "rule_id": "fallback.next_healthy",
            "fallback_from": "openai",
            "matched_rule_id": "research.grounded",
            "call_site": "research",
        },
    ]
    calls = [{"attempts": [{"provider": "openai", "outcome": "failed"}]}]
    calls.append({"attempts": [{"provider": "anthropic", "outcome": "success"}]})
    entry = {"record": {"route_decisions": decisions, "llm_calls": calls}}
    result = routing_distribution([entry])
    assert result["first_attempt_by_provider"] == {"google": 1, "openai": 1}
    assert result["first_attempt_by_rule"]["research.grounded"] == 1
    assert result["fallback_decisions"] == 1
    assert result["fallbacks"][0]["fallback_from"] == "openai"
    assert result["successful_calls_by_provider"] == {"anthropic": 1}
    assert "summary.long_context" in result["rules_never_fired"]
    assert "supervisor.fast" not in result["rules_never_fired"]


def test_whole_pep_and_ancestor_labels_count_as_shared() -> None:
    # Review item E19: a whole-PEP compared label covers every section of that PEP, and
    # a compared label on a parent heading covers its subsections.
    from src.eval.frozen_set import shared_labels

    mine = frozenset({(649, "comparison of annotation semantics"), (8, "indentation")})
    ancestors = {(649, "comparison of annotation semantics"): frozenset({"overview"})}
    assert shared_labels(mine, frozenset({(649, "")})) == [
        (649, "comparison of annotation semantics")
    ]
    assert shared_labels(mine, frozenset({(649, "overview")}), ancestors) == [
        (649, "comparison of annotation semantics")
    ]
    assert shared_labels(mine, frozenset({(649, "overview")})) == []
    assert shared_labels(mine, frozenset({(8, "tabs or spaces?")})) == []


def test_m4_queries_carry_whole_pep_labels_from_text_and_criteria() -> None:
    items = [i for i in compared_items(ROOT) if i.source.startswith("evaluation/m4/")]
    multi = [i for i in items if i.item_id == "multi-agent"]
    assert multi and all((701, "") in i.labels for i in multi)
    summary = [i for i in items if i.item_id == "document-summary"]
    assert summary and all((572, "") in i.labels for i in summary)
