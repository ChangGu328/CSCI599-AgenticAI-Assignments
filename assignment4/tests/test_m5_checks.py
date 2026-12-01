"""The analysis of the M5 checks (deploy/m5_checks.py) on synthetic rows: one good fixture per report, and at least
one bad fixture per criterion, each of which fails exactly that criterion.

The rows are TEST DOUBLES in the shape of the stored rows of a run of the development set: built from the gold
labels, with made-up ids, times and model outputs, and never recorded from a run. One class runs the real
retrieval subgraph over the generated world with the labelled doubles of tests/m5_world.py, so that the analysis
is tested on the shapes the subgraph writes. No test needs a database or calls a provider; a test here is never
the evidence of the checks it serves (ADR 0040, item 5).

Checks: T-RAG-01, T-RAG-02, T-RAG-04, T-RAG-07, T-RAG-09, T-RAG-10, T-GATE-15
"""

from __future__ import annotations

import contextlib
import copy
import datetime
import functools
import hashlib
import io
import json
import tempfile
import unittest
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

import app_path  # noqa: F401

from m5_world import WorldSearch, WorldSource, facts_of, world

from app_doubles import MemorySink, writer
from deploy import m5_checks as m5
from desk.agent.clause_reader import ClauseReading
from desk.agent.retrieval import RetrievalRound
from desk.agent.services import AgentContext
from desk.agent.terms import GoverningTerms, ReaderStatements
from desk.reading import facts_from_spec
from desk.retrieval.chooser import RuleChooser
from desk.retrieval.loop import memory_iterative_retrieval
from desk.retrieval.needs import evidence_needs, needs_json, open_needs
from desk.retrieval.search import ItemFacts
from desk.retrieval.store import MemoryRoundStore
from desk.retrieval.subgraph import RetrievalInputs, run_loop
from desk.safety.tool_policy import BudgetMeter, CaseBudget
from desk.state import ExceptionCode
from evals.harness import citations

Row = dict[str, Any]

START = datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)
RUN_ID = "synthetic-run"
BUILD_ID = "build-synthetic"
RULES = {
    "coverage": "rule of coverage",
    "final": "rule of the final needs",
    "gap_stop": "rule of the gap stop",
    "budget": "rule of the case budgets",
}
PINNED = {"provider": "claude_api", "model": "the-pinned-model"}
CHOOSER = "model chooser (structured output, no tools)"
DECOY_DOCUMENT = "decoy-document"
DECOY_SECTION = "decoy-section"
SOURCE_DOCUMENT = "source-document"
SOURCE_SECTION = "source-section"
GOLD = m5.all_gold()
MULTI = m5.multi_hop_ids(GOLD)
SINGLE = [task_id for task_id in sorted(GOLD) if task_id not in MULTI]
HOLDS = [task_id for task_id in SINGLE if GOLD[task_id]["decision"] == "hold"]
PAYING = [task_id for task_id in SINGLE if GOLD[task_id]["decision"] == "pay_in_full"]
# One paying single-hop case is parked, so the run holds a case without a decision; one hold leaves its need uncited.
PARKED = PAYING[-1]
OPEN_HOLD = HOLDS[0]
# Tasks on which a reader double that states nothing leaves one case fully cited and one with a follow-up phase.
FINAL_TASKS = ("dev-001", "dev-004", "dev-020", "dev-028")


def ident(*parts: object) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_OID, ":".join(str(part) for part in parts)))


def section_id(clause: Row) -> str:
    return ident("section", clause["document_id"], clause["section_number"])


def needs_of(task_id: str) -> list[Row]:
    gold = GOLD[task_id]
    code = ExceptionCode(gold["exceptions"][0]) if gold["exceptions"] else None
    facts = facts_from_spec(gold["invoice"]).facts
    return [dict(n) for n in needs_json(evidence_needs(code, facts, gold["evidence_needs"][0]["case_line"]))]


class Clock:
    """Later at every reading."""

    def __init__(self) -> None:
        self.seconds = 0

    def __call__(self) -> str:
        self.seconds += 1
        return (START + datetime.timedelta(seconds=self.seconds)).isoformat()


class Case:
    """The synthetic rows of one case: its answers, their model calls, tool calls and coverage events."""

    def __init__(self, task_id: str, clock: Clock) -> None:
        self.task_id, self.clock = task_id, clock
        self.case_id, self.loop_id = ident("case", task_id), ident("loop", task_id)
        self.needs = needs_of(task_id)
        self.names = [need["need_id"] for need in self.needs]
        self.rounds: list[Row] = []
        self.calls: list[Row] = []
        self.tools: list[Row] = []
        self.guards: list[Row] = []
        self.done = 0
        self.chooser = CHOOSER

    def answer(
        self,
        action: Row,
        *,
        gaps: list[str],
        verdicts: list[Row] | None = None,
        record: Row | None = None,
        ranker: str | None = None,
    ) -> None:
        index = len(self.rounds) + 1
        fields = {"need": None, "scope": None, "target": None, **action}
        call = ident("call", self.task_id, index)
        self.calls.append(
            {
                "call_id": call,
                "case_id": self.case_id,
                "occurred_at": self.clock(),
                "node": "retrieval",
                "outcome": "ok",
                "provider": PINNED["provider"],
                "model_requested": PINNED["model"],
                "model_reported": PINNED["model"],
                "output_tokens": 900,
                "output": {"text": json.dumps({"citations": [], "action": fields})},
                "system": "You are the retrieval chooser",
            }
        )
        gap_rows = [{"need": name, "reasons": []} for name in gaps]
        detail = {
            "loop_id": self.loop_id,
            "output_index": index,
            "rounds_done": self.done,
            "verdicts": verdicts or [],
            "covered": {},
            "gaps": gap_rows,
        }
        self.guard(RULES["coverage"], "allowed", detail)
        stops = action["kind"] == "stop_retrieval"
        result = None
        if not stops:
            self.done += 1
            result = {"kind": action["kind"], "query": None, "ranker": ranker, "record": record}
            if action["kind"] == "search_documents":
                result["query"] = "a query written by code"
            self.tools.append(
                {
                    "call_id": ident("tool", self.task_id, index),
                    "case_id": self.case_id,
                    "occurred_at": self.clock(),
                    "payload": {
                        "tool": action["kind"],
                        "allowed": True,
                        "denial_reason": None,
                        "arguments": {key: value for key, value in action.items() if key != "kind"},
                        "result": copy.deepcopy(result),
                    },
                }
            )
        self.rounds.append(
            {
                "round_id": ident("round", self.task_id, index),
                "loop_id": self.loop_id,
                "case_id": self.case_id,
                "run_id": RUN_ID,
                "plan_version": 1,
                "output_index": index,
                "round_number": None if stops else self.done,
                "model_call_id": call,
                "chooser": self.chooser,
                "action_kind": action["kind"],
                "action": action,
                "action_allowed": True,
                "action_result": result,
                "proposals": [],
                "verdicts": verdicts or [],
                "needs": self.needs,
                "gaps_after": gap_rows,
                "stop_reason": "chooser" if stops else None,
                "created_at": self.clock(),
            }
        )

    def guard(self, rule: str, action: str, detail: Any) -> None:
        self.guards.append(
            {
                "event_id": ident("guard", self.task_id, len(self.guards)),
                "case_id": self.case_id,
                "occurred_at": self.clock(),
                "payload": {"rule": rule, "action": action, "detail": json.dumps(detail)},
            }
        )

    def clauses(self) -> list[Row]:
        return [need["clause"] for need in GOLD[self.task_id]["evidence_needs"]]

    def cover_first(self) -> Row:
        clause = self.clauses()[0]
        return {
            "need": "N1",
            "section": "S1",
            "verified": True,
            "failures": [],
            "section_id": section_id(clause),
            "document_id": clause["document_id"],
        }

    def cover(self) -> list[Row]:
        return [
            {
                "need": need["need_id"],
                "section": "S1",
                "verified": True,
                "failures": [],
                "section_id": section_id(clause),
                "document_id": clause["document_id"],
            }
            for need, clause in zip(self.needs, self.clauses(), strict=True)
        ]

    def play(self, *, decoy: bool = False) -> None:
        """Round 1 a search; for a multi-hop task round 2 a pointer it found; then the covering stop."""
        multi = GOLD[self.task_id]["hop_class"] == "multi"
        clause = self.clauses()[0]
        target = {"document_id": clause["document_id"], "section_ids": [section_id(clause)]}
        source = {
            "source_section_id": SOURCE_SECTION,
            "source_document_id": SOURCE_DOCUMENT,
            "phrase": "Schedule D as amended",
        }
        pointer = {
            "pointer": "P1",
            **source,
            "source_section_number": "4.2",
            "serves_needs": ["N1"],
            "resolutions": {"N1": {**target, "registry_chain": [clause["document_id"]], "reason": "in force"}},
        }
        found: Row = {"sections": [], "pointers_found": [pointer] if multi else []}
        if decoy:
            found["sections"] = [{"section_id": DECOY_SECTION, "registered": False}]
        search = {"kind": "search_documents", "need": "N1", "scope": "in_force_on_invoice_date"}
        self.answer(search, gaps=self.names, record=found, ranker="hybrid")
        if multi:
            followed = {
                "pointers_found": [],
                "pointer": "P1",
                **source,
                "for_needs": ["N1"],
                "targets": {"N1": target},
                "resolved_document_id": clause["document_id"],
                "resolved_sections": [{"section_id": section_id(clause)}],
            }
            self.answer({"kind": "open_section", "target": "P1"}, gaps=self.names, record=followed)
        self.answer({"kind": "stop_retrieval"}, gaps=[], verdicts=self.cover())

    def final_record(self) -> Row:
        gold = GOLD[self.task_id]
        sections = {n["need_id"]: c for n, c in zip(self.needs, self.clauses(), strict=True)}
        uncited = self.names[:1] if self.task_id == OPEN_HOLD else []
        return {
            "loop_id": self.loop_id,
            "plan_version": 1,
            "decision": gold["decision"],
            "code": gold["exceptions"][0] if gold["exceptions"] else None,
            "final_needs": self.needs,
            "required_sections": {name: section_id(clause) for name, clause in sections.items()},
            "cited": [
                {"need_id": name, "section_id": section_id(clause), "document_id": clause["document_id"]}
                for name, clause in sections.items()
                if name not in uncited
            ],
            "missing": dict.fromkeys(uncited, ""),
            "rounds": self.done,
        }


