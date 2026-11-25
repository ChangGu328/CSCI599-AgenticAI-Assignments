"""The 40 multi-hop questions of spike A-6 (check T-GATE-14), built by the stored rule of evals/a6/rules.json.

Measurement code: it reads the gold files, the sequence files and the corpus manifest of a world,
which no service ever reads. Everything here is a pure function of those files and of the world
package's table files, so the offline tests can run it on small hand-built inputs.

A question is a multi-hop evidence need: the need's governing section does not carry the need's
search group (the corpus manifest's search_tags), so a search for it lands on the pointing clause
and the governing section is reached only through a typed pointer (test-set specification 4.6).
Step 1 takes every such need of the gold; step 2 fills up to the count from the typed references
of the corpus manifest, by the fixed order and passes that the rules file states.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

RULES_PATH = Path(__file__).resolve().parent / "rules.json"
SectionKey = tuple[str, str]  # (document_id, section_number)


class QuestionError(Exception):
    """The inputs do not allow the stored rule to build its questions; the message says why."""


@dataclass(frozen=True)
class Question:
    question_id: str
    source: str  # "gold <task id> <need id>" or "typed reference <reference id> <term> <from>"
    kind: str
    vendor_id: str
    vendor_code: str
    day: str  # the invoice date of the need, or the resolution's from date (ISO)
    item_number: str | None
    gold: SectionKey
    text: str = ""


@dataclass(frozen=True)
class WorldFacts:
    """What the question texts and the selection read from a world package's table files."""

    vendors: Mapping[str, Mapping[str, Any]]  # vendor_id -> row
    items: Mapping[str, Mapping[str, Any]]  # item_number -> row
    part_numbers: Mapping[tuple[str, str], str]  # (vendor_id, item_id) -> vendor part number
    documents: Mapping[str, Mapping[str, Any]]  # document_id -> row
    registry: Mapping[str, Mapping[str, Any]]  # document_id -> row


def load_rules(path: Path = RULES_PATH) -> dict[str, Any]:
    rules = json.loads(path.read_text(encoding="ascii"))
    if not isinstance(rules, dict) or rules.get("schema") != "a4-a6-rules/1":
        raise QuestionError(f"{path.name} is not an A-6 rules file (a4-a6-rules/1)")
    return rules


def _jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="ascii").splitlines() if line]


def load_world_facts(world_dir: Path) -> WorldFacts:
    tables = world_dir / "tables"
    vendors = {row["vendor_id"]: row for row in _jsonl(tables / "erp.vendors.jsonl")}
    items = {row["item_number"]: row for row in _jsonl(tables / "erp.items.jsonl")}
    parts = {
        (row["vendor_id"], row["item_id"]): row["vendor_part_number"]
        for row in _jsonl(tables / "erp.vendor_items.jsonl")
    }
    documents = {row["document_id"]: row for row in _jsonl(tables / "kb.documents.jsonl")}
    registry = {row["document_id"]: row for row in _jsonl(tables / "kb.registry.jsonl")}
    return WorldFacts(vendors, items, parts, documents, registry)


def search_groups(corpus: Mapping[str, Any]) -> dict[SectionKey, frozenset[str]]:
    """The search groups of every tagged section of the corpus manifest."""
    groups: dict[SectionKey, frozenset[str]] = {}
    for entry in corpus["search_tags"]["sections"]:
        groups[(entry["document_id"], entry["section_number"])] = frozenset(entry["groups"])
    return groups


def stored_near_duplicates(corpus: Mapping[str, Any]) -> dict[SectionKey, set[SectionKey]]:
    """Each section's partners in the stored near-duplicate pairs (every pair is of two vendors)."""
    partners: dict[SectionKey, set[SectionKey]] = {}
    for pair in corpus["near_duplicates"]["pairs"]:
        first = (pair["first"]["document_id"], pair["first"]["section_number"])
        second = (pair["second"]["document_id"], pair["second"]["section_number"])
        partners.setdefault(first, set()).add(second)
        partners.setdefault(second, set()).add(first)
    return partners


def need_group(kind: str, item_number: str | None, rules: Mapping[str, Any]) -> str:
    """The search group that a need of this kind would find its section by."""
    template = rules["questions"]["need_groups"].get(kind)
    if template is None:
        raise QuestionError(f"the rules give no search group for a need of kind {kind}")
    if "<item>" in template:
        if item_number is None:
            raise QuestionError(f"a need of kind {kind} names no item")
        return str(template).replace("<item>", item_number)
    return str(template)


def _need_items(params: Mapping[str, Any]) -> list[str | None]:
    if isinstance(params.get("item_number"), str):
        return [params["item_number"]]
    if isinstance(params.get("item_numbers"), list):
        return [str(item) for item in params["item_numbers"]]
    return [None]


def gold_needs(gold_dir: Path, sequences_dir: Path | None) -> list[tuple[str, Mapping[str, Any]]]:
    """(case id, need) for every need of a multi-hop task or sequence session, in file order."""
    needs: list[tuple[str, Mapping[str, Any]]] = []
    for path in sorted(gold_dir.glob("*.json")):
        gold = json.loads(path.read_text(encoding="ascii"))
        if gold.get("hop_class") == "multi":
            needs.extend((gold["task_id"], need) for need in gold["evidence_needs"])
    if sequences_dir is not None and sequences_dir.is_dir():
        for path in sorted(sequences_dir.glob("*.json")):
            sequence = json.loads(path.read_text(encoding="ascii"))
            for session in sequence["sessions"]:
                gold = session["gold"]
                if gold.get("hop_class") == "multi":
                    needs.extend((gold["task_id"], need) for need in gold["evidence_needs"])
    return needs


