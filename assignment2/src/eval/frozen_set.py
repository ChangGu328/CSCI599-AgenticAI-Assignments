"""The frozen M9a RAGAS question set: loading, the freeze check, and the set checks.

The set is written by an independent author (ADR 0014 protocol, ADR 0061) and frozen
by SHA-256 before any scored run. This module never edits a question. It provides:

- `load_frozen_set`: shape validation (IDs, types, references, sources);
- `verify_freeze`: the set's SHA-256 must equal the freeze record's;
- `heading_problems` and `index_problems`: the pre-registered label validation
  (every `(pep, section)` label is a heading of that PEP and matches an indexed
  chunk's section path), metadata only, with no retrieval or paid call;
- `overlap_flags`: the pre-registered overlap check against the development sets
  and the grader-task texts (exact text, content-word Jaccard, shared labels).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

SET_TYPE: Final = "m9-ragas-frozen"
QUESTION_TYPES: Final = ("fact", "rationale", "multi", "summary")
# Pre-registered in planning/evidence/m9a-ragas-author-inputs-20261028.json.
JACCARD_FLAG: Final = 0.35
_ID: Final = re.compile(r"R\d{2}")
_WORD: Final = re.compile(r"[a-z0-9]+")
STOPWORDS: Final = frozenset(
    """a an and are as at be by can could do does did for from has have how i if in
    into is it its me my of on or should so than that the their them then there these
    they this to was were what when where which who why will with would you your about
    any also all more most other some such only own same too very just one each""".split()
)


class FrozenSetError(ValueError):
    """The question set is not a valid frozen M9a set."""


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_frozen_set(path: Path) -> dict[str, Any]:
    """Load and validate the set; raise `FrozenSetError` on any shape problem."""
    raw = path.read_bytes()
    if not raw.isascii():
        raise FrozenSetError("The set must be ASCII.")
    data = json.loads(raw.decode("ascii"))
    if data.get("set_type") != SET_TYPE:
        raise FrozenSetError(f"set_type must be {SET_TYPE!r}.")
    questions = data.get("questions")
    if not isinstance(questions, list) or not questions:
        raise FrozenSetError("The set has no questions.")
    ids = [item.get("id") for item in questions]
    expected = [f"R{n:02d}" for n in range(1, len(questions) + 1)]
    if ids != expected:
        raise FrozenSetError("IDs must run R01, R02, ... in order.")
    for item in questions:
        for key in ("question", "reference"):
            if not isinstance(item.get(key), str) or not item[key].strip():
                raise FrozenSetError(f"{item['id']}: {key} is missing.")
        if item.get("question_type") not in QUESTION_TYPES:
            raise FrozenSetError(f"{item['id']}: unknown question_type.")
        sources = item.get("sources")
        if not isinstance(sources, list) or not sources:
            raise FrozenSetError(f"{item['id']}: sources are missing.")
        for source in sources:
            if not isinstance(source.get("pep"), int) or not str(source.get("section", "")):
                raise FrozenSetError(f"{item['id']}: each source needs a pep and a section.")
    return dict(data)


# Frozen sets that a later freeze replaced: the runner refuses them (ADR 0068). The v1
# set's R20 asked for the same facts as a development query; v2 replaces only R20.
SUPERSEDED_SETS: Final[dict[str, str]] = {
    "6daffb7e091c29e5ac723b93519d8cbb1a4f9fdfd9823917636f256622a03476": (
        "evaluation/m9/ragas_questions.json (v1) is superseded by "
        "evaluation/m9/ragas_questions_v2.json"
    ),
}


def verify_freeze(path: Path, freeze_record: Path) -> str:
    """The set's SHA-256, after checking that it equals the freeze record's and that
    no later freeze superseded it."""
    record = json.loads(freeze_record.read_text(encoding="utf-8"))
    digest = sha256_of(path)
    if digest in SUPERSEDED_SETS:
        raise FrozenSetError(f"Superseded set: {SUPERSEDED_SETS[digest]}.")
    if record.get("questions_sha256") != digest:
        raise FrozenSetError("The set's SHA-256 differs from the freeze record.")
    return digest


def type_counts(questions: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    return {
        kind: sum(1 for q in questions if q["question_type"] == kind) for kind in QUESTION_TYPES
    }


# ------------------------------------------------------------------ label validation


def heading_problems(
    questions: Sequence[Mapping[str, Any]], headings: Mapping[int, Iterable[str]]
) -> list[str]:
    """Labels whose section is not a heading of that PEP (exact text)."""
    known = {pep: set(values) for pep, values in headings.items()}
    problems = []
    for item in questions:
        for source in item["sources"]:
            pep, section = int(source["pep"]), str(source["section"])
            if pep not in known:
                problems.append(f"{item['id']}: PEP {pep} is not in the admitted corpus")
            elif section not in known[pep]:
                problems.append(f"{item['id']}: PEP {pep} has no heading {section!r}")
    return problems


def as_targets(questions: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The set in the `targets` shape that `src.rag.retrieval_check` reads."""
    return [{"id": q["id"], "targets": list(q["sources"])} for q in questions]


def index_problems(collection: Any, questions: Sequence[Mapping[str, Any]]) -> list[str]:
    """Labels that match no indexed chunk's section path (ADR 0014 step 6)."""
    from src.rag.retrieval_check import validate_labels

    return validate_labels(collection, as_targets(questions))


# ------------------------------------------------------------------ overlap check


def content_words(text: str) -> frozenset[str]:
    return frozenset(
        word for word in _WORD.findall(text.lower()) if len(word) >= 2 and word not in STOPWORDS
    )


def jaccard(left: frozenset[str], right: frozenset[str]) -> float:
    union = left | right
    return len(left & right) / len(union) if union else 0.0