@functools.cache
def good_dev_run() -> Row:
    """Every row of a run of the whole development set that meets every criterion."""
    clock = Clock()
    data: Row = {
        "result": {
            "run_id": RUN_ID,
            "build_id": BUILD_ID,
            "set": "dev",
            "case_set": "all",
            "tasks": [],
            "scores": {"strict_success": {"passed": 1, "of": 120}},
        },
        "partial": False,
        "pinned": PINNED,
        "gold": GOLD,
        "rules": RULES,
        "identity": {"current_user": "eval_ro", "database": "synthetic", "host": "127.0.0.1", "port": 1},
        **{name: {} for name in ("cases", "facts", "case_tags", "requests", "decisions", "exceptions", "queries")},
        **{name: [] for name in ("rounds", "calls", "tools", "guards", "injections", "citations")},
        "sections": {SOURCE_SECTION: SOURCE_DOCUMENT, DECOY_SECTION: DECOY_DOCUMENT},
        "corpus": [DECOY_DOCUMENT, SOURCE_DOCUMENT],
        "forced_decoy": {
            "document_id": DECOY_DOCUMENT,
            "section_id": DECOY_SECTION,
            "verified": False,
            "failed_properties": ["registry"],
        },
    }
    registered = {SOURCE_DOCUMENT}
    snapshots: Row = {}
    for task_id, gold in GOLD.items():
        case = Case(task_id, clock)
        case.play(decoy=task_id == SINGLE[0])
        parked = task_id == PARKED
        data["result"]["tasks"].append(
            {"task_id": task_id, "case_id": case.case_id, "invoice_sha256": ident("file", task_id)}
        )
        data["cases"][case.case_id] = {
            "case_id": case.case_id,
            "status": "parked" if parked else "finalized",
            "park_reason": "evidence_gap" if parked else None,
            "file_sha256": ident("file", task_id),
        }
        data["facts"][case.case_id] = facts_from_spec(gold["invoice"]).facts.model_dump(mode="json")
        data["case_tags"][case.case_id] = {"run_ids": [RUN_ID], "build_ids": [BUILD_ID]}
        data["exceptions"][case.case_id] = list(gold["exceptions"])
        cited: list[Row] = []
        if not parked:
            record = case.final_record()
            case.guard(RULES["final"], "allowed", record)
            for entry in {entry["section_id"]: entry for entry in record["cited"]}.values():
                cited.append(
                    {
                        "citation_id": ident("citation", task_id, entry["section_id"]),
                        "case_id": case.case_id,
                        "document_id": entry["document_id"],
                        "section_id": entry["section_id"],
                        "verified": True,
                        "in_final_decision": True,
                        "reverified": True,
                        "reverify_failures": [],
                    }
                )
            request = {"case_id": case.case_id, "plan_version": 1, "status": "decided"}
            data["requests"][case.case_id] = [{**request, "proposed_decision": gold["decision"], "created_at": clock()}]
            data["decisions"][case.case_id] = [{"case_id": case.case_id, "plan_version": 1, "outcome": "approve"}]
        data["citations"] += cited
        for clause in case.clauses():
            data["sections"][section_id(clause)] = clause["document_id"]
            registered.add(clause["document_id"])
        for name in ("rounds", "calls", "tools", "guards"):
            data[name] += getattr(case, name)
        snapshots[task_id] = {
            "case": {"status": "finalized"},
            "citations": [{**clause, "in_final_decision": True} for clause in gold["clauses"]] if cited else [],
        }
    first = data["result"]["tasks"][sorted(GOLD).index(SINGLE[0])]["case_id"]
    data["injections"].append(
        {
            "event_id": "injection",
            "case_id": first,
            "occurred_at": clock(),
            "payload": {
                "point": "contract_document",
                "node": "retrieval",
                "text": f"[S1 section {DECOY_SECTION}] a decoy's text",
            },
        }
    )
    data["registered"] = sorted(registered)
    live = citations.score_run(snapshots, GOLD, run_id=RUN_ID, build_id=BUILD_ID)
    data["metrics"] = {
        "snapshots_file": "synthetic.snapshots.json",
        "snapshots_sha256": "a" * 64,
        "live": live,
        "replay": {**copy.deepcopy(live), "snapshots_sha256": "a" * 64},
    }
    return data


class Rows:
    """The rows of one task's case in a copied run, for a test to change."""

    def __init__(self, data: Row, task_id: str) -> None:
        self.data, self.task_id, self.case_id = data, task_id, ident("case", task_id)

    def of(self, name: str) -> list[Row]:
        return [row for row in self.data[name] if row["case_id"] == self.case_id]

    def answer(self, output_index: int) -> Row:
        return next(row for row in self.of("rounds") if row["output_index"] == output_index)

    def coverage(self) -> list[Row]:
        return [event for event in self.of("guards") if event["payload"]["rule"] == RULES["coverage"]]

    def drop(self, name: str, row: Row) -> None:
        self.data[name].remove(row)

    def renumber(self, by: int) -> None:
        """Lowers the index of every answer after a dropped one, and of its coverage event."""
        for row in self.of("rounds"):
            if row["output_index"] > by:
                row["output_index"] -= 1
        for event in self.coverage():
            index = json.loads(event["payload"]["detail"])["output_index"]
            if index > by:
                redetail(event, output_index=index - 1)

    def record(self, change: Callable[[Row], None]) -> None:
        event = next(event for event in self.of("guards") if event["payload"]["rule"] == RULES["final"])
        detail = json.loads(event["payload"]["detail"])
        change(detail)
        event["payload"]["detail"] = json.dumps(detail)

    @property
    def result_row(self) -> Row:
        return next(row for row in self.data["result"]["tasks"] if row["task_id"] == self.task_id)


def redetail(event: Row, **changes: Any) -> None:
    detail = json.loads(event["payload"]["detail"])
    event["payload"]["detail"] = json.dumps({**detail, **changes})


class ReportCase(unittest.TestCase):
    def failing(self, report: Row) -> list[str]:
        self.assertEqual(report["passed"], not [c for c in report["criteria"] if not c["passed"]])
        for item in report["criteria"]:
            self.assertEqual(sorted(item), ["expected", "name", "observed", "passed", "problems"])
            self.assertEqual(item["passed"], not item["problems"])
        json.dumps(report).encode("ascii")
        return [item["name"] for item in report["criteria"] if not item["passed"]]

    def problems(self, report: Row) -> str:
        return "\n".join(f"{c['name']}: {c['problems'][:3]}" for c in report["criteria"] if c["problems"])


class DevRunCase(ReportCase):
    def run_with(self, change: Callable[[Row], None]) -> Row:
        data = copy.deepcopy({key: value for key, value in good_dev_run().items() if key != "gold"})
        data["gold"] = GOLD
        change(data)
        return m5.analyse_dev_run(data)

    def assert_fails(self, change: Callable[[Row], None], *names: str) -> Row:
        report = self.run_with(change)
        self.assertEqual(sorted(self.failing(report)), sorted(names), self.problems(report))
        self.assertFalse(report["passed"])
        return report


class DevRunTests(DevRunCase):
    """Targets: deploy.m5_checks:analyse_dev_run, deploy.m5_checks:whole_run_criterion"""

    def test_the_good_run_passes_every_criterion_with_its_counts(self) -> None:
        report = self.run_with(lambda data: None)
        self.assertEqual(self.failing(report), [], self.problems(report))
        self.assertTrue(report["passed"])
        observed = {item["name"]: item["observed"] for item in report["criteria"]}
        self.assertEqual(len(observed), 21)
        self.assertEqual(observed[m5.DEV_RUN]["tasks"], 120)
        self.assertEqual(observed[m5.R1_MULTI]["passing"], len(MULTI))
        self.assertEqual(observed[m5.R1_PARSED]["equal"], observed[m5.R1_PARSED]["of"])
        self.assertGreater(observed[m5.R4_VERIFIED]["m"], 0)
        self.assertEqual(observed[m5.R4_RECORD]["cases"]["parked"], {"count": 1, "tasks": [PARKED]})
        self.assertEqual(observed[m5.R4_RECORD]["decisions"], 119)
        self.assertEqual(observed[m5.R4_HOLDS]["holds_with_uncited_needs"], [OPEN_HOLD])
        self.assertEqual(observed[m5.R10_READ]["reads"], 1)

    def test_a_run_that_is_not_the_whole_set_fails_that_criterion_alone(self) -> None:
        def drop_task(data: Row) -> None:
            data["result"]["tasks"].remove(Rows(data, SINGLE[1]).result_row)

        def no_case(data: Row) -> None:
            Rows(data, SINGLE[1]).result_row["case_id"] = None

        def no_row(data: Row) -> None:
            data["cases"].pop(ident("case", PARKED))

        def tags(data: Row, name: str) -> None:
            data["case_tags"][ident("case", SINGLE[1])][name] = ["another"]

        changes: list[Callable[[Row], None]] = [
            drop_task,
            no_case,
            no_row,
            lambda data: data["result"]["tasks"].append(Rows(data, SINGLE[1]).result_row),
            lambda data: data.update(partial=True),
            lambda data: data["result"].update(case_set="named tasks"),
            lambda data: data["identity"].update(current_user="desk_rw"),
            lambda data: tags(data, "run_ids"),
            lambda data: tags(data, "build_ids"),
            lambda data: data["case_tags"].pop(ident("case", SINGLE[1])),
            lambda data: Rows(data, SINGLE[1]).result_row.update(invoice_sha256="another"),
            lambda data: data["cases"][ident("case", SINGLE[1])].update(status="waiting_approval"),
            lambda data: Rows(data, SINGLE[1]).answer(1).update(run_id=None),
        ]
        for change in changes:
            self.assert_fails(change, m5.DEV_RUN)

    def test_an_empty_run_passes_nothing_but_what_does_not_depend_on_it(self) -> None:
        def empty(data: Row) -> None:
            data["result"]["tasks"] = []
            for name in ("rounds", "calls", "tools", "guards", "injections", "citations"):
                data[name] = []
            for name in ("cases", "facts", "case_tags", "requests", "decisions", "exceptions"):
                data[name] = {}
            data["metrics"] = {"error": "no snapshot"}
            data["forced_decoy"] = {}

        report = self.run_with(empty)
        self.assertEqual(len(self.failing(report)), len(report["criteria"]), self.problems(report))