def _vendor_of(facts: WorldFacts, document_id: str) -> str | None:
    document = facts.documents.get(document_id)
    if document is None:
        raise QuestionError(f"document {document_id} is not in kb.documents")
    vendor = document.get("vendor_id")
    return str(vendor) if vendor is not None else None


def _governs(facts: WorldFacts, document_id: str, day: str) -> bool:
    entry = facts.registry.get(document_id)
    if entry is None or not entry["countersigned"]:
        return False
    return bool(entry["effective_from"] <= day and (entry["effective_to"] is None or day < entry["effective_to"]))


def step_one(
    needs: Iterable[tuple[str, Mapping[str, Any]]],
    groups: Mapping[SectionKey, frozenset[str]],
    facts: WorldFacts,
    rules: Mapping[str, Any],
) -> list[Question]:
    """The multi-hop needs of the gold, one question each."""
    questions: list[Question] = []
    for case_id, need in needs:
        clause = need.get("clause")
        if not clause:
            continue
        key = (clause["document_id"], clause["section_number"])
        vendor_id = _vendor_of(facts, key[0])
        if vendor_id is None:
            continue
        tags = groups.get(key, frozenset())
        missing = [item for item in _need_items(need["params"]) if need_group(need["kind"], item, rules) not in tags]
        if not missing:
            continue
        questions.append(
            Question(
                question_id="",
                source=f"gold {case_id} {need['need_id']}",
                kind=need["kind"],
                vendor_id=vendor_id,
                vendor_code=str(facts.vendors[vendor_id]["vendor_code"]),
                day=str(need["params"]["invoice_date"]),
                item_number=missing[0],
                gold=key,
            )
        )
    return questions


def fill_candidates(
    corpus: Mapping[str, Any],
    groups: Mapping[SectionKey, frozenset[str]],
    facts: WorldFacts,
    rules: Mapping[str, Any],
) -> list[Question]:
    """Every typed-reference resolution that the fill may take, in the stored order."""
    partners = stored_near_duplicates(corpus)
    term_kinds = rules["questions"]["term_kinds"]
    ranked: list[tuple[str, Question]] = []
    for reference in corpus["typed_references"]:
        for resolution in reference["resolutions"]:
            base, _, item = str(resolution["term"]).partition(":")
            kind = term_kinds.get(base)
            key = (resolution["document_id"], resolution["section_number"])
            vendor_id = _vendor_of(facts, key[0])
            if kind is None or vendor_id is None or not partners.get(key):
                continue
            item_number = item or None
            if need_group(kind, item_number, rules) in groups.get(key, frozenset()):
                continue
            day = str(resolution["from"])
            if not _governs(facts, key[0], day):
                continue
            order = hashlib.sha256(
                f"{reference['reference_id']}|{resolution['term']}|{day}".encode("ascii")
            ).hexdigest()
            question = Question(
                question_id="",
                source=f"typed reference {reference['reference_id']} {resolution['term']} {day}",
                kind=kind,
                vendor_id=vendor_id,
                vendor_code=str(facts.vendors[vendor_id]["vendor_code"]),
                day=day,
                item_number=item_number,
                gold=key,
            )
            ranked.append((order, question))
    return [question for _order, question in sorted(ranked, key=lambda pair: pair[0])]


def select_questions(first: Sequence[Question], candidates: Sequence[Question], count: int) -> list[Question]:
    """Step 1's questions, then the fill's two passes, numbered Q01 onwards."""
    chosen = list(first[:count])
    taken = {(question.gold, question.kind, question.item_number) for question in chosen}
    vendors = {question.vendor_id for question in chosen}
    for first_pass in (True, False):
        for candidate in candidates:
            if len(chosen) >= count:
                break
            identity = (candidate.gold, candidate.kind, candidate.item_number)
            if identity in taken or (first_pass and candidate.vendor_id in vendors):
                continue
            chosen.append(candidate)
            taken.add(identity)
            vendors.add(candidate.vendor_id)
    if len(chosen) < count:
        raise QuestionError(f"the stored rule yields {len(chosen)} questions; {count} are needed")
    return [replace(question, question_id=f"Q{index:02d}") for index, question in enumerate(chosen, 1)]


def question_text(question: Question, facts: WorldFacts, rules: Mapping[str, Any]) -> str:
    """The question as the template of its kind writes it, from the ledger's facts only."""
    template = str(rules["questions"]["templates"][question.kind])
    values = {"vendor": str(facts.vendors[question.vendor_id]["name"]), "date": question.day}
    if question.item_number is not None:
        item = facts.items.get(question.item_number)
        if item is None:
            raise QuestionError(f"item {question.item_number} is not in erp.items")
        values["item_number"] = question.item_number
        values["description"] = str(item["description"])
        values["part_number"] = facts.part_numbers.get((question.vendor_id, item["item_id"]), "none")
    return template.format(**values)


def build_questions(
    world_dir: Path, gold_dir: Path, sequences_dir: Path | None, rules: Mapping[str, Any]
) -> tuple[list[Question], int]:
    """The questions of the stored rule with their texts, and how many came from the gold (step 1)."""
    corpus = json.loads((world_dir / "corpus_manifest.json").read_text(encoding="ascii"))
    facts = load_world_facts(world_dir)
    groups = search_groups(corpus)
    first = step_one(gold_needs(gold_dir, sequences_dir), groups, facts, rules)
    count = int(rules["questions"]["count"])
    selected = select_questions(first, fill_candidates(corpus, groups, facts, rules), count)
    from_gold = sum(1 for question in selected if question.source.startswith("gold "))
    return [replace(question, text=question_text(question, facts, rules)) for question in selected], from_gold