def normalized(text: str) -> str:
    return " ".join(_WORD.findall(text.lower()))


@dataclass(frozen=True)
class ComparedItem:
    """One question or grader-task text from a set the frozen set must not overlap."""

    source: str
    item_id: str
    text: str
    labels: frozenset[tuple[int, str]] = frozenset()


_REFERENCE_SECTION: Final = re.compile(r"PEP (\d+): (.*)")


def _labels(targets: Iterable[Mapping[str, Any] | str]) -> frozenset[tuple[int, str]]:
    """(pep, section) labels; dry-run strings 'PEP 8: A > B' give (8, 'b')."""
    labels = set()
    for target in targets:
        if isinstance(target, str):
            match = _REFERENCE_SECTION.fullmatch(target)
            if match:
                labels.add((int(match.group(1)), match.group(2).split(">")[-1].strip().lower()))
        elif target.get("pep") is not None:
            labels.add((int(target["pep"]), str(target.get("section") or "").lower()))
    return frozenset(labels)


def compared_items(root: Path) -> list[ComparedItem]:
    """Every item of the pre-registered comparison sets (author-inputs record)."""
    items: list[ComparedItem] = []
    for name in (
        "evaluation/m2/dev_retrieval_questions.json",
        "evaluation/m2/acceptance_retrieval_questions.json",
        "evaluation/m2/dev_ragas_dry_run.json",
    ):
        data = json.loads((root / name).read_text(encoding="utf-8"))
        for q in data["questions"]:
            targets = q.get("targets") or q.get("reference_sections") or []
            items.append(ComparedItem(name, q["id"], q["question"], _labels(targets)))
    for name in (
        "evaluation/m4/dev_live_queries.json",
        "evaluation/m4/dev_live_queries_v2.json",
        "evaluation/m4/dev_live_queries_v3.json",
    ):
        data = json.loads((root / name).read_text(encoding="utf-8"))
        for q in data["queries"]:
            items.append(ComparedItem(name, q["id"], q["query"], _pep_labels(q)))
    items.extend(grader_tasks(root / "planning" / "TEST_PLAN.md"))
    return items


_PEP_IN_TEXT: Final = re.compile(r"\bPEP\s*(\d+)", re.IGNORECASE)
_PEP_PREFIX: Final = re.compile(r"pep-(\d+)#")


def _pep_labels(query: Mapping[str, Any]) -> frozenset[tuple[int, str]]:
    """Whole-PEP labels for an m4 query: the PEPs its text names or its criteria must
    cite (review item E19, ADR 0067). An empty section stands for the whole PEP."""
    numbers = {int(n) for n in _PEP_IN_TEXT.findall(str(query.get("query") or ""))}
    for prefix in query.get("must_cite_prefixes") or []:
        numbers |= {int(n) for n in _PEP_PREFIX.findall(str(prefix))}
    return frozenset((n, "") for n in numbers)


def grader_tasks(test_plan: Path) -> list[ComparedItem]:
    """GT rows of TEST_PLAN Section 10: the action and expected-behavior texts."""
    items = []
    for line in test_plan.read_text(encoding="utf-8").splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) >= 3 and re.fullmatch(r"GT-\d{2}", cells[0]):
            items.append(ComparedItem("planning/TEST_PLAN.md", cells[0], f"{cells[1]} {cells[2]}"))
    return items


def shared_labels(
    mine: frozenset[tuple[int, str]],
    theirs: frozenset[tuple[int, str]],
    ancestors: Mapping[tuple[int, str], frozenset[str]] | None = None,
) -> list[tuple[int, str]]:
    """Labels of `mine` that a compared label covers: the same (pep, section), a
    whole-PEP compared label (empty section), or a compared label on an ancestor
    heading of that section (review item E19, ADR 0067)."""
    covered = []
    for pep, section in sorted(mine):
        parents = (ancestors or {}).get((pep, section), frozenset())
        if any(p == pep and (s == section or s == "" or s in parents) for p, s in theirs):
            covered.append((pep, section))
    return covered


def overlap_flags(
    questions: Sequence[Mapping[str, Any]],
    compared: Sequence[ComparedItem],
    threshold: float = JACCARD_FLAG,
    ancestors: Mapping[tuple[int, str], frozenset[str]] | None = None,
) -> list[dict[str, Any]]:
    """Pairs flagged for review: equal text, Jaccard >= threshold, or a shared label
    (exact, whole-PEP, or ancestor heading; see `shared_labels`)."""
    flags = []
    for item in questions:
        words = content_words(item["question"])
        text = normalized(item["question"])
        labels = _labels(item["sources"])
        for other in compared:
            reasons = []
            if text == normalized(other.text):
                reasons.append("equal text")
            score = jaccard(words, content_words(other.text))
            if score >= threshold:
                reasons.append(f"jaccard {score:.2f}")
            shared = shared_labels(labels, other.labels, ancestors)
            if shared:
                reasons.append("shared labels " + "; ".join(f"PEP {p} {s!r}" for p, s in shared))
            if reasons:
                flags.append(
                    {
                        "id": item["id"],
                        "compared_source": other.source,
                        "compared_id": other.item_id,
                        "jaccard": round(score, 3),
                        "reasons": reasons,
                    }
                )
    return flags


def pep_overlap(
    questions: Sequence[Mapping[str, Any]], compared: Sequence[ComparedItem]
) -> dict[str, list[int]]:
    """Information only: PEPs labeled in the frozen set that compared sets also label."""
    mine = {int(s["pep"]) for q in questions for s in q["sources"]}
    theirs = {pep for other in compared for pep, _ in other.labels}
    return {"shared_peps": sorted(mine & theirs), "frozen_set_peps": sorted(mine)}