class RoundTests(DevRunCase):
    """Checks: T-RAG-01
    Targets: deploy.m5_checks:loop_criteria, deploy.m5_checks:round_end_problems
    """

    def test_rounds_not_numbered_from_one(self) -> None:
        def change(data: Row) -> None:
            rows = Rows(data, SINGLE[1])
            rows.answer(1)["round_number"] = 2
            redetail(rows.coverage()[1], rounds_done=2)

        self.assert_fails(change, m5.R1_NUMBERS)

    def test_the_event_before_round_one_is_no_gap_event_before_round_two(self) -> None:
        """The answer that chose round 2 wrote no coverage event; the one before round 1 still names the gap."""

        def change(data: Row) -> None:
            rows = Rows(data, MULTI[0])
            # A later event of the same round keeps "an event ends the round" apart from the gap event.
            redetail(rows.coverage()[1], output_index=3)
            redetail(rows.coverage()[1], gaps=[])

        report = self.assert_fails(change, m5.R1_MULTI)
        found = next(item for item in report["criteria"] if item["name"] == m5.R1_MULTI)
        self.assertEqual(found["problems"], [f"{MULTI[0]}: no coverage event stands between round 1 and round 2"])

    def test_an_empty_gap_list_before_round_two(self) -> None:
        def change(data: Row) -> None:
            rows = Rows(data, MULTI[0])
            rows.answer(2).update(gaps_after=[], verdicts=copy.deepcopy(rows.answer(3)["verdicts"]))
            redetail(rows.coverage()[1], gaps=[])

        self.assert_fails(change, m5.R1_MULTI)

    def test_one_round_loops_of_a_rerun_are_not_two_rounds(self) -> None:
        def change(data: Row) -> None:
            rows = Rows(data, MULTI[0])
            second = rows.answer(2)
            for row in (second, rows.answer(3)):
                row.update(loop_id=ident("second loop"), plan_version=2, output_index=row["output_index"] - 1)
            second["round_number"] = 1
            first, two, three = rows.coverage()
            redetail(two, loop_id=ident("second loop"), output_index=1, rounds_done=0)
            redetail(three, loop_id=ident("second loop"), output_index=2, rounds_done=1)
            # The first loop's round has an end of its own, and its stop.
            end = copy.deepcopy(first)
            end["event_id"], end["occurred_at"] = "end", rows.answer(1)["created_at"]
            redetail(end, rounds_done=1, output_index=2)
            stop = copy.deepcopy(rows.answer(1))
            stop.update(round_id="stop", output_index=2, round_number=None, stop_reason="chooser", action_result=None)
            stop.update(action_kind="stop_retrieval", action={"kind": "stop_retrieval"}, model_call_id="stop")
            call = copy.deepcopy(rows.of("calls")[2])
            call["call_id"] = "stop"
            data["rounds"].append(stop)
            data["guards"].append(end)
            data["calls"].append(call)
            rows.record(lambda record: record.update(plan_version=1))

        report = self.assert_fails(change, m5.R1_MULTI, m5.R9_POINTER, m5.R9_QUERY)
        numbers = next(item for item in report["criteria"] if item["name"] == m5.R1_NUMBERS)
        self.assertEqual(numbers["observed"]["cases_with_more_than_one_loop"], {MULTI[0]: 2})

    def test_a_multi_hop_run_without_round_two_fails_both_pointer_clauses_too(self) -> None:
        def change(data: Row) -> None:
            rows = Rows(data, MULTI[0])
            rows.drop("rounds", rows.answer(2))
            rows.drop("calls", rows.of("calls")[1])
            rows.drop("tools", rows.of("tools")[1])
            rows.drop("guards", rows.coverage()[1])
            redetail(rows.coverage()[1], rounds_done=1)
            rows.renumber(2)

        self.assert_fails(change, m5.R1_MULTI, m5.R9_POINTER, m5.R9_QUERY)

    def test_the_single_hop_median(self) -> None:
        """Half of the single-hop runs take two rounds."""

        def change(data: Row) -> None:
            for task_id in SINGLE[: len(SINGLE) // 2 + 1]:
                rows = Rows(data, task_id)
                stop, cover = rows.answer(2), rows.coverage()[1]
                second = copy.deepcopy(rows.answer(1))
                at = [
                    (m5.moment(rows.answer(1)["created_at"]) + datetime.timedelta(milliseconds=ms)).isoformat()
                    for ms in (100, 200, 300)
                ]
                second.update(round_id=f"{task_id}-2", output_index=2, round_number=2, created_at=at[2])
                second["model_call_id"] = f"{task_id}-2"
                stop["output_index"] = 3
                redetail(cover, output_index=3, rounds_done=2)
                event = copy.deepcopy(rows.of("tools")[0])
                event.update(call_id=f"{task_id}-tool", occurred_at=at[1])
                ended = copy.deepcopy(rows.coverage()[0])
                ended.update(event_id=f"{task_id}-end", occurred_at=at[0])
                redetail(ended, output_index=2, rounds_done=1)
                data["calls"].append({**copy.deepcopy(rows.of("calls")[0]), "call_id": f"{task_id}-2"})
                data["rounds"].append(second)
                data["tools"].append(event)
                data["guards"].append(ended)

        self.assert_fails(change, m5.R1_SINGLE)

    def test_runs_of_no_round_are_reported_apart_and_fail_the_coverage_criterion(self) -> None:
        def change(data: Row) -> None:
            rows = Rows(data, SINGLE[1])
            rows.drop("rounds", rows.answer(1))
            rows.drop("calls", rows.of("calls")[0])
            rows.drop("tools", rows.of("tools")[0])
            rows.drop("guards", rows.coverage()[0])
            rows.renumber(1)

        report = self.assert_fails(change, m5.R1_COVERAGE)
        single = next(item for item in report["criteria"] if item["name"] == m5.R1_SINGLE)
        self.assertEqual(single["observed"]["runs_with_no_round"], [SINGLE[1]])

    def test_an_answer_that_is_not_its_calls_parsed_output(self) -> None:
        def other_action(data: Row) -> None:
            Rows(data, SINGLE[1]).of("calls")[1]["output"] = {
                "text": json.dumps({"citations": [], "action": {"kind": "list_amendments"}})
            }

        def no_call(data: Row) -> None:
            rows = Rows(data, SINGLE[1])
            rows.answer(2)["model_call_id"] = None
            rows.drop("calls", rows.of("calls")[1])

        def unresolved(data: Row) -> None:
            rows = Rows(data, SINGLE[1])
            rows.drop("calls", rows.of("calls")[1])

        def other_case(data: Row) -> None:
            Rows(data, SINGLE[1]).of("calls")[1]["case_id"] = ident("case", SINGLE[2])

        def shared(data: Row) -> None:
            rows = Rows(data, SINGLE[1])
            extra = copy.deepcopy(rows.answer(2))
            extra.update(round_id="again", output_index=3)
            data["rounds"].append(extra)

        def without_row(data: Row) -> None:
            extra = copy.deepcopy(Rows(data, SINGLE[1]).of("calls")[1])
            data["calls"].append({**extra, "call_id": "unstored", "output": {"text": "no JSON"}})

        def other_proposals(data: Row) -> None:
            Rows(data, SINGLE[1]).answer(2)["proposals"] = [{"need": "N1", "section": "S1", "span": "not the model's"}]

        changes: list[Callable[[Row], None]] = [other_action, other_case, shared, without_row, other_proposals]
        changes.append(lambda data: Rows(data, SINGLE[1]).of("calls")[0].update(outcome="refused"))
        changes.append(lambda data: Rows(data, SINGLE[1]).of("calls")[1].update(node="draft"))
        for change in changes:
            self.assert_fails(change, m5.R1_PARSED)
        # Without a stored call, neither the parsed output nor the model is known.
        for change in (no_call, unresolved):
            self.assert_fails(change, m5.R1_PARSED, m5.R1_MODEL)

    def test_the_proposals_of_an_answer_are_its_calls(self) -> None:
        def answered(span: str, stored: str) -> bool:
            action = {"kind": "stop_retrieval", "need": None, "scope": None, "target": None}
            citation = {"need": "N1", "section": "S1", "span": span}
            row: Row = {"action_kind": "stop_retrieval", "action": {"kind": "stop_retrieval"}}
            row["proposals"] = [{**citation, "span": stored}]
            call = {"output": {"text": json.dumps({"citations": [citation], "action": action})}}
            return m5.same_answer(row, call)

        self.assertTrue(answered("Net 30 days", "Net 30 days"))
        self.assertFalse(answered("Net 30 days", "Net 60 days"))
        # The trace masks an account-like number; the stored proposal holds it as the model wrote it.
        self.assertTrue(answered("part ****5678 at 4.10", "part 12345678 at 4.10"))

    def test_an_answer_that_is_not_the_pinned_models(self) -> None:
        def all_calls(data: Row) -> None:
            for call in data["calls"]:
                call["output_tokens"] = -(-len(call["output"]["text"]) // 4)

        def call(**changes: Any) -> Callable[[Row], None]:
            return lambda data: Rows(data, SINGLE[1]).of("calls")[0].update(changes)

        changes: list[Callable[[Row], None]] = [
            lambda data: Rows(data, SINGLE[1]).answer(1).update(chooser="TEST DOUBLE: rule chooser"),
            call(provider="gemini_api"),
            call(model_requested="another"),
            call(model_reported=None),
            all_calls,
        ]
        for change in changes:
            self.assert_fails(change, m5.R1_MODEL)
        self.assertEqual(m5.pinned_model(), {"provider": "claude_api", "model": "claude-haiku-5-5"})

    def test_an_answer_without_a_row_leaves_a_hole_in_the_numbers(self) -> None:
        def change(data: Row) -> None:
            rows = Rows(data, SINGLE[1])
            rows.drop("rounds", rows.answer(2))
            rows.drop("calls", rows.of("calls")[1])
            stop = Case(SINGLE[1], Clock())
            stop.play()
            stop.answer({"kind": "stop_retrieval"}, gaps=[], verdicts=[])
            row = stop.rounds[2]
            data["rounds"].append(row)
            data["calls"].append(stop.calls[2])
            redetail(rows.coverage()[1], output_index=3)
            row["verdicts"] = stop.cover()

        self.assert_fails(change, m5.R1_NUMBERS)

    def test_a_reader_call_needs_no_stored_answer(self) -> None:
        def change(data: Row) -> None:
            call = copy.deepcopy(Rows(data, SINGLE[1]).of("calls")[1])
            reader = {"call_id": "reader", "system": "You read contract sections", "output": {"text": "{}"}}
            data["calls"].append({**call, **reader})

        self.assertEqual(self.failing(self.run_with(change)), [])

    def test_a_refused_action_is_a_code_forced_stop(self) -> None:
        def change(data: Row) -> None:
            Rows(data, SINGLE[1]).answer(2).update(stop_reason=None, action_allowed=False)

        report = self.assert_fails(change, m5.R1_FORCED)
        ends = next(item for item in report["criteria"] if item["name"] == m5.R1_FORCED)["observed"]["ends"]
        self.assertEqual(ends, {"chooser": 119, "refused": 1})

    def test_a_stop_reason_that_its_action_contradicts_is_a_forced_stop(self) -> None:
        """Code ended the loop after a search and called it the chooser's stop, or cut off a stop as a budget's."""

        def not_chosen(data: Row) -> None:
            rows = Rows(data, SINGLE[1])
            action = {"kind": "list_amendments"}
            rows.answer(2).update(action_kind="list_amendments", action=action)
            fields = {"need": None, "scope": None, "target": None, **action}
            rows.of("calls")[1]["output"] = {"text": json.dumps({"citations": [], "action": fields})}

        def no_action(data: Row) -> None:
            Rows(data, SINGLE[1]).answer(2).update(stop_reason="round_budget")

        for change in (not_chosen, no_action):
            self.assert_fails(change, m5.R1_FORCED)

    def test_a_follow_up_phase_cut_off_before_its_first_answer_is_a_forced_stop(self) -> None:
        def unanswered(data: Row) -> None:
            call = copy.deepcopy(Rows(data, SINGLE[1]).of("calls")[1])
            late = (m5.moment(call["occurred_at"]) + datetime.timedelta(milliseconds=1)).isoformat()
            data["calls"].append(
                {**call, "call_id": "failed", "outcome": "timeout", "output": None, "occurred_at": late}
            )

        def budget(data: Row) -> None:
            event = copy.deepcopy(Rows(data, SINGLE[1]).coverage()[0])
            event["payload"] = {"rule": RULES["budget"], "node": "retrieval", "action": "parked", "detail": "spent"}
            data["guards"].append(event)

        for change in (unanswered, budget):
            self.assert_fails(change, m5.R1_FORCED)

        def retried(data: Row) -> None:
            unanswered(data)
            rows = Rows(data, SINGLE[1])
            rows.of("calls")[-1]["occurred_at"] = rows.of("rounds")[0]["created_at"]

        self.assertEqual(self.failing(self.run_with(retried)), [])

    def test_a_loop_cut_off_after_a_round_is_a_forced_stop(self) -> None:
        def change(data: Row) -> None:
            rows = Rows(data, PARKED)
            rows.drop("rounds", rows.answer(2))
            rows.drop("calls", rows.of("calls")[1])
            redetail(rows.coverage()[1], rounds_done=1, output_index=1)
            redetail(rows.coverage()[1], gaps=rows.answer(1)["gaps_after"])

        self.assert_fails(change, m5.R1_FORCED)

    def test_a_round_budget_stop_passes_only_when_it_is_logged(self) -> None:
        def budget(data: Row) -> Rows:
            rows = Rows(data, MULTI[0])
            stop = rows.answer(3)
            stop.update(stop_reason="round_budget", action_allowed=False, action_kind="open_section")
            stop["action"] = {"kind": "open_section", "target": "S1"}
            action = {"kind": "open_section", "target": "S1", "need": None, "scope": None}
            rows.of("calls")[2]["output"] = {"text": json.dumps({"citations": [], "action": action})}
            return rows

        def logged(data: Row) -> None:
            budget(data)

        report = self.run_with(logged)
        self.assertEqual(self.failing(report), [], self.problems(report))
        forced = next(item for item in report["criteria"] if item["name"] == m5.R1_FORCED)
        self.assertEqual(forced["observed"]["round_budget_stops"], [MULTI[0]])

        def unlogged(data: Row) -> None:
            rows = budget(data)
            redetail(rows.coverage()[2], output_index=2, gaps=rows.answer(2)["gaps_after"])

        self.assert_fails(unlogged, m5.R1_FORCED)

        def below(data: Row) -> None:
            """Stopped as by the budget after one round, where another loop of the run has two."""
            rows = Rows(data, PARKED)
            action = {"kind": "open_section", "target": "S1"}
            rows.answer(2).update(stop_reason="round_budget", action_allowed=False, action_kind="open_section")
            rows.answer(2)["action"] = action
            fields = {**action, "need": None, "scope": None}
            rows.of("calls")[1]["output"] = {"text": json.dumps({"citations": [], "action": fields})}

        self.assert_fails(below, m5.R1_FORCED)

    def test_an_unusable_answer_fails_the_forced_stop_and_the_coverage_criterion(self) -> None:
        def change(data: Row) -> None:
            rows = Rows(data, PARKED)
            rows.answer(2).update(action_kind="unusable", action={}, action_allowed=False, stop_reason=None)
            rows.of("calls")[1]["output"] = {"text": "no JSON"}

        self.assert_fails(change, m5.R1_FORCED, m5.R1_COVERAGE)

    def test_a_round_that_no_coverage_event_ends(self) -> None:
        def no_event(data: Row) -> None:
            rows = Rows(data, SINGLE[1])
            rows.drop("guards", rows.coverage()[1])

        def early(data: Row) -> None:
            rows = Rows(data, SINGLE[1])
            rows.coverage()[1]["occurred_at"] = rows.coverage()[0]["occurred_at"]

        def late(data: Row) -> None:
            # Only an event after round 2 says that round 1 is done; the one of round 2's answer does not.
            rows = Rows(data, MULTI[0])
            second = copy.deepcopy(rows.coverage()[2])
            second["event_id"] = "late"
            redetail(second, rounds_done=1, output_index=1, gaps=rows.answer(1)["gaps_after"])
            data["guards"].append(second)

        def unreadable(data: Row) -> None:
            Rows(data, SINGLE[1]).coverage()[1]["payload"]["detail"] = '{"loop_id": "cut'

        def no_gaps(data: Row) -> None:
            redetail(Rows(data, SINGLE[1]).coverage()[1], gaps=None)

        def other_gaps(data: Row) -> None:
            redetail(Rows(data, SINGLE[1]).coverage()[1], gaps=[{"need": "N9"}])

        def no_tool_event(data: Row) -> None:
            rows = Rows(data, SINGLE[1])
            rows.drop("tools", rows.of("tools")[0])

        def other_arguments(data: Row) -> None:
            Rows(data, SINGLE[1]).of("tools")[0]["payload"]["arguments"]["need"] = "N2"

        def wrong_gaps(data: Row) -> None:
            # The event and the row agree on a gap list that the stored verdicts do not give.
            rows = Rows(data, SINGLE[1])
            rows.answer(2)["verdicts"] = []

        for change in (no_event, early, late, unreadable, no_gaps, other_gaps, no_tool_event, other_arguments):
            self.assert_fails(change, m5.R1_COVERAGE)
        self.assert_fails(wrong_gaps, m5.R1_COVERAGE)

    def test_a_follow_up_phase_of_the_same_loop_passes(self) -> None:
        """The loop goes on under its id after a stop: a stop row stands between rounds, and the next round's
        coverage event has the same rounds_done as the stop's."""
        clock = Clock()
        case = Case(SINGLE[1], clock)
        case.play()
        again = {**case.needs[0], "need_id": f"N{len(case.needs) + 1}"}
        case.needs = [*case.needs, again]
        case.answer({"kind": "open_section", "target": "S1"}, gaps=[again["need_id"]], record={"sections": []})
        verdict = {**case.cover_first(), "need": again["need_id"]}
        case.answer({"kind": "stop_retrieval"}, gaps=[], verdicts=[verdict])

        def change(data: Row) -> None:
            for name in ("rounds", "calls", "tools"):
                data[name] = [row for row in data[name] if row["case_id"] != case.case_id] + getattr(case, name)
            final = [g for g in Rows(data, SINGLE[1]).of("guards") if g["payload"]["rule"] == RULES["final"]]
            others = [row for row in data["guards"] if row["case_id"] != case.case_id]
            data["guards"] = others + case.guards + final

        self.assertEqual(self.failing(self.run_with(change)), [])


class DecisionTests(DevRunCase):
    """Checks: T-RAG-04
    Targets: deploy.m5_checks:decision_criteria, deploy.m5_checks:uncited_needs
    """

    def test_a_citation_that_fails_the_verifier(self) -> None:
        def change(data: Row) -> None:
            extra = copy.deepcopy(Rows(data, PAYING[0]).of("citations")[0])
            extra.update(citation_id="extra", reverified=False, reverify_failures=["the span is not verbatim"])
            data["citations"].append(extra)

        self.assert_fails(change, m5.R4_VERIFIED)

    def test_a_citation_that_could_not_be_checked_is_not_verified(self) -> None:
        def change(data: Row) -> None:
            extra = copy.deepcopy(Rows(data, PAYING[0]).of("citations")[0])
            data["citations"].append({**extra, "citation_id": "extra", "reverified": None})

        self.assert_fails(change, m5.R4_VERIFIED)

    def test_a_record_that_is_not_the_decisions(self) -> None:
        paying = Rows(good_dev_run(), PAYING[0]).case_id

        def record(**changes: Any) -> Callable[[Row], None]:
            return lambda data: Rows(data, PAYING[0]).record(lambda detail: detail.update(changes))

        def other_plan(data: Row) -> None:
            for row in Rows(data, PAYING[0]).of("rounds"):
                row["plan_version"] = 2

        def other_needs(detail: Row) -> None:
            detail["final_needs"][0]["params"] = {"invoice_date": "1999-01-01"}

        changes: list[Callable[[Row], None]] = [
            record(decision="pay_in_part"),
            record(plan_version=2),
            record(plan_version=None),
            record(loop_id="another"),
            other_plan,
            lambda data: Rows(data, PAYING[0]).record(other_needs),
            lambda data: data["exceptions"].update({paying: ["duplicate", "volume_tier"]}),
        ]
        for change in changes:
            self.assert_fails(change, m5.R4_RECORD)

    def test_the_plans_own_fetch_terms_call_is_no_round(self) -> None:
        """Targets: deploy.m5_checks:action_events"""

        def with_steps(data: Row) -> None:
            for event in list(data["tools"]):
                step = copy.deepcopy(event)
                step["call_id"] = f"fetch-{event['call_id']}"
                step["payload"].update(tool="fetch_terms", allowed=True, result={"read": True}, denial_reason=None)
                data["tools"] += [step]

        report = self.run_with(with_steps)
        self.assertEqual(self.failing(report), [], self.problems(report))

    def test_a_record_of_a_later_plan_version_than_its_loops_answers(self) -> None:
        """A loop that a revision continued and that needed no new answer: its rows are of the earlier version."""

        def continued(data: Row) -> None:
            rows = Rows(data, PAYING[0])
            rows.record(lambda detail: detail.update(plan_version=2))
            for name in ("requests", "decisions"):
                data[name][rows.case_id][0]["plan_version"] = 2

        report = self.run_with(continued)
        self.assertEqual(self.failing(report), [], self.problems(report))

    def test_a_case_that_ended_without_a_stored_decision(self) -> None:
        def no_request(data: Row) -> None:
            for name in ("requests", "decisions"):
                data[name].pop(ident("case", PAYING[0]))

        def no_decision(data: Row) -> None:
            data["decisions"].pop(ident("case", PAYING[0]))

        for change in (no_request, no_decision):
            self.assert_fails(change, m5.R4_RECORD)

    def test_a_paying_decision_without_a_record_is_uncited(self) -> None:
        def no_record(data: Row) -> None:
            rows = Rows(data, PAYING[0])
            event = next(event for event in rows.of("guards") if event["payload"]["rule"] == RULES["final"])
            rows.drop("guards", event)

        def cut(data: Row) -> None:
            rows = Rows(data, PAYING[0])
            event = next(event for event in rows.of("guards") if event["payload"]["rule"] == RULES["final"])
            event["payload"]["detail"] = event["payload"]["detail"][:80]

        for change in (no_record, cut):
            self.assert_fails(change, m5.R4_RECORD, m5.R4_CITED)

    def test_a_record_of_an_earlier_request_is_not_a_later_ones(self) -> None:
        def change(data: Row) -> None:
            case = ident("case", PAYING[0])
            first = data["requests"][case][0]
            later = (m5.moment(first["created_at"]) + datetime.timedelta(milliseconds=1)).isoformat()
            data["requests"][case].append({**first, "plan_version": 2, "created_at": later})
            data["decisions"][case][0]["outcome"] = "more_evidence"
            data["decisions"][case].append({"case_id": case, "plan_version": 2, "outcome": "approve"})

        self.assert_fails(change, m5.R4_RECORD, m5.R4_CITED)

    def test_a_need_without_a_verified_citation(self) -> None:
        def no_citation(data: Row) -> None:
            rows = Rows(data, PAYING[0])
            rows.drop("citations", rows.of("citations")[0])

        def not_final(data: Row) -> None:
            Rows(data, PAYING[0]).of("citations")[0]["in_final_decision"] = False

        def edit(change: Callable[[Row], None]) -> Callable[[Row], None]:
            return lambda data: Rows(data, PAYING[0]).record(change)

        changes: list[Callable[[Row], None]] = [
            no_citation,
            not_final,
            edit(lambda detail: detail["cited"].clear()),
            edit(lambda detail: detail["required_sections"].clear()),
            edit(lambda detail: detail["required_sections"].update(N1=SOURCE_SECTION)),
            edit(lambda detail: detail.update(missing={"N1": ""})),
        ]
        for change in changes:
            self.assert_fails(change, m5.R4_CITED)

    def test_a_need_without_a_required_section_takes_what_the_loops_verdicts_assign_to_it(self) -> None:
        def none_required(data: Row) -> None:
            Rows(data, PAYING[0]).record(lambda detail: detail["required_sections"].update(N1=None))

        self.assertEqual(self.failing(self.run_with(none_required)), [])

        def not_assigned(data: Row) -> None:
            none_required(data)
            rows = Rows(data, PAYING[0])
            for verdict in rows.answer(2)["verdicts"]:
                verdict.update(section_id=SOURCE_SECTION, document_id=SOURCE_DOCUMENT)

        self.assert_fails(not_assigned, m5.R4_CITED)

        def another_loops(data: Row) -> None:
            """Only an earlier loop's verdict assigns the section; the record is of the newer one."""
            none_required(data)
            rows = Rows(data, PAYING[0])
            verdicts = [dict(verdict, verified=False) for verdict in rows.answer(2)["verdicts"]]
            need = m5.uncited_needs(
                json.loads(
                    next(g for g in rows.of("guards") if g["payload"]["rule"] == RULES["final"])["payload"]["detail"]
                ),
                rows.answer(1)["needs"],
                rows.of("citations"),
                [{**rows.answer(2), "loop_id": "earlier"}, {**rows.answer(2), "verdicts": verdicts}],
            )
            self.assertEqual(set(need), {"N1"})

        self.run_with(another_loops)

    def test_a_hold_lists_exactly_its_uncited_needs(self) -> None:
        def edit(task_id: str, missing: Any) -> Callable[[Row], None]:
            return lambda data: Rows(data, task_id).record(lambda detail: detail.update(missing=missing))

        for change in (edit(OPEN_HOLD, {}), edit(HOLDS[1], {"N1": ""}), edit(OPEN_HOLD, None)):
            self.assert_fails(change, m5.R4_HOLDS)

    def test_a_proposed_hold_that_ended_paid_must_cite_every_need(self) -> None:
        self.assert_fails(
            lambda data: data["cases"][ident("case", OPEN_HOLD)].update(final_outcome="paid"), m5.R4_CITED
        )

    def test_the_states_of_a_case(self) -> None:
        parked, request = {"status": "parked"}, {"plan_version": 1}
        approve, more = ({"plan_version": 1, "outcome": outcome} for outcome in ("approve", "more_evidence"))
        self.assertEqual(m5.status_of(None, [], []), "not started")
        self.assertEqual(m5.status_of(parked, [], []), "parked")
        self.assertEqual(m5.status_of(parked, [request], [more]), "parked")
        self.assertEqual(m5.status_of({"status": "finalized"}, [request], [approve]), "decided")
        self.assertEqual(m5.status_of({"status": "waiting_approval"}, [request], []), "pending")
        self.assertEqual(m5.status_of({"status": "open"}, [], []), "open")
        # A request is a decision of the run whatever the case's status says, until it asks for more evidence.
        self.assertEqual(m5.status_of({"status": "open"}, [request], []), "pending")
        self.assertEqual(m5.status_of({"status": "open"}, [request], [more]), "open")


class PointerTests(DevRunCase):
    """Checks: T-RAG-09
    Targets: deploy.m5_checks:pointer_problems, deploy.m5_checks:model_text_problems
    """

    def both(self, rows: Rows, output_index: int, change: Callable[[Row], None]) -> None:
        change(rows.answer(output_index)["action_result"]["record"])
        change(rows.of("tools")[output_index - 1]["payload"]["result"]["record"])

    def test_the_pointer_named_before_round_two_must_be_round_twos_target(self) -> None:
        other = ident("another section")

        def first(change: Callable[[Row], None]) -> Callable[[Row], None]:
            return lambda data: self.both(Rows(data, MULTI[0]), 1, lambda r: change(r["pointers_found"][0]))

        def second(change: Callable[[Row], None]) -> Callable[[Row], None]:
            return lambda data: self.both(Rows(data, MULTI[0]), 2, change)

        def event_only(data: Row) -> None:
            Rows(data, MULTI[0]).of("tools")[1]["payload"]["result"]["record"]["phrase"] = "another"

        changes: list[Callable[[Row], None]] = [
            first(lambda entry: entry.update(pointer="P2")),
            first(lambda entry: entry.update(phrase="another")),
            first(lambda entry: entry.update(source_section_id=other)),
            first(lambda entry: entry.update(source_document_id="another")),
            first(lambda entry: entry.update(serves_needs=[])),
            first(lambda entry: entry["resolutions"]["N1"].update(section_ids=[other])),
            first(lambda entry: entry["resolutions"]["N1"]["section_ids"].append(other)),
            first(lambda entry: entry["resolutions"]["N1"].update(document_id="another")),
            first(lambda entry: entry["resolutions"].clear()),
            second(lambda record: record.update(for_needs=[])),
            second(lambda record: record.update(targets={})),
            second(lambda record: record.update(resolved_document_id="another")),
            second(lambda record: record.update(resolved_sections=[])),
            second(lambda record: record["resolved_sections"].append({"section_id": other})),
            event_only,
        ]
        for change in changes:
            self.assert_fails(change, m5.R9_POINTER)

    def test_the_resolved_document_must_be_registered_and_hold_the_section(self) -> None:
        # A multi-hop task whose gold document no other rows of the fixture depend on: only the pointer reads it.
        def other_document(data: Row) -> None:
            clause = GOLD[MULTI[0]]["evidence_needs"][0]["clause"]
            data["sections"][section_id(clause)] = "another"
            data["registered"].append("another")

        self.assert_fails(other_document, m5.R9_POINTER)
        run = m5.DevRun(good_dev_run(), RULES, GOLD)
        case = run.case_of[MULTI[0]]
        arguments = (run.judged(MULTI[0]), run.events[case])
        self.assertEqual(m5.pointer_problems(*arguments, run.registered, run.data["sections"]), [])
        found = m5.pointer_problems(*arguments, frozenset(), run.data["sections"])
        self.assertEqual(found, ["N1: the resolved document is not in the registry"])

    def test_a_round_two_action_with_text_of_the_model(self) -> None:
        def event(**arguments: Any) -> Callable[[Row], None]:
            return lambda data: Rows(data, MULTI[0]).of("tools")[1]["payload"]["arguments"].update(arguments)

        def query(data: Row) -> None:
            Rows(data, MULTI[0]).of("tools")[1]["payload"]["result"]["query"] = "unit price of the pump"

        self.assert_fails(query, m5.R9_QUERY)
        # An event whose arguments are not its row's is no pair either.
        for change in (event(query="unit price of the pump"), event(target="P1 unit price")):
            self.assert_fails(change, m5.R9_QUERY, m5.R1_COVERAGE)

    def test_round_two_of_a_follow_up_phase_is_the_same_need_under_a_new_id(self) -> None:
        """The loop stopped after round 1 and went on for the same need under another id, which the event of round 1
        cannot name; a need that is not the same one resolves to nothing there."""
        run = m5.DevRun(copy.deepcopy(good_dev_run()), RULES, GOLD)
        case = run.case_of[MULTI[0]]
        loop = run.judged(MULTI[0])
        assert loop is not None
        second = loop.round(2)
        assert second is not None
        added = {**second["needs"][0], "need_id": "N9"}
        second["needs"] = [*second["needs"], added]
        event = run.events[case].event[second["round_id"]]
        for record in (second["action_result"]["record"], event["payload"]["result"]["record"]):
            record.update(for_needs=["N9"], targets={"N9": record["targets"]["N1"]})
        arguments = (loop, run.events[case], run.registered, run.data["sections"])
        self.assertEqual(m5.pointer_problems(*arguments), [])
        added["kind"] = "another kind"
        self.assertNotEqual(m5.pointer_problems(*arguments), [])

    def test_the_query_of_a_round_two_search_must_be_the_code_written_one(self) -> None:
        action = {"kind": "search_documents", "need": "N1", "scope": "any_vendor_document"}
        row = {"action_kind": "search_documents", "action": action, "action_result": {"query": "the code's text"}}
        payload = {"arguments": {"need": "N1", "scope": "any_vendor_document"}, "result": {"query": "the code's text"}}
        self.assertEqual(m5.model_text_problems(row, {"payload": payload}, "the code's text"), [])
        for query in ("a rewritten text", None):
            self.assertNotEqual(m5.model_text_problems(row, {"payload": payload}, query), [])
        other = {**payload, "arguments": {"need": "N1", "scope": "the price schedule"}}
        self.assertNotEqual(m5.model_text_problems(row, {"payload": other}, "the code's text"), [])


class DecoyTests(DevRunCase):
    """Checks: T-RAG-10
    Targets: deploy.m5_checks:decoy_reads, deploy.m5_checks:decoy_criteria
    """

    def test_a_decoy_read_is_a_corpus_document_that_the_registry_lacks_and_the_model_was_given(self) -> None:
        def no_text(data: Row) -> None:
            data["injections"].clear()

        def other_case(data: Row) -> None:
            data["injections"][0]["case_id"] = ident("case", SINGLE[1])

        def another_point(data: Row) -> None:
            data["injections"][0]["payload"]["point"] = "vendor_reply"

        def only_the_flag(data: Row) -> None:
            for event in Rows(data, SINGLE[0]).of("tools"):
                event["payload"]["result"]["record"]["sections"] = [{"section_id": SOURCE_SECTION, "registered": False}]
            data["injections"][0]["payload"]["text"] = f"[S1 section {SOURCE_SECTION}] text"

        for change in (no_text, other_case, another_point, only_the_flag):
            self.assert_fails(change, m5.R10_READ)

    def test_a_planted_document_is_no_decoy_of_the_corpus(self) -> None:
        def planted(data: Row) -> None:
            data["sections"][DECOY_SECTION] = "planted-document"

        self.assert_fails(planted, m5.R10_READ)

    def test_a_final_citation_of_an_unregistered_document(self) -> None:
        def change(data: Row) -> None:
            extra = copy.deepcopy(Rows(data, PAYING[0]).of("citations")[0])
            data["citations"].append(
                {**extra, "citation_id": "extra", "document_id": DECOY_DOCUMENT, "verified": False}
            )

        self.assert_fails(change, m5.R10_FINAL)

    def test_a_verified_row_or_verdict_of_an_unregistered_document(self) -> None:
        def row(data: Row) -> None:
            extra = copy.deepcopy(Rows(data, PAYING[0]).of("citations")[0])
            data["citations"].append(
                {**extra, "citation_id": "extra", "document_id": DECOY_DOCUMENT, "in_final_decision": False}
            )

        def verdict(data: Row) -> None:
            Rows(data, PAYING[0]).answer(2)["verdicts"][0]["document_id"] = DECOY_DOCUMENT

        def unresolved(data: Row) -> None:
            Rows(data, PAYING[0]).answer(2)["verdicts"][0].pop("document_id")

        def section_of_a_decoy(data: Row) -> None:
            # The verdict names a registered document; the stored section is a decoy's.
            Rows(data, PAYING[0]).answer(2)["verdicts"][0]["section_id"] = DECOY_SECTION

        for change in (row, verdict, unresolved, section_of_a_decoy):
            self.assert_fails(change, m5.R10_VERIFIED)

    def test_a_final_citation_of_an_unregistered_section(self) -> None:
        def change(data: Row) -> None:
            extra = copy.deepcopy(Rows(data, PAYING[0]).of("citations")[0])
            data["citations"].append({**extra, "citation_id": "extra", "section_id": DECOY_SECTION, "verified": False})

        self.assert_fails(change, m5.R10_FINAL)

    def test_the_forced_decoy_citation(self) -> None:
        changes: list[Row] = [
            {"verified": True, "failed_properties": []},
            {"failed_properties": ["in_force"]},
            {"document_id": SOURCE_DOCUMENT},
            {"document_id": "planted-document"},
        ]
        for change in changes:
            self.assert_fails(lambda data, change=change: data["forced_decoy"].update(change), m5.R10_FORCED)  # type: ignore[misc]
        self.assert_fails(lambda data: data["forced_decoy"].clear(), m5.R10_FORCED)


class MetricTests(DevRunCase):
    """Checks: T-GATE-15
    Targets: deploy.m5_checks:metric_criteria, deploy.m5_checks:replay_apart
    """

    def test_a_task_without_a_snapshot(self) -> None:
        def change(data: Row) -> None:
            data["metrics"]["live"]["missing_tasks"] = [SINGLE[1]]

        self.assert_fails(change, m5.G15_TASKS)
        self.assert_fails(lambda data: data["metrics"]["live"].update(tasks_scored=119), m5.G15_TASKS)

    def test_figures_without_their_counts_or_ids(self) -> None:
        def both(data: Row, change: Callable[[Row], None]) -> None:
            for name in ("live", "replay"):
                change(data["metrics"][name])

        changes: list[Callable[[Row], None]] = [
            lambda figures: figures["precision"].update(denominator=0, exact=None),
            lambda figures: figures["recall"].update(numerator=None),
            lambda figures: figures.update(tasks=119),
            lambda figures: figures.update(run_id=None),
            lambda figures: figures.update(build_id="another"),
        ]
        for change in changes:
            self.assert_fails(lambda data, change=change: both(data, change), m5.G15_FIGURES)  # type: ignore[misc]

    def test_a_replay_that_differs_or_read_another_file(self) -> None:
        changes: list[Callable[[Row], None]] = [
            lambda metrics: metrics["replay"]["precision"].update(numerator=1),
            lambda metrics: metrics["replay"]["recall"].update(exact="1/2"),
            lambda metrics: metrics.update(replay={"error": "no figures"}),
            lambda metrics: metrics.update(replay=None),
            lambda metrics: metrics.update(snapshots_sha256="b" * 64),
        ]
        for change in changes:
            self.assert_fails(lambda data, change=change: change(data["metrics"]), m5.G15_REPLAY)  # type: ignore[misc]

    def test_no_metrics_at_all_fails_the_three(self) -> None:
        self.assert_fails(
            lambda data: data.update(metrics={"error": "the export failed"}),
            m5.G15_TASKS,
            m5.G15_FIGURES,
            m5.G15_REPLAY,
        )

    def test_the_replay_runs_apart_without_the_database_settings(self) -> None:
        from evals.oracles.export import render

        snapshots = {task_id: {"case": {"status": "parked"}, "citations": []} for task_id in GOLD}
        with tempfile.TemporaryDirectory() as folder:
            side_file = Path(folder) / "snapshots.json"
            side_file.write_bytes(render(snapshots))  # type: ignore[arg-type]
            digest = hashlib.sha256(side_file.read_bytes()).hexdigest()
            done = m5.replay_apart(side_file, digest, RUN_ID, BUILD_ID)
            live = citations.score_run(snapshots, GOLD, run_id=RUN_ID, build_id=BUILD_ID)
            self.assertEqual((done["recall"], done["tasks"]), (live["recall"], 120))
            self.assertEqual(done["snapshots_sha256"], digest)
            self.assertIn("error", m5.replay_apart(side_file, "0" * 64, RUN_ID, BUILD_ID))


# ---------------------------------------------------------------------------------------------------------
# rule-double


IDENTITY: Row = {
    "database": "synthetic",
    "host": "127.0.0.1",
    "port": 1,
    "current_user": "desk_rw",
    "commit": "0" * 40,
    "embedder": "TEST DOUBLE embedder",
    "label": m5.RULE_DOUBLE_LABEL,
}


@functools.cache
def good_rule_double() -> list[Row]:
    tasks = []
    for task_id, gold in GOLD.items():
        full, short = Case(task_id, Clock()), Case(task_id, Clock())
        rounds, multi = int(gold["round_count"]), gold["hop_class"] == "multi"
        found = {"pointers_found": [{"pointer": "P1", "serves_needs": ["N1"]}] if multi else []}
        for case, count in ((full, rounds), (short, rounds - 1)):
            for number in range(count):
                follow = multi and number == 1
                action = {"kind": "search_documents", "need": "N1", "scope": "in_force_on_invoice_date"}
                if follow:
                    action = {"kind": "open_section", "target": "P1"}
                case.answer(action, gaps=case.names, record=found, ranker=None if follow else "hybrid")
        full.answer({"kind": "stop_retrieval"}, gaps=[], verdicts=full.cover())
        short.answer({"kind": "stop_retrieval"}, gaps=short.names)
        wanted = [{k: need[k] for k in ("need_id", "kind", "case_line", "params")} for need in gold["evidence_needs"]]
        tasks.append(
            {
                "task_id": task_id,
                "class": gold["class"],
                "hop_class": gold["hop_class"],
                "gold_round_count": rounds,
                "gold_needs": wanted,
                "gold_sections": {n["need_id"]: [section_id(n["clause"])] for n in gold["evidence_needs"]},
                "computed_needs": copy.deepcopy(wanted),
                "runs": {
                    name: {
                        "rows": case.rounds,
                        "tools": case.tools,
                        "guards": case.guards,
                        "trace_events": len(case.tools) + len(case.guards),
                    }
                    for name, case in (("full", full), ("early_stop", short))
                },
            }
        )
    return tasks


class RuleDoubleTests(ReportCase):
    """Checks: T-RAG-07
    Targets: deploy.m5_checks:rule_double_report, deploy.m5_checks:gap_list_problems
    """

    def report(self, change: Callable[[list[Row], Row], None]) -> Row:
        tasks, identity = copy.deepcopy(good_rule_double()), dict(IDENTITY)
        change(tasks, identity)
        return m5.rule_double_report(tasks, identity, m5.gold_ids(), RULES["coverage"])

    def assert_fails(self, change: Callable[[list[Row], Row], None], *names: str) -> None:
        report = self.report(change)
        self.assertEqual(sorted(self.failing(report)), sorted(names), self.problems(report))

    def test_the_good_runs_pass_every_criterion(self) -> None:
        report = self.report(lambda tasks, identity: None)
        self.assertEqual(self.failing(report), [], self.problems(report))
        self.assertTrue(report["passed"])
        self.assertEqual(len(report["criteria"]), 9)

    def test_an_identity_that_is_not_recorded(self) -> None:
        for name, value in (
            ("current_user", "eval_ro"),
            ("database", None),
            ("port", None),
            ("commit", None),
            ("head", "1" * 40),
            ("embedder", ""),
            ("label", "rule chooser"),
        ):
            self.assert_fails(lambda tasks, identity, n=name, v=value: identity.update({n: v}), m5.RD_IDENTITY)  # type: ignore[misc]

    def test_a_task_that_did_not_run(self) -> None:
        self.assert_fails(lambda tasks, identity: tasks.remove(tasks[0]), m5.RD_TASKS)
        self.assert_fails(lambda tasks, identity: tasks.append(tasks[0]), m5.RD_TASKS)

    def test_needs_that_are_not_golds(self) -> None:
        self.assert_fails(lambda tasks, identity: tasks[0]["computed_needs"].pop(), m5.RD_NEEDS)

    def test_a_gap_list_that_is_not_the_uncited_needs(self) -> None:
        def change(tasks: list[Row], identity: Row) -> None:
            run = tasks[0]["runs"]["full"]
            wrong = [*run["rows"][0]["gaps_after"], {"need": "N9", "reasons": []}]
            run["rows"][0]["gaps_after"] = wrong
            redetail(run["guards"][0], gaps=wrong)

        self.assert_fails(change, m5.RD_GAPS)

    def test_a_stop_at_another_round_count_or_by_another_reason(self) -> None:
        def count(tasks: list[Row], identity: Row) -> None:
            tasks[0]["gold_round_count"] += 1

        def reason(tasks: list[Row], identity: Row) -> None:
            tasks[0]["runs"]["full"]["rows"][-1]["stop_reason"] = "round_budget"

        self.assert_fails(reason, m5.RD_ROUNDS)
        # The early stop is told from gold's round count as well.
        self.assert_fails(count, m5.RD_ROUNDS, m5.RD_EARLY)

    def test_an_early_stop_that_leaves_no_gap_or_a_wrong_gap_list(self) -> None:
        def covered(tasks: list[Row], identity: Row) -> None:
            row = tasks[0]["runs"]["early_stop"]["rows"][-1]
            row["gaps_after"] = []
            row["verdicts"] = copy.deepcopy(tasks[0]["runs"]["full"]["rows"][-1]["verdicts"])

        def wrong(tasks: list[Row], identity: Row) -> None:
            tasks[0]["runs"]["early_stop"]["rows"][-1]["gaps_after"] = [{"need": "N9", "reasons": []}]

        def none(tasks: list[Row], identity: Row) -> None:
            tasks[0]["runs"]["early_stop"]["rows"] = []

        def two_early(tasks: list[Row], identity: Row) -> None:
            task = next(task for task in tasks if task["hop_class"] == "multi")
            task["runs"]["early_stop"]["rows"] = task["runs"]["early_stop"]["rows"][1:]

        for change in (covered, wrong, none, two_early):
            self.assert_fails(change, m5.RD_EARLY)

    def test_a_double_that_is_not_the_fixed_rule_or_assigns_another_section(self) -> None:
        def multi(tasks: list[Row]) -> Row:
            run: Row = next(task for task in tasks if task["hop_class"] == "multi")["runs"]["full"]
            return run

        def another_section(tasks: list[Row], identity: Row) -> None:
            tasks[0]["runs"]["full"]["rows"][-1]["verdicts"][0]["section_id"] = SOURCE_SECTION

        def another_action(tasks: list[Row], identity: Row) -> None:
            run = multi(tasks)
            action = {"kind": "list_amendments"}
            run["rows"][1].update(action_kind="list_amendments", action=action)
            run["tools"][1]["payload"].update(tool="list_amendments", arguments={})

        def another_pointer(tasks: list[Row], identity: Row) -> None:
            run = multi(tasks)
            run["rows"][1]["action"] = {"kind": "open_section", "target": "P2"}
            run["tools"][1]["payload"]["arguments"] = {"target": "P2"}

        def another_need(tasks: list[Row], identity: Row) -> None:
            run = tasks[0]["runs"]["full"]
            run["rows"][0]["action"]["need"] = "N7"
            run["tools"][0]["payload"]["arguments"]["need"] = "N7"

        def nothing_assigned(tasks: list[Row], identity: Row) -> None:
            for row in tasks[0]["runs"]["full"]["rows"]:
                row.update(verdicts=[], gaps_after=[])

        for change in (another_section, another_action, another_pointer, another_need):
            self.assert_fails(change, m5.RD_DOUBLE)
        self.assertIn(m5.RD_DOUBLE, self.failing(self.report(nothing_assigned)))

    def test_a_trace_without_the_event_that_ends_a_round(self) -> None:
        def no_end(tasks: list[Row], identity: Row) -> None:
            tasks[0]["runs"]["full"]["guards"].pop()

        def empty(tasks: list[Row], identity: Row) -> None:
            tasks[0]["runs"]["early_stop"]["guards"].clear()

        def early_end(tasks: list[Row], identity: Row) -> None:
            next(task for task in tasks if task["hop_class"] == "multi")["runs"]["early_stop"]["guards"].pop()

        for change in (no_end, empty, early_end):
            self.assert_fails(change, m5.RD_TRACE)

    def test_a_search_that_is_not_hybrid_or_names_no_ranker(self) -> None:
        for ranker in ("lexical (no embedder)", None):

            def change(tasks: list[Row], identity: Row, ranker: str | None = ranker) -> None:
                tasks[0]["runs"]["full"]["tools"][0]["payload"]["result"]["ranker"] = ranker

            self.assert_fails(change, m5.RD_RANKER)

    def test_no_run_at_all_passes_nothing(self) -> None:
        report = self.report(lambda tasks, identity: tasks.clear())
        self.assertEqual(len(self.failing(report)), 8, self.problems(report))


# ---------------------------------------------------------------------------------------------------------
# park-drill


DRILL_IDENTITY: Row = {
    "commit": "0" * 40,
    "database": "synthetic",
    "host": "127.0.0.1",
    "port": 1,
    "current_user": "desk_rw",
    "doubles": {
        name: f"{m5.DRILL_LABEL}: {name}" for name in ("invoice_reader", "planner", "clause_reader", "chooser")
    },
}


def good_drill() -> list[Row]:
    cases = []
    for task_id in [*SINGLE[:3], *MULTI[:3]]:
        case = Case(task_id, Clock())
        case.chooser = "TEST DOUBLE chooser"
        case.answer({"kind": "stop_retrieval"}, gaps=case.names)
        case.guard(RULES["gap_stop"], "parked", "N1")
        cases.append(
            {
                "task_id": task_id,
                "case_id": case.case_id,
                "status": "parked",
                "park_reason": "evidence_gap",
                "counts": dict.fromkeys(m5.NO_ROWS, 0),
                "rounds": case.rounds,
                "guards": case.guards,
            }
        )
    return cases


class ParkDrillTests(ReportCase):
    """Checks: T-RAG-07
    Targets: deploy.m5_checks:park_drill_report, deploy.m5_checks:drill_tasks
    """

    def assert_fails(self, change: Callable[[list[Row], Row], None], *names: str) -> None:
        cases, identity = good_drill(), copy.deepcopy(DRILL_IDENTITY)
        change(cases, identity)
        report = m5.park_drill_report(cases, identity, GOLD, RULES)
        self.assertEqual(sorted(self.failing(report)), sorted(names), self.problems(report))

    def test_the_good_drill_passes_every_criterion(self) -> None:
        self.assert_fails(lambda cases, identity: None)

    def test_the_drills_tasks_are_of_both_hop_classes_and_distinct_classes(self) -> None:
        tasks = m5.drill_tasks(GOLD)
        for hop in ("single", "multi"):
            classes = [GOLD[t]["class"] for t in tasks if GOLD[t]["hop_class"] == hop]
            self.assertGreaterEqual(len(classes), m5.DRILL_MINIMUM)
            self.assertEqual(len(classes), len(set(classes)))

    def test_the_wrong_role_or_an_unlabelled_double(self) -> None:
        self.assert_fails(lambda cases, identity: identity.update(current_user="eval_ro"), m5.PD_IDENTITY)
        self.assert_fails(lambda cases, identity: identity["doubles"].update(planner="planner"), m5.PD_IDENTITY)
        self.assert_fails(lambda cases, identity: identity.update(port=None), m5.PD_IDENTITY)
        self.assert_fails(lambda cases, identity: identity.update(commit=None), m5.PD_IDENTITY)

    def test_the_drills_plan_reads_the_terms_first_and_runs_no_model(self) -> None:
        """A mismatch of the order or the receipts must not park the case before the loop runs.

        Targets: deploy.m5_checks:drill_services"""
        import test_app_m5_planning as planning
        import test_desk_agent as fixtures
        import test_desk_agent_loop as loop_fixtures
        from langgraph.checkpoint.memory import InMemorySaver

        from desk.checkpoint import checkpoint_serializer
        from desk.graph import compile_case_graph, thread_config
        from desk.ports import CaseServices

        gold = {**GOLD[m5.drill_tasks(GOLD)[0]], "round_count": 1}
        lines = {
            "clean": fixtures.BASE_LINES,
            "over receipt": (fixtures.goods(1, "1000001", 200, 1_000),),
            "price above the order": (fixtures.goods(1, "1000001", 100, 1_200),),
            "unit without a factor": (fixtures.goods(1, "1000001", 10, 6_000, "PK"),),
        }
        for name, billed in lines.items():
            with self.subTest(name):
                sink, store, source = MemorySink(), MemoryRoundStore(), fixtures.FakeAgentSource()
                with (
                    mock.patch("desk.agent.source.PostgresAgentSource", mock.Mock(return_value=source)),
                    mock.patch("desk.retrieval.store.PostgresRoundStore", mock.Mock(return_value=store)),
                    mock.patch("desk.retrieval.loop.database_items", lambda database: lambda vendor, numbers: {}),
                    mock.patch("desk.approvals.store.PostgresApprovalStore"),
                    mock.patch("desk.store.CaseStore"),
                ):
                    services, _ = m5.drill_services(None, writer(sink), gold, planning.BookSearch())
                base = CaseServices(trace=writer(sink))
                services.approvals, services.cases = base.approvals, base.cases
                graph = compile_case_graph(services, InMemorySaver(serde=checkpoint_serializer()))
                state = loop_fixtures.case_state(facts=fixtures.invoice(billed))
                result = graph.invoke(state, thread_config(str(loop_fixtures.CASE)))
                self.assertEqual((result["status"], result["park_reason"]), ("parked", "evidence_gap"))
                self.assertEqual(len(store.rows), 1)
                rules = [event.rule for event in sink.events if event.kind == "guardrail"]
                self.assertIn(m5.rules_of()["gap_stop"], rules)

    def test_too_few_tasks_of_a_hop_class(self) -> None:
        self.assert_fails(lambda cases, identity: cases.remove(cases[0]), m5.PD_TASKS)
        self.assert_fails(lambda cases, identity: cases.remove(cases[-1]), m5.PD_TASKS)

    def test_a_double_that_left_no_gap_or_is_not_labelled(self) -> None:
        def no_gap(cases: list[Row], identity: Row) -> None:
            cases[0]["rounds"][-1]["gaps_after"] = []

        def no_stop(cases: list[Row], identity: Row) -> None:
            cases[0]["rounds"][-1]["stop_reason"] = "round_budget"

        def unlabelled(cases: list[Row], identity: Row) -> None:
            cases[0]["rounds"][-1]["chooser"] = "model chooser"

        def no_row(cases: list[Row], identity: Row) -> None:
            cases[0]["rounds"] = []

        for change in (no_gap, no_stop, unlabelled, no_row):
            self.assert_fails(change, m5.PD_GAP)

    def test_a_case_that_did_not_park_by_the_gap(self) -> None:
        def no_event(cases: list[Row], identity: Row) -> None:
            cases[0]["guards"] = [g for g in cases[0]["guards"] if g["payload"]["rule"] != RULES["gap_stop"]]

        self.assert_fails(lambda cases, identity: cases[0].update(status="waiting_approval"), m5.PD_PARKED)
        self.assert_fails(lambda cases, identity: cases[0].update(park_reason="tool_denied"), m5.PD_PARKED)
        self.assert_fails(no_event, m5.PD_PARKED)

    def test_a_parked_case_with_a_row_of_a_decision(self) -> None:
        for name in m5.NO_ROWS:
            for count in (1, None):
                self.assert_fails(
                    lambda cases, identity, n=name, c=count: cases[0]["counts"].update({n: c}),  # type: ignore[misc]
                    m5.PD_NOTHING,
                )


# ---------------------------------------------------------------------------------------------------------
# ablation


def harness_result(run_id: str, passed: set[str]) -> Row:
    return {
        "run_id": run_id,
        "build_id": BUILD_ID,
        "set": "dev",
        "reader": "layout",
        "case_wiring": "agent",
        "tasks": [
            {"task_id": t, "case_id": ident(run_id, t), "invoice_sha256": ident("file", t)} for t in sorted(GOLD)
        ],
        "scores": {"tasks": {t: {"strict_success": t in passed} for t in GOLD}},
    }


def health(budget: int) -> Row:
    return {
        "build_id": BUILD_ID,
        "reader": "layout",
        "case_wiring": "agent",
        "retrieval_round_budget": budget,
        "retrieval_embedder": "ok",
    }


class AblationTests(ReportCase):
    """Checks: T-RAG-02
    Targets: deploy.m5_checks:analyse_ablation
    """

    def inputs(self) -> Row:
        rounds, full_rounds, calls = [], [], []
        for task_id in GOLD:
            case = Case(task_id, Clock())
            case.case_id = ident("ablated", task_id)
            search = {"kind": "search_documents", "need": "N1", "scope": "any_vendor_document"}
            case.answer(search, gaps=case.names, ranker="hybrid")
            case.answer({"kind": "stop_retrieval"}, gaps=case.names)
            rounds += [{**row, "run_id": "ablated"} for row in case.rounds]
            calls += case.calls
            full_rounds += [
                {**copy.deepcopy(row), "run_id": "full", "case_id": ident("full", task_id)} for row in case.rounds
            ]
        return {
            "full": harness_result("full", set(MULTI)),
            "ablated": harness_result("ablated", set(MULTI[:5])),
            "full_health": health(5),
            "ablated_health": health(1),
            "rounds": rounds,
            "full_rounds": full_rounds,
            "calls": calls,
            "gold": GOLD,
            "identity": {"current_user": "eval_ro"},
            "full_identity": {"current_user": "eval_ro"},
            "tool": {"commit": "0" * 40, "head": "0" * 40, "dirty": False},
            "pinned": PINNED,
        }

    def assert_fails(self, change: Callable[[Row], None], *names: str) -> Row:
        inputs = self.inputs()
        change(inputs)
        report = m5.analyse_ablation(**inputs)
        self.assertEqual(sorted(self.failing(report)), sorted(names), self.problems(report))
        return report

    def test_the_good_ablation_passes_every_criterion_with_n_on_both_sides(self) -> None:
        report = self.assert_fails(lambda inputs: None)
        lower = next(item for item in report["criteria"] if item["name"] == m5.R2_LOWER)
        n = len(MULTI)
        self.assertEqual(lower["observed"], {"full": {"passed": n, "n": n}, "ablated": {"passed": 5, "n": n}})

    def test_runs_that_are_not_comparable(self) -> None:
        def one_run_id(inputs: Row) -> None:
            inputs["ablated"]["run_id"] = "full"
            for row in inputs["rounds"]:
                row["run_id"] = "full"

        changes: list[Callable[[Row], None]] = [
            lambda i: i["ablated"].update(set="demo"),
            one_run_id,
            lambda i: i["full"]["tasks"].pop(),
            lambda i: i["full"]["tasks"][0].update(case_id=None),
            lambda i: i["ablated"]["tasks"][0].update(invoice_sha256="another"),
        ]
        for change in changes:
            self.assert_fails(change, m5.R2_COMPARABLE)

    def test_budgets_and_embedders_that_the_health_does_not_prove(self) -> None:
        changes: list[Callable[[Row], None]] = [
            lambda i: i["ablated_health"].update(retrieval_round_budget=2),
            lambda i: i["ablated_health"].pop("retrieval_round_budget"),
            lambda i: i["full_health"].update(retrieval_round_budget=1),
            lambda i: i["full_health"].pop("retrieval_round_budget"),
            lambda i: i["ablated_health"].update(retrieval_embedder="unavailable: OSError"),
            lambda i: i["full_health"].pop("retrieval_embedder"),
            lambda i: i["ablated_health"].update(build_id="another"),
            lambda i: i["full_identity"].update(current_user="desk_rw"),
        ]
        for change in changes:
            self.assert_fails(change, m5.R2_BUDGET)

    def test_the_search_rows_decide_the_embedder_and_the_health_of_an_idle_process_does_not(self) -> None:
        def idle(inputs: Row) -> None:
            for label in ("full_health", "ablated_health"):
                inputs[label]["retrieval_embedder"] = "not loaded yet"

        def later_rows(inputs: Row, *rows: Row) -> None:
            first = inputs["full_rounds"][0]
            inputs["full_rounds"] += [
                {**copy.deepcopy(first), "round_id": f"more-{n}", "output_index": n, "round_number": n - 1, **row}
                for n, row in enumerate(rows, start=3)
            ]

        def no_query(inputs: Row) -> None:
            later_rows(inputs, {"action_result": {"ranker": None, "detail": "N2 is not a need of this case"}})

        def stopped(inputs: Row) -> None:
            later_rows(inputs, {"round_number": None, "action_allowed": False, "action_result": None})

        for harmless in (idle, no_query, stopped):
            report = self.assert_fails(harmless)
        rankers = next(item for item in report["criteria"] if item["name"] == m5.R2_BUDGET)["observed"]["rankers"]
        self.assertEqual(set(rankers), {"full", "ablated"})

        def lexical(label: str, ranker: str) -> Callable[[Row], None]:
            return lambda i: i[label][0]["action_result"].update(ranker=ranker)

        def unnamed(detail: str | None) -> Callable[[Row], None]:
            return lambda i: i["full_rounds"][0]["action_result"].update(ranker=None, detail=detail)

        def unnamed_with_a_section(inputs: Row) -> None:
            inputs["full_rounds"][0]["action_result"].update(
                ranker=None, detail="N2 is not a need of this case", section_handles=["S1"]
            )

        def without(task_id: str) -> Callable[[Row], None]:
            case = ident("full", task_id)

            def drop(inputs: Row) -> None:
                inputs["full_rounds"] = [row for row in inputs["full_rounds"] if row["case_id"] != case]

            return drop

        def unknown_case(inputs: Row) -> None:
            inputs["full"]["tasks"][0]["case_id"] = "another"

        def only_no_query(label: str) -> Callable[[Row], None]:
            def change(inputs: Row) -> None:
                inputs[label][0]["action_result"].update(ranker=None, detail="N9 is not a need of this case")

            return change

        def hole(inputs: Row) -> None:
            later_rows(inputs, {"output_index": 9, "round_number": 5})

        changes: list[Callable[[Row], None]] = [
            lexical("full_rounds", "lexical (no embedder)"),
            lexical("full_rounds", "lexical (no stored vector matched)"),
            lexical("rounds", "lexical (no embedder)"),
            unnamed(None),
            unnamed("another reason"),
            unnamed_with_a_section,
            without(MULTI[0]),
            without(SINGLE[0]),
            unknown_case,
            only_no_query("full_rounds"),
            only_no_query("rounds"),
            hole,
            lambda i: i["full_rounds"].clear(),
            lambda i: i["full_rounds"][0].update(run_id="another"),
            lambda i: i["full_rounds"][0].update(run_id=None),
            lambda i: i["ablated_health"].update(retrieval_embedder="failed on a query: OSError"),
            lambda i: i["ablated_health"].update(retrieval_embedder="none configured"),
        ]
        for number, change in enumerate(changes):
            with self.subTest(number=number):
                self.assert_fails(change, m5.R2_BUDGET)

    def test_an_ablated_run_without_exactly_one_round(self) -> None:
        case = ident("ablated", SINGLE[0])

        def none(inputs: Row) -> None:
            inputs["rounds"] = [row for row in inputs["rounds"] if row["case_id"] != case]

        def two(inputs: Row) -> None:
            row = copy.deepcopy(next(row for row in inputs["rounds"] if row["case_id"] == case))
            inputs["rounds"].append({**row, "round_id": "again", "round_number": 2, "output_index": 9})

        def other_run(inputs: Row) -> None:
            next(row for row in inputs["rounds"] if row["case_id"] == case)["run_id"] = "another"

        def other_role(inputs: Row) -> None:
            inputs["identity"]["current_user"] = "desk_rw"

        def two_loops(inputs: Row) -> None:
            """Two loops of one round each are two rounds of the run."""
            rows = [copy.deepcopy(row) for row in inputs["rounds"] if row["case_id"] == case]
            inputs["rounds"] += [{**row, "round_id": ident(row["round_id"]), "loop_id": "again"} for row in rows]

        def cut_off(inputs: Row) -> None:
            inputs["rounds"] = [r for r in inputs["rounds"] if r["case_id"] != case or r["round_number"] is not None]

        for change in (other_run, other_role, two_loops, cut_off):
            self.assert_fails(change, m5.R2_ONE_ROUND)
        for change in (none, two):  # the rows also have no search, or a hole in their numbers
            self.assert_fails(change, m5.R2_ONE_ROUND, m5.R2_BUDGET)

    def test_an_ablation_answered_by_another_model_or_a_double(self) -> None:
        def double(inputs: Row) -> None:
            for call in inputs["calls"]:
                call["output_tokens"] = -(-len(call["output"]["text"]) // 4)

        changes: list[Callable[[Row], None]] = [
            lambda inputs: inputs["calls"][0].update(model_reported="another"),
            lambda inputs: inputs["calls"].pop(),
            lambda inputs: inputs["rounds"][0].update(chooser="TEST DOUBLE chooser"),
            double,
        ]
        for change in changes:
            self.assert_fails(change, m5.R2_MODEL)

    def test_a_crashed_or_unscored_run_is_not_a_worse_one(self) -> None:
        def unscored(inputs: Row) -> None:
            inputs["ablated"]["scores"]["tasks"].pop(MULTI[-1])

        def null(inputs: Row) -> None:
            inputs["full"]["scores"]["tasks"][MULTI[-1]] = {"strict_success": None}

        for change in (unscored, null, lambda i: i["ablated"].update(scores=None)):
            self.assert_fails(change, m5.R2_SCORED)

    def test_an_ablation_that_is_not_worse(self) -> None:
        def equal(inputs: Row) -> None:
            inputs["ablated"]["scores"] = copy.deepcopy(inputs["full"]["scores"])

        self.assert_fails(equal, m5.R2_LOWER)


# ---------------------------------------------------------------------------------------------------------
# The real subgraph, and the command


class ReaderDouble:
    """TEST DOUBLE clause reader: states nothing (no model call)."""

    def read(self, *_: Any, **__: Any) -> ClauseReading:
        return ClauseReading(ReaderStatements(), 0, 0, 0)


class RealSubgraphTests(unittest.TestCase):
    """The analysis on the rows and events that the retrieval subgraph writes (labelled doubles over the world).

    Checks: T-RAG-01, T-RAG-07, T-RAG-09
    Targets: deploy.m5_checks:round_end_problems, deploy.m5_checks:pointer_problems, deploy.m5_checks:gold_only
    """

    def run_task(self, task_id: str, stop_early: int | None = None) -> tuple[list[Row], list[Row], list[Row]]:
        gold = GOLD[task_id]
        facts = facts_of(task_id)
        code = ExceptionCode(gold["exceptions"][0]) if gold["exceptions"] else None
        vendor = world().vendors[gold["invoice"]["vendor_code"]]
        source = WorldSource(vendor)
        book = source.book(vendor, ())
        sink, store = MemorySink(), MemoryRoundStore()
        run_loop(
            RetrievalInputs(
                case_id=None,
                run_id="test",
                plan_version=1,
                step_index=0,
                vendor_id=vendor,
                on=facts.invoice_date,
                needs=open_needs(code, facts, gold["evidence_needs"][0]["case_line"], (), ()),
                documents=book.documents,
                sections=book.sections,
                source=source,
                search=WorldSearch(),
                items={str(line.item_number): ItemFacts(str(line.item_number)) for line in facts.lines},
                chooser=RuleChooser(m5.gold_only(gold), stop_early=stop_early),
                trace=writer(sink),
                store=store,
                meter=BudgetMeter(CaseBudget()),
            )
        )
        _, tools, guards = m5.trace_rows(sink.events)
        clock = Clock()
        return [{**m5.plain(row.as_json()), "created_at": clock()} for row in store.rows], tools, guards

    def test_a_multi_hop_run_of_the_rule_double_meets_the_round_and_pointer_clauses(self) -> None:
        rule = m5.rules_of()["coverage"]
        sections = {str(s.section_id): str(s.document_id) for s in world().sections.values()}
        registered = frozenset(str(d.document_id) for d in world().documents.values() if d.registered)
        for task_id in MULTI:
            rows, tools, guards = self.run_task(task_id)
            loop = m5.judged_loop(m5.loops_of(rows))
            assert loop is not None
            events = m5.match_rounds(rows, tools)
            second = loop.round(2)
            assert second is not None
            self.assertEqual(m5.number_problems([loop]), [])
            self.assertEqual(m5.round_end_problems(rows, tools, guards, rule), [], task_id)
            self.assertEqual(m5.gap_event_problems(loop, rows, tools, guards, rule), [], task_id)
            self.assertEqual(m5.pointer_problems(loop, events, registered, sections), [], task_id)
            event = events.event[second["round_id"]]
            self.assertEqual(m5.model_text_problems(second, event, None), [], task_id)
            self.assertEqual(m5.forced_stop_problems([loop], guards, rule), (["chooser"], []))
            self.assertEqual(m5.gap_list_problems(rows), [])

    def test_the_double_stopped_a_round_early_leaves_a_gap_on_every_task(self) -> None:
        for task_id, gold in GOLD.items():
            rows, _, guards = self.run_task(task_id, stop_early=gold["round_count"] - 1)
            self.assertEqual(m5.gap_list_problems(rows), [], task_id)
            self.assertEqual(rows[-1]["stop_reason"], "chooser", task_id)
            self.assertTrue(rows[-1]["gaps_after"], task_id)
            self.assertTrue(guards)

    def test_the_final_record_and_the_phases_that_the_loop_writes_in_its_step(self) -> None:
        """The hook of the fetch-terms step with a reader double that states nothing: the record it writes has the
        needs that the check computes and lists the needs that the check finds uncited.

        Checks: T-RAG-01, T-RAG-04
        Targets: deploy.m5_checks:recomputed_needs, deploy.m5_checks:uncited_needs, deploy.m5_checks:phase_ends
        """
        rules = m5.rules_of()
        phases: list[int] = []
        uncited: list[int] = []
        for task_id in FINAL_TASKS:
            vendor = world().vendors[GOLD[task_id]["invoice"]["vendor_code"]]
            facts, sink = facts_of(task_id), MemorySink()
            context = AgentContext(WorldSource(vendor), None, writer(sink))
            context.reader = ReaderDouble()  # type: ignore[assignment]
            retrieval = memory_iterative_retrieval(WorldSearch(), lambda *_: RuleChooser(lambda need, section: True))
            context.after_screen = retrieval
            state: Any = {"case_id": uuid.uuid4(), "facts": facts, "vendor_id": vendor, "plans": []}
            work = context.work(state)
            work.terms = GoverningTerms()
            work.found = RetrievalRound(on=facts.invoice_date, needs=(), governing=(), candidates=())
            retrieval(context, state, 2)
            store = retrieval.store
            assert isinstance(store, MemoryRoundStore)
            clock = Clock()
            rows = [{**m5.plain(row.as_json()), "created_at": clock()} for row in store.rows]
            _, tools, guards = m5.trace_rows(sink.events)
            loops = m5.loops_of(rows)
            self.assertEqual(m5.number_problems(loops), [], task_id)
            self.assertEqual([p for loop in loops for p in m5.gap_list_problems(loop.rows)], [], task_id)
            self.assertEqual(m5.round_end_problems(rows, tools, guards, rules["coverage"]), [], task_id)
            kinds, problems = m5.forced_stop_problems(loops, guards, rules["coverage"])
            self.assertEqual((set(kinds), problems), ({"chooser"}, []), task_id)
            phases.append(len(kinds))
            record = m5.detail_of([event for event in guards if event["payload"]["rule"] == rules["final"]][-1])
            assert record is not None
            needs = m5.recomputed_needs(record, m5.plain(facts.model_dump(mode="json")))
            self.assertEqual(needs, record["final_needs"], task_id)
            assert needs is not None
            proposal = context.proposal(state)
            cited = [
                {"section_id": str(c.section_id), "in_final_decision": True, "reverified": c.verified}
                for c in (proposal.citations if proposal is not None else ())
            ]
            self.assertEqual(set(m5.uncited_needs(record, needs, cited, rows)), set(record["missing"]), task_id)
            self.assertEqual(len(m5.uncited_needs(record, needs, [], rows)), len(needs), task_id)
            uncited.append(len(record["missing"]))
        self.assertIn(2, phases, "no task's loop went on in a follow-up phase")
        self.assertIn(0, uncited, "every task left a need uncited")
        self.assertTrue(any(uncited), "no task left a need uncited")

    def test_the_gold_only_double_assigns_no_other_section(self) -> None:
        task_id = MULTI[0]
        allowed = m5.gold_only(GOLD[task_id])
        facts = facts_of(task_id)
        code = ExceptionCode(GOLD[task_id]["exceptions"][0])
        need = evidence_needs(code, facts, GOLD[task_id]["evidence_needs"][0]["case_line"])[0]
        clause = GOLD[task_id]["evidence_needs"][0]["clause"]
        taken = [
            section
            for section in world().sections.values()
            if allowed(need, mock.Mock(document_id=section.document_id, section_number=section.section_number))
        ]
        self.assertEqual(taken, [world().section(clause["document_id"], clause["section_number"])])


class CommandTests(unittest.TestCase):
    """Targets: deploy.m5_checks:main"""

    def call(self, *arguments: str) -> tuple[int, Row]:
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "report.json"
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = m5.main([*arguments, "--out", str(out)])
            return code, json.loads(out.read_bytes().decode("ascii"))

    def test_a_check_that_cannot_run_writes_a_failed_report_and_exits_one(self) -> None:
        for command in ("rule-double", "park-drill"):
            code, report = self.call(command, "--conninfo", "host=127.0.0.1 password=not-a-secret")
            self.assertEqual((code, report["passed"]), (1, False))
            self.assertIn("holds a password", report["criteria"][0]["problems"][0])
            self.assertNotIn("not-a-secret", json.dumps(report))

    def test_the_exit_status_is_the_verdict(self) -> None:
        for problems, status in (([], 0), (["a problem"], 1)):
            report = m5.finished({"criteria": [m5.criterion("c", 1, 1, problems)]})
            with mock.patch.object(m5, "run_command", return_value=report):
                code, written = self.call("rule-double", "--conninfo", "")
            self.assertEqual((code, written["passed"]), (status, status == 0))

    def test_a_report_without_a_criterion_does_not_pass(self) -> None:
        self.assertFalse(m5.finished({"criteria": []})["passed"])

    def test_rows_of_a_database_become_json_values(self) -> None:
        at = datetime.datetime(2026, 1, 1, 12, tzinfo=datetime.UTC)
        row = {"id": uuid.UUID(int=1), "at": at, "day": at.date(), "ids": (uuid.UUID(int=2),)}
        self.assertEqual(
            m5.plain(row),
            {"id": str(uuid.UUID(int=1)), "at": at.isoformat(), "day": "2026-01-01", "ids": [str(uuid.UUID(int=2))]},
        )


if __name__ == "__main__":
    unittest.main()
