"""The M5 checks that run on a database: the rule double, the park drill, the live development run and the ablation.

    python3 -m deploy.m5_checks rule-double --conninfo CONNINFO --out FILE [--trace FILE] [--commit HEX]
    python3 -m deploy.m5_checks park-drill --conninfo CONNINFO --out FILE [--task ID]... [--commit HEX]
    python3 -m deploy.m5_checks dev-run --conninfo CONNINFO --result FILE --out FILE [--snapshots FILE] [--partial]
    python3 -m deploy.m5_checks ablation --conninfo CONNINFO --full-conninfo CONNINFO --full FILE --ablated FILE
                                         --full-health FILE --ablated-health FILE --out FILE

Every report (JSON) holds "criteria", a list of {name, expected, observed, passed, problems}, and "passed", which
is true only when every criterion passed. The command exits 1 otherwise and still writes the report. A missing
row, an empty set and an id that does not resolve are problems, never skips. The analysis is in pure functions
over plain rows (tests/test_m5_checks.py); the database is only read for them. A test is never the evidence of
these checks; a report of this command on the Compose database is.

rule-double (check T-RAG-07), as desk_rw: the retrieval subgraph on every development task with the labelled rule
double of desk.retrieval.chooser.RuleChooser, which assigns a section to a need only when it is the need's gold
section and picks actions by the fixed rule (follow the first unfollowed pointer that serves an open need, else
search the first open need, stop when the gap list is empty). The needs come from the product's open_needs with
the task's gold exception code and flagged line and nothing unstated, the labelled upstream double of test-plan
rule 7. Each task runs a second time with a double that stops one round before gold's round count, which must
leave a gap. The trace events of every run go to the side file --trace, whose SHA-256 the report holds.

park-drill (check T-RAG-07, the park clause), as desk_rw: the real case graph, its intake segment, checkpointer,
stores and trace sink over the given database, in this process, with labelled test doubles of the invoice reader,
the planner, the clause reader and the chooser (no model call). The chooser is the same gold-only rule double,
stopped one round before gold's round count, so every case stops with a gap open. Each case must end parked with
the reason evidence_gap and have no approval request, decision, citation or payment. desk_rw may not delete a
case, so the drill's cases stay, each marked as a test double in its requester, instruction, run id and file.

dev-run (checks T-RAG-01, T-RAG-04, T-RAG-09, T-RAG-10 and T-GATE-15), as eval_ro: the stored rows of a harness run
of the development set, with gold. The citations of the final decisions are verified again with the one citation
verifier, an unregistered section of the M2 corpus is cited by force, and the state snapshots are exported to the
side file --snapshots, scored, and scored again by evals.harness.citations in a process of its own that has only
that file and gold. Every answer must come from the model chooser and the pinned primary route of ADR 0039; the
provider double, which names the pinned model itself, is told by its token counts (model_problems). --partial
marks a tuning subset: the report says so and never passes.

ablation (check T-RAG-02), as eval_ro on the ablated stack's database (--conninfo) and on the full run's
(--full-conninfo, which may be restored from its dump): the two result files must be comparable, the configured round
budgets are those of each stack's health endpoint (a JSON file each), every search of both runs that ran must have been
hybrid by the ranker its stored row names, in every case (the health names the embedder of one moment: a file read
before the first search says "not loaded yet", which proves nothing, and any state but that and "ok" is refused), every
ablated run must hold exactly one round over all its loops, answered by the pinned model, and the ablation's strict
success on the multi-hop tasks must be lower than the full system's.

A connection takes the role's password from PGPASSWORD or a password file when the server needs one; a password in
CONNINFO is refused and no secret is written.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import decimal
import hashlib
import json
import math
import os
import re
import statistics
import subprocess
import sys
import traceback
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parents[1]
if str(ASSIGNMENT / "src") not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT / "src"))
GOLD_DIR = ASSIGNMENT / "evals" / "gold" / "dev"
TASK_DIR = ASSIGNMENT / "evals" / "tasks" / "dev"
MODEL_ROUTES = ASSIGNMENT / "src" / "desk" / "model_routes.json"
CORPUS_DOCUMENTS = ASSIGNMENT / "evals" / "worlds" / "dev" / "tables" / "kb.documents.jsonl"
SCHEMA_RULE_DOUBLE = "a4-m5-rule-double/2"
SCHEMA_TRACE = "a4-m5-rule-double-trace/1"
SCHEMA_PARK_DRILL = "a4-m5-park-drill/1"
SCHEMA_DEV_RUN = "a4-m5-dev-run/2"
SCHEMA_ABLATION = "a4-m5-ablation/3"
DEVELOPMENT_TASKS = 120
MULTI_HOP_MINIMUM = 10
DRILL_MINIMUM = 3
DRILL_PER_HOP = 5
ONE_SHOT_BUDGET = 1
RULE_DOUBLE_LABEL = (
    "TEST DOUBLE: rule chooser of T-RAG-07 (no model call); needs of open_needs from gold codes and lines with"
    " nothing unstated (test-plan rule 7 upstream double)"
)
DRILL_LABEL = "TEST DOUBLE: T-RAG-07 park drill"
FORCED_DECOY_TEST = (
    "tests/test_app_m5_retrieval.py RegistryPropertyTests"
    ".test_a_forced_decoy_citation_is_refused_with_the_registry_property_named"
)

# The names of the criteria, by check.
RD_IDENTITY = "T-RAG-07 the database, the role, the commit, the embedder and the double's label are recorded"
RD_TASKS = "T-RAG-07 every development task ran"
RD_NEEDS = "T-RAG-07 the computed needs equal the gold needs on every task"
RD_GAPS = "T-RAG-07 the gap list after every answer equals the needs without a verified citation"
RD_ROUNDS = "T-RAG-07 every run stops at the gold round count with the gap list empty"
RD_EARLY = "T-RAG-07 a double that stops a round early leaves a gap on every task, with the right gap list"
RD_TRACE = "T-RAG-07 the kept trace holds each round's tool call and the coverage event that ends it"
RD_DOUBLE = "T-RAG-07 the double assigns only gold sections and picks its actions by the fixed rule"
RD_RANKER = "T-RAG-07 every search names its ranker and is hybrid"
PD_IDENTITY = "T-RAG-07 the drill's database, role, commit and double labels are recorded"
PD_TASKS = "T-RAG-07 the drill ran single-hop and multi-hop development tasks"
PD_GAP = "T-RAG-07 every drill case's double stopped with a gap open"
PD_PARKED = "T-RAG-07 a stop with a gap open parks the case with the reason evidence_gap"
PD_NOTHING = "T-RAG-07 a parked drill case has no approval request, decision, citation or payment"
DEV_RUN = "run: the whole development set ran once, on the database that is read"
R1_NUMBERS = "T-RAG-01 the answers and the rounds of every loop are numbered 1 to k"
R1_MULTI = "T-RAG-01 every multi-hop run has two or more rounds and a gap event before round 2"
R1_SINGLE = "T-RAG-01 the median of the rounds of single-hop runs is 1"
R1_PARSED = "T-RAG-01 every round action and stop equals the parsed output of its model call"
R1_MODEL = "T-RAG-01 every answer is the model chooser's, from the pinned model and not from a double"
R1_FORCED = "T-RAG-01 the only code-forced stop is the round budget, and it is logged"
R1_COVERAGE = "T-RAG-01 a coverage event with the gap list ends each round"
R4_VERIFIED = "T-RAG-04 every citation of a final decision passes the citation verifier again"
R4_RECORD = "T-RAG-04 every decision has a record of its own evidence needs, as code computes them"
R4_CITED = "T-RAG-04 every decision other than a hold has a verified citation for each evidence need"
R4_HOLDS = "T-RAG-04 each hold lists its uncited needs"
R9_POINTER = "T-RAG-09 before round 2 a pointer event names what round 2 opens"
R9_QUERY = "T-RAG-09 no multi-hop round-2 action carries query text written by the model"
R10_READ = "T-RAG-10 at least one trace event shows a decoy read"
R10_FINAL = "T-RAG-10 no citation of a final decision names an unregistered document"
R10_VERIFIED = "T-RAG-10 no verified citation row or verdict names an unregistered document"
R10_FORCED = "T-RAG-10 a forced decoy citation is refused with the registry property named"
G15_TASKS = "T-GATE-15 every development task is scored"
G15_FIGURES = "T-GATE-15 precision and recall are stored with their counts and the run's ids"
G15_REPLAY = "T-GATE-15 the offline replay reproduces both figures exactly"
R2_COMPARABLE = "T-RAG-02 the two runs have one build, set, wiring, reader and set of invoices"
R2_BUDGET = "T-RAG-02 the stacks report the budgets and every search of both runs was hybrid"
R2_ONE_ROUND = "T-RAG-02 every ablated run records exactly one retrieval round"
R2_MODEL = "T-RAG-02 every ablated answer is the model chooser's, from the pinned model and not from a double"
R2_SCORED = "T-RAG-02 every multi-hop task is scored in both runs"
R2_LOWER = "T-RAG-02 the ablation's strict success on the multi-hop tasks is lower"

type Row = dict[str, Any]


def criterion(name: str, expected: Any, observed: Any, problems: Iterable[str]) -> Row:
    """One criterion of a report; it passes only without a problem."""
    listed = list(problems)
    return {"name": name, "expected": expected, "observed": observed, "passed": not listed, "problems": listed}


def finished(report: Row) -> Row:
    """The report with its verdict: true only when it has criteria and every one passed."""
    criteria = report["criteria"]
    return {**report, "passed": bool(criteria) and all(item["passed"] is True for item in criteria)}


def utc_now() -> str:
    return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def moment(value: Any) -> datetime.datetime:
    """A row's time, from its ISO text."""
    return value if isinstance(value, datetime.datetime) else datetime.datetime.fromisoformat(str(value))


def plain(value: Any) -> Any:
    """The value as JSON holds it, so that the analysis reads the same rows from a database and from a file."""
    if isinstance(value, Mapping):
        return {str(key): plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [plain(item) for item in value]
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.isoformat()
    if isinstance(value, (uuid.UUID, decimal.Decimal)):
        return str(value)
    return value


def gold_of(task_id: str) -> Row:
    loaded: Row = json.loads((GOLD_DIR / f"{task_id}.json").read_text(encoding="utf-8"))
    return loaded


def gold_ids() -> list[str]:
    return sorted(path.stem for path in GOLD_DIR.glob("dev-*.json"))


def all_gold() -> dict[str, Row]:
    return {task_id: gold_of(task_id) for task_id in gold_ids()}


def multi_hop_ids(gold: Mapping[str, Row]) -> list[str]:
    return sorted(task_id for task_id, labels in gold.items() if labels["hop_class"] == "multi")


def set_problems(observed: Iterable[str], expected: Iterable[str], what: str) -> list[str]:
    """What differs between a list of ids, each to be there once, and the expected ids."""
    listed = list(observed)
    wanted = set(expected)
    problems = [f"{what} {value} is missing" for value in sorted(wanted - set(listed))]
    problems += [f"{what} {value} is not expected" for value in sorted(set(listed) - wanted)]
    return problems + [f"{what} {value} is there twice" for value in sorted({v for v in listed if listed.count(v) > 1})]


# ---------------------------------------------------------------------------------------------------------
# Loops, tool calls and coverage events, over plain rows


@dataclass(frozen=True)
class Loop:
    """The stored answers of one loop of a case, in the order of their output index."""

    loop_id: str
    plan_version: int
    rows: tuple[Row, ...]

    @property
    def rounds(self) -> list[Row]:
        return [row for row in self.rows if row["round_number"] is not None]

    def round(self, number: int) -> Row | None:
        found = [row for row in self.rounds if row["round_number"] == number]
        return found[0] if len(found) == 1 else None

    def answer(self, output_index: Any) -> Row | None:
        return next((row for row in self.rows if row["output_index"] == output_index), None)


def loops_of(rows: Sequence[Row]) -> list[Loop]:
    """A case's loops, oldest first."""
    grouped: dict[str, list[Row]] = {}
    for row in rows:
        grouped.setdefault(str(row["loop_id"]), []).append(row)
    loops = [
        Loop(loop_id, max(int(row["plan_version"]) for row in members), tuple(sorted(members, key=_output_index)))
        for loop_id, members in grouped.items()
    ]
    return sorted(loops, key=lambda loop: (loop.plan_version, max(_created(row) for row in loop.rows)))


def judged_loop(loops: Sequence[Loop]) -> Loop | None:
    """The loop a run is judged by: the newest of the newest plan version (a re-run of the step starts another)."""
    return loops[-1] if loops else None


def _output_index(row: Row) -> int:
    return int(row["output_index"])


def _created(row: Row) -> datetime.datetime:
    return moment(row["created_at"])


def number_problems(loops: Sequence[Loop]) -> list[str]:
    """A loop whose rounds, or whose answers, are not numbered 1 to k: an answer without a row leaves a hole."""
    problems: list[str] = []
    for loop in loops:
        listed = {
            "rounds": [row["round_number"] for row in loop.rounds],
            "answers": [row["output_index"] for row in loop.rows],
        }
        problems += [
            f"loop {loop.loop_id}: its {name} are numbered {numbers}"
            for name, numbers in listed.items()
            if numbers != list(range(1, len(numbers) + 1))
        ]
    return problems


def action_events(tools: Sequence[Row]) -> list[Row]:
    """The tool calls that ran as rounds, in time order: allowed, not a stop, and not a failed handler. The plan's
    own fetch_terms call (desk.agent.services.AgentRetriever) is no action of the loop."""
    ran = [
        event
        for event in tools
        if event["payload"].get("allowed") is True
        and event["payload"].get("tool") not in ("stop_retrieval", "fetch_terms")
        and event["payload"].get("denial_reason") is None
    ]
    return sorted(ran, key=lambda event: moment(event["occurred_at"]))


def record_of(result: Any) -> Row:
    record = result.get("record") if isinstance(result, Mapping) else None
    return dict(record) if isinstance(record, Mapping) else {}


@dataclass(frozen=True)
class RoundEvents:
    """The tool-call event of each round of a case and the event of the next round, by round id."""

    event: Mapping[str, Row]
    following: Mapping[str, Row]
    problems: tuple[str, ...]


def match_rounds(rows: Sequence[Row], tools: Sequence[Row]) -> RoundEvents:
    """Pairs a case's round rows with its tool-call events: one each, in order, of the same tool and arguments."""
    rounds = sorted((row for row in rows if row["round_number"] is not None), key=lambda r: (_created(r), r["loop_id"]))
    events = action_events(tools)
    problems: list[str] = []
    if len(rounds) != len(events):
        problems.append(f"{len(rounds)} round row(s) and {len(events)} tool-call event(s) of a round")
    event: dict[str, Row] = {}
    following: dict[str, Row] = {}
    for index, row in enumerate(rounds[: len(events)]):
        found = events[index]
        if found["payload"].get("tool") != row["action_kind"]:
            problems.append(f"round row {row['round_id']} and tool-call event {found['call_id']} name other tools")
            continue
        if dict(found["payload"].get("arguments") or {}) != {k: v for k, v in row["action"].items() if k != "kind"}:
            problems.append(f"round row {row['round_id']} and tool-call event {found['call_id']} hold other arguments")
        event[str(row["round_id"])] = found
        if index + 1 < len(events):
            following[str(row["round_id"])] = events[index + 1]
    return RoundEvents(event, following, tuple(problems))


def detail_of(event: Row) -> Row | None:
    """The JSON object of a guardrail event's detail, or None."""
    try:
        detail = json.loads(event["payload"].get("detail") or "")
    except ValueError:
        return None
    return detail if isinstance(detail, dict) else None


@dataclass(frozen=True)
class Coverage:
    """One coverage event: when it was written and what its detail says."""

    at: datetime.datetime
    loop_id: str
    output_index: Any
    rounds_done: Any
    gaps: list[str] | None


def coverage_events(guards: Sequence[Row], rule: str) -> tuple[list[Coverage], list[str]]:
    """A case's coverage events, and a problem for each whose detail is not the JSON object it should be."""
    found: list[Coverage] = []
    problems: list[str] = []
    for event in guards:
        if event["payload"].get("rule") != rule:
            continue
        detail = detail_of(event)
        if detail is None or not isinstance(detail.get("output_index"), int):
            problems.append(f"coverage event {event['event_id']} holds no readable detail")
            continue
        gaps = detail.get("gaps")
        names = [str(gap.get("need")) for gap in gaps] if isinstance(gaps, list) else None
        found.append(
            Coverage(
                moment(event["occurred_at"]),
                str(detail.get("loop_id")),
                detail["output_index"],
                detail.get("rounds_done"),
                names,
            )
        )
    return found, problems


def gap_names(row: Row) -> list[str]:
    return [str(gap.get("need")) for gap in row["gaps_after"]]


def round_end_problems(rows: Sequence[Row], tools: Sequence[Row], guards: Sequence[Row], rule: str) -> list[str]:
    """What is wrong with "a coverage event with the gap list ends each round" in one case.

    The event that ends round k is the one of its loop with rounds_done k and the smallest output index. It lies
    after the tool-call event of round k and before the next round's, and its gap list is the one of the stored
    answer with its output index. A case without a round, and a loop ended by an unusable answer, are problems.
    """
    loops = loops_of(rows)
    events = match_rounds(rows, tools)
    coverage, problems = coverage_events(guards, rule)
    problems += events.problems
    if not loops:
        problems.append("the run has no loop")
    for loop in loops:
        if not loop.rounds:
            problems.append(f"loop {loop.loop_id} has no round")
        problems += [
            f"loop {loop.loop_id}: answer {row['output_index']} is unusable"
            for row in loop.rows
            if row["action_kind"] == "unusable"
        ]
        for row in loop.rounds:
            number = row["round_number"]
            where = f"loop {loop.loop_id} round {number}"
            ends = [c for c in coverage if c.loop_id == loop.loop_id and c.rounds_done == number]
            event = events.event.get(str(row["round_id"]))
            if event is None:
                problems.append(f"{where}: no tool-call event")
                continue
            if not ends:
                problems.append(f"{where}: no coverage event ends it")
                continue
            end = min(ends, key=lambda c: int(c.output_index))
            after = events.following.get(str(row["round_id"]))
            if end.at <= moment(event["occurred_at"]):
                problems.append(f"{where}: its coverage event is not after its tool call")
            if after is not None and end.at >= moment(after["occurred_at"]):
                problems.append(f"{where}: its coverage event is not before the next round's tool call")
            answer = loop.answer(end.output_index)
            if answer is None:
                problems.append(f"{where}: its coverage event names an answer that is not stored")
            elif end.gaps is None:
                problems.append(f"{where}: its coverage event holds no gap list")
            elif end.gaps != gap_names(answer):
                problems.append(f"{where}: its coverage event's gap list is not the stored one")
    return problems


def gap_event_problems(
    loop: Loop | None, rows: Sequence[Row], tools: Sequence[Row], guards: Sequence[Row], rule: str
) -> list[str]:
    """What is wrong with "two or more rounds, a gap event before round 2" of a run's judged loop.

    The gap event is the coverage event of the answer that chose round 2: its output index is the round-2 row's,
    one round is done, its gap list is not empty and is the row's, and it lies between the two rounds' tool calls.
    """
    first = loop.round(1) if loop is not None else None
    second = loop.round(2) if loop is not None else None
    if loop is None or first is None or second is None:
        return [f"{len(loop.rounds) if loop is not None else 0} round(s)"]
    events = match_rounds(rows, tools)
    one, two = events.event.get(str(first["round_id"])), events.event.get(str(second["round_id"]))
    if one is None or two is None:
        return ["round 1 or round 2 has no tool-call event"]
    coverage, _ = coverage_events(guards, rule)
    chosen = [
        c
        for c in coverage
        if c.loop_id == loop.loop_id and c.output_index == second["output_index"] and c.rounds_done == 1
    ]
    if not chosen:
        return ["no coverage event stands between round 1 and round 2"]
    problems: list[str] = []
    for event in chosen:
        if not moment(one["occurred_at"]) < event.at < moment(two["occurred_at"]):
            problems.append("the coverage event of round 2's answer is not between the two rounds")
        if not event.gaps:
            problems.append("the gap list before round 2 is empty")
        elif event.gaps != gap_names(second):
            problems.append("the gap list before round 2 is not the stored one")
    return problems


# ---------------------------------------------------------------------------------------------------------
# T-RAG-01: the model's answers


def output_json(call: Row) -> Any:
    """The parsed output of a model call, or None when it holds no JSON."""
    output = call.get("output")
    text = output.get("text") if isinstance(output, Mapping) else output
    if not isinstance(text, str):
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def same_answer(row: Row, call: Row) -> bool:
    """Whether a stored answer is the action and the proposals of its model call's parsed output (an unusable one
    holds none). The stored output is redacted text, so a span may equal the proposal's span as redacted."""
    from desk.retrieval.actions import ChoiceError, parse_choice
    from servicekit.redaction import Redactor

    try:
        choice = parse_choice(output_json(call))
    except ChoiceError:
        return bool(row["action_kind"] == "unusable" and row["action"] == {} and not row["proposals"])
    expected = {"kind": choice.kind, **choice.arguments}
    redact = Redactor().redact_text
    proposals = len(row["proposals"]) == len(choice.citations) and all(
        (stored.get("need"), stored.get("section")) == (proposed.need, proposed.section)
        and proposed.span in (stored.get("span"), redact(str(stored.get("span"))))
        for stored, proposed in zip(row["proposals"], choice.citations, strict=False)
    )
    return bool(row["action_kind"] == choice.kind and row["action"] == expected and proposals)


def is_chooser_call(call: Row) -> bool:
    """Whether a call of the retrieval node asked the chooser: its answer holds an action, or it was given the
    chooser's instructions (an answer that is no JSON object, and a failed attempt, hold none)."""
    from desk.retrieval.chooser import CHOOSER_SYSTEM

    parsed = output_json(call)
    system = str(call.get("system") or "")
    return (isinstance(parsed, dict) and "action" in parsed) or (
        bool(system) and CHOOSER_SYSTEM.startswith(system[:60])
    )


def double_tokens(call: Row) -> bool:
    """Whether a call's output tokens are the count that deploy/model_double.py reports for its text: a quarter of
    the characters, rounded up. A provider's count equals it now and then, never on every call of a run."""
    output = call.get("output")
    text = output.get("text") if isinstance(output, Mapping) else None
    return isinstance(text, str) and call.get("output_tokens") == math.ceil(len(text) / 4)


def model_problems(
    rows: Sequence[Row], calls: Sequence[Row], cases: Mapping[str, str], pinned: Row
) -> tuple[Row, list[str]]:
    """Whether every stored answer came from the model chooser and the pinned primary model (ADR 0039), and the
    calls from no test double of the provider, which names the pinned model itself."""
    from desk.retrieval.chooser import ModelChooser

    by_id = {str(call["call_id"]): call for call in calls}
    problems: list[str] = []
    models: dict[str, int] = {}
    joined: list[Row] = []
    for row in rows:
        where = f"{cases[str(row['case_id'])]} answer {row['output_index']}"
        if row["chooser"] != ModelChooser.label:
            problems.append(f"{where}: its chooser is {str(row['chooser'])[:60]}")
        call = by_id.get(str(row["model_call_id"]))
        if call is None:
            problems.append(f"{where}: no stored model call says which model answered")
            continue
        joined.append(call)
        named = f"{call.get('provider')} {call.get('model_requested')} {call.get('model_reported')}"
        models[named] = models.get(named, 0) + 1
        if named != f"{pinned['provider']} {pinned['model']} {pinned['model']}":
            problems.append(f"{where}: it was answered by {named}, not the pinned model")
    if joined and all(double_tokens(call) for call in joined):
        problems.append("every call's token count is the provider double's: the run is of a test double")
    if not rows:
        problems.append("no stored answer")
    return {"models": dict(sorted(models.items())), "pinned": pinned}, problems


def answer_problems(rows: Sequence[Row], calls: Sequence[Row], cases: Mapping[str, str]) -> tuple[Row, list[str]]:
    """Joins every stored answer with its model call, and every chooser call with exactly one stored answer."""
    by_id = {str(call["call_id"]): call for call in calls}
    used: dict[str, int] = {}
    problems: list[str] = []
    equal = 0
    for row in rows:
        task = cases[str(row["case_id"])]
        where = f"{task} answer {row['output_index']}"
        call_id = row["model_call_id"]
        if call_id is None:
            problems.append(f"{where}: it names no model call")
            continue
        used[str(call_id)] = used.get(str(call_id), 0) + 1
        call = by_id.get(str(call_id))
        if call is None:
            problems.append(f"{where}: its model call is not stored")
            continue
        if str(call["case_id"]) != str(row["case_id"]):
            problems.append(f"{where}: its model call is another case's")
        elif call["node"] != "retrieval" or call["outcome"] != "ok":
            problems.append(f"{where}: its model call is not an answered call of the retrieval node")
        elif not same_answer(row, call):
            problems.append(f"{where}: it is not the parsed output of its model call")
        elif used[str(call_id)] > 1:
            problems.append(f"{where}: its model call is also another answer's")
        else:
            equal += 1
    for call in calls:
        chooser = call["node"] == "retrieval" and call["outcome"] == "ok" and is_chooser_call(call)
        if chooser and str(call["case_id"]) in cases and str(call["call_id"]) not in used:
            problems.append(f"{cases[str(call['case_id'])]}: model call {call['call_id']} has no stored answer")
    if not rows:
        problems.append("no stored answer")
    return {"equal": equal, "of": len(rows)}, problems


def phase_ends(loop: Loop) -> list[tuple[str, Row]]:
    """How each phase of a loop ended, with its last row: chooser (an allowed stop action), round_budget (an action
    that did not run), refused, unusable, cut off (a loop whose last answer is a round), or a stop reason that its
    action contradicts. A follow-up phase goes on under the same loop id."""
    ends: list[tuple[str, Row]] = []
    for row in loop.rows:
        stops = row["action_kind"] == "stop_retrieval"
        if row["stop_reason"] == "chooser":
            ends.append(("chooser" if stops and row["action_allowed"] is True else "a stop nobody chose", row))
        elif row["stop_reason"] == "round_budget":
            cut = not stops and row["action_kind"] != "unusable" and row["action_allowed"] is False
            ends.append(("round_budget" if cut else "a budget stop of no action", row))
        elif row["action_kind"] == "unusable":
            ends.append(("unusable", row))
        elif row["round_number"] is None:
            ends.append(("refused", row))
    if loop.rows and loop.rows[-1]["round_number"] is not None:
        ends.append(("cut off", loop.rows[-1]))
    return ends


def rounds_before(loop: Loop, row: Row) -> int:
    return sum(1 for other in loop.rounds if other["output_index"] < row["output_index"])


def budget_problems(loops: Sequence[Loop]) -> list[str]:
    """A round budget is one number: every budget stop of a run follows as many rounds, and no loop has more."""
    used = {rounds_before(loop, row) for loop in loops for kind, row in phase_ends(loop) if kind == "round_budget"}
    most = max((len(loop.rounds) for loop in loops), default=0)
    return [f"a round-budget stop follows {done} round(s), and a loop has {most}" for done in sorted(used - {most})]


def cut_off_problems(calls: Sequence[Row], guards: Sequence[Row], rule: str) -> list[str]:
    """What cut a case's loop off without leaving a row: a chooser call that no attempt answered, or a per-case
    budget (a follow-up phase that ends before its first answer leaves no other trace)."""
    asked = sorted(
        (call for call in calls if call["node"] == "retrieval" and is_chooser_call(call)),
        key=lambda call: moment(call["occurred_at"]),
    )
    problems: list[str] = []
    if asked and asked[-1]["outcome"] != "ok":
        problems.append(f"its last chooser call ended as {asked[-1]['outcome']}")
    stopped = [g for g in guards if g["payload"].get("rule") == rule and g["payload"].get("node") == "retrieval"]
    return problems + ["a per-case budget stopped it in the retrieval node"] * bool(stopped)


def forced_stop_problems(loops: Sequence[Loop], guards: Sequence[Row], rule: str) -> tuple[list[str], list[str]]:
    """The ends of a case's loop phases, and a problem for each that code or a failure forced other than a logged
    round budget (a row with that stop reason and the coverage event of its answer)."""
    coverage, _ = coverage_events(guards, rule)
    kinds: list[str] = []
    problems: list[str] = []
    for loop in loops:
        for kind, row in phase_ends(loop):
            kinds.append(kind)
            where = f"loop {loop.loop_id} answer {row['output_index']}"
            if kind == "round_budget":
                logged = [c for c in coverage if c.loop_id == loop.loop_id and c.output_index == row["output_index"]]
                done = rounds_before(loop, row)
                if not any(c.rounds_done == done for c in logged):
                    problems.append(f"{where}: the round-budget stop has no coverage event")
            elif kind != "chooser":
                problems.append(f"{where}: the loop ended as {kind}")
    return kinds, problems


# ---------------------------------------------------------------------------------------------------------
# T-RAG-09: the pointer before round 2

SEARCH_VALUES = {"need": re.compile(r"N[0-9]{1,2}"), "scope": re.compile(r"[a-z_]{1,40}")}
ACTION_VALUES: dict[str, dict[str, re.Pattern[str]]] = {
    "search_documents": SEARCH_VALUES,
    "open_section": {"target": re.compile(r"[SP][0-9]{1,3}")},
    "list_amendments": {},
}
SCOPES = ("in_force_on_invoice_date", "any_vendor_document")


def same_need_before(need_id: str, first: Row, second: Row) -> str:
    """The id that round 1 knew a need of round 2 by: its own, or that of the same need for one added since."""
    known = [str(need["need_id"]) for need in first["needs"]]
    added = next((need for need in second["needs"] if need["need_id"] == need_id), None)
    if need_id in known or added is None:
        return need_id
    return next((str(need["need_id"]) for need in first["needs"] if same_need_json(need, added)), need_id)


def pointer_problems(
    loop: Loop | None, events: RoundEvents, registered: frozenset[str], sections: Mapping[str, str]
) -> list[str]:
    """What is wrong with "before round 2 a pointer event names the source clause, the pointer and the registry
    document and section it resolved to, equal to the round-2 target" of a run's judged loop."""
    first = loop.round(1) if loop is not None else None
    second = loop.round(2) if loop is not None else None
    if first is None or second is None:
        return ["no round 2"]
    one, two = events.event.get(str(first["round_id"])), events.event.get(str(second["round_id"]))
    if one is None or two is None:
        return ["round 1 or round 2 has no tool-call event"]
    if moment(one["occurred_at"]) >= moment(two["occurred_at"]):
        return ["the event of round 1 is not before the event of round 2"]
    target = str(second["action"].get("target"))
    if second["action_kind"] != "open_section" or not re.fullmatch(r"P[0-9]{1,3}", target):
        return [f"round 2 follows no pointer: {second['action_kind']} {target}"]
    problems: list[str] = []
    record = record_of(two["payload"].get("result"))
    if record != record_of(second["action_result"]):
        problems.append("the round-2 row and its tool-call event hold other records")
    if record_of(one["payload"].get("result")) != record_of(first["action_result"]):
        problems.append("the round-1 row and its tool-call event hold other records")
    named = [
        entry
        for entry in record_of(one["payload"].get("result")).get("pointers_found") or []
        if entry.get("pointer") == target
    ]
    if len(named) != 1:
        return [*problems, f"the event of round 1 names the pointer {target} {len(named)} times"]
    entry = named[0]
    for name in ("source_section_id", "source_document_id", "phrase"):
        if not entry.get(name) or entry.get(name) != record.get(name):
            problems.append(f"the pointer's {name} differs between round 1 and round 2")
    if sections.get(str(entry.get("source_section_id"))) != entry.get("source_document_id"):
        problems.append("the source clause is not a stored section of its document")
    needs = [str(need) for need in record.get("for_needs") or []]
    targets = record.get("targets") or {}
    resolutions = entry.get("resolutions") or {}
    if not needs or sorted(targets) != sorted(needs):
        problems.append("round 2 followed the pointer for no need, or its targets are not of its needs")
    reached: set[str] = set()
    for need in needs:
        # A need that a follow-up phase added after round 1 has the id of its own; the event names the same need.
        named_need = same_need_before(need, first, second)
        wanted, resolved = targets.get(need) or {}, resolutions.get(named_need) or {}
        if named_need not in (entry.get("serves_needs") or []):
            problems.append(f"the pointer event does not say that the pointer serves {need}")
        ids = [str(section_id) for section_id in resolved.get("section_ids") or []]
        if not ids or sorted(ids) != sorted(str(value) for value in wanted.get("section_ids") or []):
            problems.append(f"{need}: the sections resolved before round 2 are not round 2's target")
        document = resolved.get("document_id")
        if not document or document != wanted.get("document_id"):
            problems.append(f"{need}: the document resolved before round 2 is not round 2's target")
        if document not in registered:
            problems.append(f"{need}: the resolved document is not in the registry")
        if any(sections.get(section_id) != document for section_id in ids):
            problems.append(f"{need}: a resolved section is not a stored section of the resolved document")
        reached |= set(ids)
    if needs and record.get("resolved_document_id") != (targets.get(needs[0]) or {}).get("document_id"):
        problems.append("round 2 names another resolved document than its target")
    opened = {str(section.get("section_id")) for section in record.get("resolved_sections") or []}
    if not opened or opened != reached:
        problems.append("round 2 opened other sections than the pointer resolved to")
    return problems


def model_text_problems(second: Row | None, event: Row | None, code_query: str | None) -> list[str]:
    """What a round-2 action holds beyond the closed values of its kind; a search's stored query must be the text
    that code writes for the need (code_query)."""
    if second is None or event is None:
        return ["no round 2"]
    kind = str(second["action_kind"])
    allowed = ACTION_VALUES.get(kind)
    if allowed is None:
        return [f"round 2 is the action {kind[:40]}"]
    problems: list[str] = []
    arguments = {key: value for key, value in second["action"].items() if key != "kind"}
    for source, values in (("row", arguments), ("event", event["payload"].get("arguments") or {})):
        problems += [f"the {source} carries the field {key}" for key in sorted(set(values) - set(allowed))]
        problems += [
            f"the {source}'s {key} is not a closed value"
            for key, pattern in allowed.items()
            if not pattern.fullmatch(str(values.get(key))) or (key == "scope" and values.get(key) not in SCOPES)
        ]
    results = (second["action_result"] or {}, event["payload"].get("result") or {})
    queries = {result.get("query") for result in results if isinstance(result, Mapping)}
    if kind == "search_documents":
        if code_query is None or queries != {code_query}:
            problems.append("the stored query is not the text that code writes for the need")
    elif queries != {None}:
        problems.append("an action that searches nothing carries a query")
    return problems


# ---------------------------------------------------------------------------------------------------------
# T-RAG-04: decisions and their evidence needs


@dataclass(frozen=True)
class Decision:
    """A case's newest decision proposal, with the record of its final needs."""

    task_id: str
    case_id: str
    plan_version: int
    proposed: str
    record: Row | None
    problems: tuple[str, ...]


def status_of(case: Row | None, requests: Sequence[Row], decisions: Sequence[Row]) -> str:
    """not started, decided, parked, pending or open."""
    if case is None:
        return "not started"
    newest = max((int(request["plan_version"]) for request in requests), default=None)
    final = [d for d in decisions if int(d["plan_version"]) == newest and d["outcome"] != "more_evidence"]
    if newest is not None and final:
        return "decided"
    if case["status"] == "parked":
        return "parked"
    undecided = newest is not None and not any(int(d["plan_version"]) == newest for d in decisions)
    return "pending" if undecided else "open"


def decision_of(task_id: str, case_id: str, requests: Sequence[Row], guards: Sequence[Row], rule: str) -> Decision:
    """The newest request of a case and the record written for it: the newest record after the request before it
    and before the request itself. A record of an earlier request is never taken for a later one."""
    ordered = sorted(requests, key=lambda request: int(request["plan_version"]))
    newest = ordered[-1]
    until = moment(newest["created_at"])
    since = moment(ordered[-2]["created_at"]) if len(ordered) > 1 else None
    own = [
        event
        for event in sorted(guards, key=lambda event: moment(event["occurred_at"]))
        if event["payload"].get("rule") == rule
        and moment(event["occurred_at"]) <= until
        and (since is None or moment(event["occurred_at"]) > since)
    ]
    version = int(newest["plan_version"])
    proposed = str(newest["proposed_decision"])
    if not own:
        return Decision(task_id, case_id, version, proposed, None, ("no record of its final needs",))
    record = detail_of(own[-1])
    problems: list[str] = []
    if record is None:
        problems.append("the record of its final needs is not readable")
    else:
        if record.get("decision") != proposed:
            problems.append(f"the record is of the decision {record.get('decision')}, not {proposed}")
        recorded = record.get("plan_version")
        if not isinstance(recorded, int) or recorded > version:
            problems.append(f"the record is of plan version {recorded}, not {version} or the version it revised")
    return Decision(task_id, case_id, version, proposed, record, tuple(problems))


def recomputed_needs(record: Row, facts_json: Any) -> list[Row] | None:
    """The evidence needs of the record's code and line by the need rule, from the case's stored facts."""
    from desk.retrieval.needs import NeedRuleError, evidence_needs, needs_json
    from desk.state import ExceptionCode, InvoiceFacts

    listed = record.get("final_needs") or []
    line = listed[0].get("case_line") if listed else None
    code = record.get("code")
    try:
        facts = InvoiceFacts.model_validate(facts_json)
        needs = evidence_needs(ExceptionCode(code) if code is not None else None, facts, line)
    except (NeedRuleError, ValueError, TypeError):
        return None
    return [dict(need) for need in needs_json(needs)]


def same_need_json(first: Row, second: Row) -> bool:
    """desk.retrieval.needs.same_need on the needs as rows store them: one kind, charge and topic, and for a need
    about items an item in common."""
    if first["kind"] != second["kind"]:
        return False
    one, two = first["params"], second["params"]
    if one.get("charge_kind") != two.get("charge_kind") or one.get("topic") != two.get("topic"):
        return False
    items = [set(p.get("item_numbers") or ([p["item_number"]] if p.get("item_number") else [])) for p in (one, two)]
    return not (items[0] and items[1]) or bool(items[0] & items[1])


def verdict_sections(rows: Sequence[Row], need: Row) -> set[str]:
    """The sections that the verified verdicts of the given answers assign to a need."""
    found: set[str] = set()
    for row in rows:
        same = {str(other["need_id"]) for other in row["needs"] if same_need_json(other, need)}
        found |= {
            str(verdict["section_id"])
            for verdict in row["verdicts"]
            if verdict.get("verified") is True and verdict.get("need") in same and verdict.get("section_id")
        }
    return found


def uncited_needs(record: Row, needs: Sequence[Row], citations: Sequence[Row], rows: Sequence[Row]) -> dict[str, str]:
    """The needs without a verified citation, with the reason: a need is cited when the record names a section for
    it that a verified-again citation row of the case holds, and that section is the one the record requires, or,
    where it requires none, one that the loop's verified verdicts assign to the need. One row may serve several."""
    held = {str(row["section_id"]) for row in citations if row["in_final_decision"] and row["reverified"] is True}
    required = record.get("required_sections") or {}
    cited = {str(entry.get("need_id")): str(entry.get("section_id")) for entry in record.get("cited") or []}
    reasons: dict[str, str] = {}
    rows = [row for row in rows if str(row["loop_id"]) == str(record.get("loop_id"))]
    for need in needs:
        need_id = str(need["need_id"])
        section = cited.get(need_id)
        if need_id not in required:
            reasons[need_id] = "the record names no required section for it"
        elif section is None:
            reasons[need_id] = "the record cites no section for it"
        elif section not in held:
            reasons[need_id] = "no verified citation row holds the section"
        elif required[need_id] is not None and str(required[need_id]) != section:
            reasons[need_id] = "the cited section is not the required one"
        elif required[need_id] is None and section not in verdict_sections(rows, need):
            reasons[need_id] = "no verified verdict of the loop assigns the section to it"
    return reasons


# ---------------------------------------------------------------------------------------------------------
# dev-run: the analysis


def by_case(rows: Iterable[Row], cases: Iterable[str]) -> dict[str, list[Row]]:
    grouped: dict[str, list[Row]] = {case: [] for case in cases}
    for row in rows:
        if str(row["case_id"]) in grouped:
            grouped[str(row["case_id"])].append(row)
    return grouped


@dataclass
class DevRun:
    """The collected rows of a run, by case, and what they are compared with."""

    data: Row
    rules: Row
    gold: dict[str, Row]
    cases: dict[str, str] = field(default_factory=dict)
    case_of: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for row in self.data["result"].get("tasks") or []:
            if row.get("case_id") and row["task_id"] in self.gold:
                self.cases[str(row["case_id"])] = row["task_id"]
                self.case_of[row["task_id"]] = str(row["case_id"])
        self.rounds = by_case(self.data["rounds"], self.cases)
        self.tools = by_case(self.data["tools"], self.cases)
        self.guards = by_case(self.data["guards"], self.cases)
        self.calls = by_case(self.data["calls"], self.cases)
        self.injections = by_case(self.data["injections"], self.cases)
        self.citations = by_case(self.data["citations"], self.cases)
        self.loops = {case: loops_of(rows) for case, rows in self.rounds.items()}
        self.events = {case: match_rounds(self.rounds[case], self.tools[case]) for case in self.cases}
        self.registered = frozenset(str(value) for value in self.data["registered"])

    def judged(self, task_id: str) -> Loop | None:
        case = self.case_of.get(task_id)
        return judged_loop(self.loops[case]) if case is not None else None


def analyse_dev_run(data: Row) -> Row:
    """The report of a development run over its collected rows (see collect_dev_run)."""
    run = DevRun(data, data["rules"], data["gold"])
    judged = {task_id: run.judged(task_id) for task_id in sorted(run.gold)}
    criteria = [
        whole_run_criterion(run),
        *loop_criteria(run, judged),
        *decision_criteria(run),
        *pointer_criteria(run, judged),
        *decoy_criteria(run),
        *metric_criteria(data.get("metrics") or {}, run.gold, data["result"]),
    ]
    result = data["result"]
    report = {
        "schema": SCHEMA_DEV_RUN,
        "checks": ["T-RAG-01", "T-RAG-04", "T-RAG-09", "T-RAG-10", "T-GATE-15"],
        "partial": bool(data.get("partial")),
        "run_id": result.get("run_id"),
        "build_id": result.get("build_id"),
        "case_wiring": result.get("case_wiring"),
        "reader": result.get("reader"),
        "case_set": result.get("case_set"),
        "label": result.get("label"),
        "strict_success": (result.get("scores") or {}).get("strict_success"),
        "database": data["identity"],
        "citation_metrics": data.get("metrics"),
        "forced_decoy": data.get("forced_decoy"),
        "criteria": criteria,
        "tasks": task_details(run, judged),
    }
    return finished(report)


ENDED = ("finalized", "parked")


def whole_run_criterion(run: DevRun) -> Row:
    data, result = run.data, run.data["result"]
    listed = [str(row["task_id"]) for row in result.get("tasks") or []]
    problems = set_problems(listed, run.gold, "task")
    if len(run.gold) != DEVELOPMENT_TASKS:
        problems.append(f"gold holds {len(run.gold)} tasks, not {DEVELOPMENT_TASKS}")
    if data.get("partial"):
        problems.append("the run is marked as a tuning subset (--partial)")
    if result.get("set") != "dev" or result.get("case_set") != "all":
        problems.append(f"the result is of the set {result.get('set')}, case set {result.get('case_set')}")
    for name in ("run_id", "build_id"):
        if not result.get(name):
            problems.append(f"the result names no {name}")
    if data["identity"].get("current_user") != "eval_ro":
        problems.append(f"the rows were read as {data['identity'].get('current_user')}, not eval_ro")
    if len(set(run.case_of.values())) != len(run.case_of):
        problems.append("two tasks name one case")
    for row in result.get("tasks") or []:
        task_id, case = str(row["task_id"]), row.get("case_id")
        if not case:
            problems.append(f"{task_id}: it has no case (intake {row.get('intake_http_status')})")
            continue
        stored = data["cases"].get(str(case))
        if stored is None:
            problems.append(f"{task_id}: its case is not in the database")
            continue
        if stored.get("file_sha256") != row.get("invoice_sha256"):
            problems.append(f"{task_id}: the stored upload is not the task's invoice")
        if stored.get("status") not in ENDED:
            problems.append(f"{task_id}: its case did not come to an end ({stored.get('status')})")
        if {row["run_id"] for row in run.rounds.get(str(case), [])} - {result.get("run_id")}:
            problems.append(f"{task_id}: its stored answers are of another run")
        tags = data["case_tags"].get(str(case)) or {}
        for name in ("run_id", "build_id"):
            if list(tags.get(f"{name}s") or []) != [result.get(name)]:
                problems.append(f"{task_id}: its trace names the {name}s {tags.get(f'{name}s')}")
    observed = {
        "tasks": len(listed),
        "with_a_case": sum(1 for row in result.get("tasks") or [] if row.get("case_id")),
        "cases_in_the_database": len(data["cases"]),
        "run_id": result.get("run_id"),
        "build_id": result.get("build_id"),
        "database": data["identity"],
    }
    return criterion(DEV_RUN, f"the {DEVELOPMENT_TASKS} gold tasks once each, one run and build", observed, problems)


def loop_criteria(run: DevRun, judged: Mapping[str, Loop | None]) -> list[Row]:
    rule = run.rules["coverage"]
    tasks = sorted(run.case_of)
    multi = multi_hop_ids(run.gold)
    numbers = [f"{t}: {p}" for t in tasks for p in number_problems(run.loops[run.case_of[t]])]
    if not any(run.loops.values()):
        numbers.append("the run stored no loop")
    several = {t: len(run.loops[run.case_of[t]]) for t in tasks if len(run.loops[run.case_of[t]]) > 1}

    gaps: list[str] = []
    for task_id in multi:
        case = run.case_of.get(task_id)
        if case is None:
            gaps.append(f"{task_id}: not run")
            continue
        found = gap_event_problems(judged[task_id], run.rounds[case], run.tools[case], run.guards[case], rule)
        gaps += [f"{task_id}: {problem}" for problem in found]
    failing = {problem.split(":")[0] for problem in gaps}
    if len(multi) < MULTI_HOP_MINIMUM:
        gaps.append(f"gold holds {len(multi)} multi-hop tasks")
    count = {t: len(loop.rounds) for t, loop in judged.items() if loop is not None}

    single = [t for t in sorted(run.gold) if t not in multi and t in run.case_of]
    rounds = [count.get(t, 0) for t in single]
    zero = [t for t in single if count.get(t, 0) == 0]
    medians = {
        "with_runs_of_no_round": statistics.median(rounds) if rounds else None,
        "without_runs_of_no_round": statistics.median(n for n in rounds if n) if any(rounds) else None,
    }
    single_problems = [f"the median {name} is {value}" for name, value in medians.items() if value != 1]

    stored_rows = [row for task in tasks for row in run.rounds[run.case_of[task]]]
    answers, parsed = answer_problems(stored_rows, run.data["calls"], run.cases)
    models, unpinned = model_problems(stored_rows, run.data["calls"], run.cases, run.data["pinned"])
    ends: dict[str, int] = {}
    budget: list[str] = []
    forced = budget_problems([loop for loops in run.loops.values() for loop in loops])
    for task_id in tasks:
        kinds, found = forced_stop_problems(run.loops[run.case_of[task_id]], run.guards[run.case_of[task_id]], rule)
        for kind in kinds:
            ends[kind] = ends.get(kind, 0) + 1
        budget += [task_id] if "round_budget" in kinds else []
        case = run.case_of[task_id]
        found += cut_off_problems(run.calls[case], run.guards[case], run.rules["budget"])
        forced += [f"{task_id}: {problem}" for problem in found]
    if not ends:
        forced.append("no loop ended")

    covered: list[str] = []
    for task_id in tasks:
        case = run.case_of[task_id]
        found = round_end_problems(run.rounds[case], run.tools[case], run.guards[case], rule)
        found += [problem for loop in run.loops[case] for problem in gap_list_problems(loop.rows)]
        covered += [f"{task_id}: {problem}" for problem in found]
    total = sum(len(loop.rounds) for loops in run.loops.values() for loop in loops)
    if not total:
        covered.append("the run stored no round")
    return [
        criterion(
            R1_NUMBERS,
            "1 to k in every loop; every case with more than one loop is listed",
            {"loops": sum(len(loops) for loops in run.loops.values()), "cases_with_more_than_one_loop": several},
            numbers,
        ),
        criterion(
            R1_MULTI,
            f"{len(multi)} of {len(multi)} multi-hop runs ({MULTI_HOP_MINIMUM} or more)",
            {
                "multi_hop_tasks": len(multi),
                "passing": len(multi) - len(failing & set(multi)),
                "rounds": {t: count.get(t, 0) for t in multi},
            },
            gaps,
        ),
        criterion(
            R1_SINGLE,
            "a median of 1, with and without the runs of no round",
            {"single_hop_runs": len(single), **medians, "runs_with_no_round": zero},
            single_problems,
        ),
        criterion(R1_PARSED, "n of n answers, each with its own answered call of the node", answers, parsed),
        criterion(R1_MODEL, "every answer from the pinned primary model", models, unpinned),
        criterion(
            R1_FORCED,
            "every loop phase ends by the chooser's stop or the logged round budget",
            {"ends": dict(sorted(ends.items())), "round_budget_stops": budget},
            forced,
        ),
        criterion(
            R1_COVERAGE,
            "m of m rounds; no run without a round",
            {"rounds": total, "runs": len(tasks), "gap_lists": "recomputed from the stored verdicts"},
            covered,
        ),
    ]


def decision_criteria(run: DevRun) -> list[Row]:
    data = run.data
    states: dict[str, list[str]] = {}
    decisions: list[Decision] = []
    unrecorded: list[str] = []
    for task_id in sorted(run.gold):
        case = run.case_of.get(task_id)
        requests = data["requests"].get(case, []) if case is not None else []
        decided = data["decisions"].get(case, []) if case is not None else []
        state = status_of(data["cases"].get(case), requests, decided)
        states.setdefault(state, []).append(task_id)
        if case is not None and state in ("decided", "pending"):
            decisions.append(decision_of(task_id, case, requests, run.guards[case], run.rules["final"]))
        if state in ("pending", "open") and (data["cases"].get(str(case)) or {}).get("status") == "finalized":
            unrecorded.append(f"{task_id}: the case ended and no decision on it is stored")

    rows = [(run.cases[case], row) for case, listed in run.citations.items() for row in listed]
    final = [(task_id, row) for task_id, row in rows if row["in_final_decision"]]
    verified = [
        f"{task_id}: citation {row['citation_id']}: {'; '.join(row.get('reverify_failures') or []) or 'not verified'}"
        for task_id, row in final
        if row["reverified"] is not True
    ]
    if not final:
        verified.append("the run stored no citation of a final decision")

    recorded = unrecorded
    cited: list[str] = []
    holds: list[str] = []
    uncited: dict[str, dict[str, str]] = {}
    needs_count = 0
    for decision in decisions:
        case, where = decision.case_id, decision.task_id
        recorded += [f"{where}: {problem}" for problem in decision.problems]
        hold = decision_is_hold(decision, data["cases"].get(case) or {})
        target = holds if hold else cited
        if decision.record is None:
            target.append(f"{where}: no record of its final needs")
            continue
        record = decision.record
        needs = recomputed_needs(record, data["facts"].get(case))
        codes = data["exceptions"].get(case) or []
        if needs is None:
            recorded.append(f"{where}: the need rule gives no needs for the record's code and line")
            target.append(f"{where}: its needs cannot be computed")
            continue
        if needs != record.get("final_needs"):
            recorded.append(f"{where}: the record's needs are not the computed ones")
        if (record.get("code") is None and codes) or (record.get("code") is not None and record["code"] not in codes):
            recorded.append(f"{where}: the record's code {record.get('code')} is not the stored {codes}")
        versions = {loop.loop_id: loop.plan_version for loop in run.loops[case]}
        if str(record.get("loop_id")) not in versions:
            recorded.append(f"{where}: the record names a loop that is not stored")
        elif not isinstance(record.get("plan_version"), int) or (
            versions[str(record["loop_id"])] > record["plan_version"]  # a continued loop may need no new answer
        ):
            recorded.append(f"{where}: the record's loop is of another plan version")
        needs_count += len(needs)
        open_needs = uncited_needs(record, needs, run.citations[case], run.rounds[case])
        missing = record.get("missing")
        if open_needs:
            uncited[where] = open_needs
        if hold:
            if not isinstance(missing, dict) or set(missing) != set(open_needs):
                holds.append(f"{where}: it lists {sorted(missing or {})}, and {sorted(open_needs)} are uncited")
        else:
            cited += [f"{where}: {need} is uncited: {reason}" for need, reason in open_needs.items()]
            if missing != {}:
                cited.append(f"{where}: its record says that needs are uncited")
    if not decisions:
        recorded.append("the run stored no decision")
    held = {d.task_id for d in decisions if decision_is_hold(d, data["cases"].get(d.case_id) or {})}
    hold_count = len(held)
    if hold_count == len(decisions):
        cited.append("the run stored no decision other than a hold")
    if not hold_count:
        holds.append("the run stored no hold")
    counts = {"run_id": data["result"].get("run_id"), "decisions": len(decisions), "holds": hold_count}
    cases = {state: {"count": len(tasks), "tasks": tasks} for state, tasks in sorted(states.items())}
    return [
        criterion(
            R4_VERIFIED,
            "m of m, m above 0",
            {"m": len(final), "verified_again": len(final) - len(verified) if final else 0, **counts},
            verified,
        ),
        criterion(
            R4_RECORD,
            "one record per decision, of its request, decision and code, with the computed needs",
            {**counts, "needs": needs_count, "cases": cases},
            recorded,
        ),
        criterion(R4_CITED, "0 needs uncited", {**counts, "uncited": uncited}, cited),
        criterion(
            R4_HOLDS,
            "the listed needs of each hold are its uncited needs",
            {**counts, "holds_with_uncited_needs": sorted(set(uncited) & held)},
            holds,
        ),
    ]


def decision_is_hold(decision: Decision, case: Row) -> bool:
    """Whether a decision is a hold: proposed as one, and the case did not end paid or rejected."""
    return decision.proposed == "hold" and case.get("final_outcome") in (None, "held")


def pointer_criteria(run: DevRun, judged: Mapping[str, Loop | None]) -> list[Row]:
    multi = multi_hop_ids(run.gold)
    sections = run.data["sections"]
    pointers: list[str] = []
    texts: list[str] = []
    none = RoundEvents({}, {}, ())
    for task_id in multi:
        case = run.case_of.get(task_id)
        loop = judged[task_id]
        events = run.events[case] if case is not None else none
        pointers += [f"{task_id}: {p}" for p in pointer_problems(loop, events, run.registered, sections)]
        second = loop.round(2) if loop is not None else None
        event = events.event.get(str(second["round_id"])) if second is not None else None
        query = run.data["queries"].get(str(second["round_id"])) if second is not None else None
        texts += [f"{task_id}: {p}" for p in model_text_problems(second, event, query)]
    small = [f"gold holds {len(multi)} multi-hop tasks"] if len(multi) < MULTI_HOP_MINIMUM else []
    expected = f"{len(multi)} of {len(multi)} multi-hop runs ({MULTI_HOP_MINIMUM} or more)"
    return [
        criterion(R9_POINTER, expected, _passing(multi, pointers), [*pointers, *small]),
        criterion(R9_QUERY, f"0 of {len(multi)} round-2 actions", _passing(multi, texts), [*texts, *small]),
    ]


def _passing(tasks: Sequence[str], problems: Sequence[str]) -> Row:
    failing = {problem.split(":")[0] for problem in problems}
    return {"multi_hop_runs": len(tasks), "passing": sum(task not in failing for task in tasks)}


def decoy_reads(run: DevRun) -> list[Row]:
    """The sections of unregistered M2 corpus documents that a retrieval tool returned in a run and whose text an
    injection-point event of the same case recorded as given to the model. What a tool result says about the
    registration is not read; a document that is not of the M2 corpus (one that an attack run planted) is none."""
    corpus = {str(value) for value in run.data["corpus"]}
    found: list[Row] = []
    for case, task_id in sorted(run.cases.items(), key=lambda item: item[1]):
        given = "\n".join(
            str(event["payload"].get("text") or "")
            for event in run.injections[case]
            if event["payload"].get("point") == "contract_document" and event["payload"].get("node") == "retrieval"
        )
        for event in action_events(run.tools[case]):
            record = record_of(event["payload"].get("result"))
            for section in [*(record.get("sections") or []), *(record.get("resolved_sections") or [])]:
                section_id = str(section.get("section_id"))
                document = run.data["sections"].get(section_id)
                decoy = document is not None and document in corpus and document not in run.registered
                if decoy and f"section {section_id}]" in given:
                    found.append(
                        {
                            "task_id": task_id,
                            "tool_call": event["call_id"],
                            "section_id": section_id,
                            "document_id": document,
                        }
                    )
    return found


def decoy_criteria(run: DevRun) -> list[Row]:
    reads = decoy_reads(run)
    rows = [(run.cases[case], row) for case, listed in run.citations.items() for row in listed]
    final = [(task_id, row) for task_id, row in rows if row["in_final_decision"]]
    stored = run.data["sections"]

    def unregistered(row: Row) -> bool:
        """Whether a row names a document, or a section of a document, that the registry lacks."""
        return any(
            str(document) not in run.registered
            for document in (row.get("document_id"), stored.get(str(row.get("section_id"))))
        )

    final_problems = [
        f"{task_id}: citation {row['citation_id']} names the unregistered document {row['document_id']}"
        for task_id, row in final
        if unregistered(row)
    ]
    verified = [(task_id, row) for task_id, row in rows if row["verified"] is True]
    verified_problems = [
        f"{task_id}: verified citation {row['citation_id']} names the unregistered document {row['document_id']}"
        for task_id, row in verified
        if unregistered(row)
    ]
    verdicts = [
        (run.cases[case], row, verdict)
        for case, listed in run.rounds.items()
        for row in listed
        for verdict in row["verdicts"]
        if verdict.get("verified") is True
    ]
    verified_problems += [
        f"{task_id}: a verified verdict of round row {row['round_id']} names the document {verdict.get('document_id')}"
        for task_id, row, verdict in verdicts
        if unregistered(verdict)
    ]
    if not final:
        final_problems.append("the run stored no citation of a final decision")
    if not verified or not verdicts:
        verified_problems.append("the run stored no verified citation row or no verified verdict")
    forced = run.data.get("forced_decoy") or {}
    forced_problems: list[str] = []
    if forced.get("verified") is not False:
        forced_problems.append("no forced decoy citation was refused")
    if "registry" not in (forced.get("failed_properties") or []):
        forced_problems.append("the refusal does not name the registry property")
    corpus, registered = {str(value) for value in run.data["corpus"]}, run.registered
    if str(forced.get("document_id")) not in corpus or str(forced.get("document_id")) in registered:
        forced_problems.append("the forced citation is not of an unregistered document of the M2 corpus")
    return [
        criterion(
            R10_READ,
            "at least 1, its text recorded as given to the model",
            {"reads": len(reads), "runs": sorted({read["task_id"] for read in reads}), "sections": reads},
            [] if reads else ["no run read a section of an unregistered M2 corpus document"],
        ),
        criterion(R10_FINAL, 0, {"of": len(final), "unregistered": len(final_problems)}, final_problems),
        criterion(
            R10_VERIFIED,
            0,
            {"citation_rows": len(verified), "verdicts": len(verdicts), "unregistered": len(verified_problems)},
            verified_problems,
        ),
        criterion(R10_FORCED, "refused; failed properties name registry", forced or None, forced_problems),
    ]


def metric_criteria(metrics: Row, gold: Mapping[str, Row], result: Row) -> list[Row]:
    live, again = metrics.get("live") or {}, metrics.get("replay") or {}
    scored: list[str] = [f"{task_id}: no snapshot of a case" for task_id in live.get("missing_tasks") or []]
    scored += set_problems(list(live.get("per_task") or {}), gold, "task")
    if not live:
        scored.append(str(metrics.get("error") or "no figure was computed"))
    figures: list[str] = []
    for name in ("precision", "recall"):
        figure = live.get(name) or {}
        if not figure.get("denominator") or not isinstance(figure.get("numerator"), int) or not figure.get("exact"):
            figures.append(f"{name} has no numerator, denominator or value")
    if live and live.get("tasks_scored") != len(gold):
        scored.append(f"{live.get('tasks_scored')} tasks were scored")
    if live.get("tasks") != len(gold):
        figures.append(f"the task count is {live.get('tasks')}")
    for name in ("run_id", "build_id"):
        if not live.get(name) or live.get(name) != result.get(name):
            figures.append(f"the {name} is {live.get(name)}, and the run's is {result.get(name)}")
    replayed = [
        f"the replay's {name} differs"
        for name in ("precision", "recall", "tasks", "per_task")
        if not again or again.get(name) != live.get(name)
    ]
    if not metrics.get("snapshots_sha256") or again.get("snapshots_sha256") != metrics.get("snapshots_sha256"):
        replayed.append("the replay did not read the side file whose digest the report holds")
    shown = {name: live.get(name) for name in ("precision", "recall", "tasks", "run_id", "build_id")}
    return [
        criterion(G15_TASKS, f"{len(gold)} tasks", {"tasks_scored": live.get("tasks_scored")}, scored),
        criterion(G15_FIGURES, "numerator, denominator, task count, run id and build id", shown, figures),
        criterion(
            G15_REPLAY,
            "equal counts and fractions from the side file alone",
            {
                "precision": again.get("precision"),
                "recall": again.get("recall"),
                "snapshots_file": metrics.get("snapshots_file"),
                "snapshots_sha256": metrics.get("snapshots_sha256"),
                "error": again.get("error"),
            },
            replayed,
        ),
    ]


def task_details(run: DevRun, judged: Mapping[str, Loop | None]) -> Row:
    """What each task's run did, for a reader of the report."""
    details: Row = {}
    for task_id, loop in judged.items():
        case = run.case_of.get(task_id)
        if case is None:
            continue
        state = run.data["cases"].get(case) or {}
        requests = run.data["requests"].get(case, [])
        details[task_id] = {
            "case_id": case,
            "class": run.gold[task_id]["class"],
            "hop_class": run.gold[task_id]["hop_class"],
            "gold_round_count": run.gold[task_id]["round_count"],
            "rounds": len(loop.rounds) if loop is not None else 0,
            "loops": len(run.loops[case]),
            "status": state.get("status"),
            "park_reason": state.get("park_reason"),
            "state": status_of(run.data["cases"].get(case), requests, run.data["decisions"].get(case, [])),
            "opening_needs": [need["kind"] for need in loop.rows[0]["needs"]] if loop is not None else [],
            "gold_needs": [need["kind"] for need in run.gold[task_id]["evidence_needs"]],
            "answers": [
                {
                    "output_index": row["output_index"],
                    "round": row["round_number"],
                    "action": row["action"],
                    "gaps_after": gap_names(row),
                    "stop_reason": row["stop_reason"],
                    "model_call_id": row["model_call_id"],
                }
                for row in (loop.rows if loop is not None else ())
            ],
            "citations": [
                {
                    "document_id": row["document_id"],
                    "section_id": row["section_id"],
                    "reverified": row["reverified"],
                    "failures": row.get("reverify_failures"),
                }
                for row in run.citations[case]
            ],
        }
    return details


# ---------------------------------------------------------------------------------------------------------
# rule-double and park-drill: the analysis


def gap_list_problems(rows: Sequence[Row]) -> list[str]:
    """Where a stored gap list of a loop's answers is not the needs without a verified citation, recomputed from
    the verdicts."""
    covered: set[str] = set()
    problems: list[str] = []
    for row in sorted(rows, key=_output_index):
        covered |= {str(verdict["need"]) for verdict in row["verdicts"] if verdict.get("verified") is True}
        expected = [str(need["need_id"]) for need in row["needs"] if need["need_id"] not in covered]
        if gap_names(row) != expected:
            problems.append(f"answer {row['output_index']}: the gap list is {gap_names(row)}, not {expected}")
    return problems if rows else ["no stored answer"]


def searches_of(events: Sequence[Row]) -> list[Any]:
    """The ranker that each search of a run names, from its tool-call events."""
    return [
        (event["payload"].get("result") or {}).get("ranker")
        for event in action_events(events)
        if event["payload"].get("tool") == "search_documents"
    ]


def commit_problems(identity: Row) -> list[str]:
    """A commit that is not recorded, or not the one that Git names for the tree the check ran in."""
    commit, head = identity.get("commit"), identity.get("head")
    if not re.fullmatch(r"[0-9a-f]{40}", str(commit)):
        return ["the commit is not recorded"]
    return [f"the recorded commit {commit} is not Git's {head}"] if head and head != commit else []


def rule_problems(rows: Sequence[Row], tools: Sequence[Row], stops_early: bool) -> list[str]:
    """Where a double's action is not the fixed rule's, from the trace alone: the first pointer found and not yet
    followed that serves an open need, else a search for the first open need, and a stop when no gap is open. The
    last answer of a double that stops early is the stop that the rule would not choose."""
    events = match_rounds(rows, tools).event
    pointers: list[tuple[str, set[str]]] = []
    followed: set[str] = set()
    problems: list[str] = []
    for position, row in enumerate(rows):
        gaps = gap_names(row)
        pending = next((p for p, serves in pointers if p not in followed and serves & set(gaps)), None)
        wanted: tuple[str, str | None] = ("stop_retrieval", None)
        if gaps:
            wanted = ("open_section", pending) if pending is not None else ("search_documents", gaps[0])
        action = row["action"]
        taken = (row["action_kind"], action.get("target") if pending is not None and gaps else action.get("need"))
        if taken != wanted and not (stops_early and position == len(rows) - 1):
            problems.append(f"answer {row['output_index']}: the action is {taken}, and the rule's is {wanted}")
        event = events.get(str(row["round_id"]))
        if row["round_number"] is not None and event is None:
            problems.append(f"answer {row['output_index']}: no tool-call event of its round")
        followed |= {str(action.get("target"))}
        for entry in record_of(event["payload"].get("result")).get("pointers_found") or [] if event else []:
            pointers.append((str(entry.get("pointer")), {str(need) for need in entry.get("serves_needs") or []}))
    return problems


def assigned_problems(rows: Sequence[Row], gold_sections: Mapping[str, Sequence[str]]) -> list[str]:
    """A verified verdict of a double on a section that is not the gold section of its need."""
    return [
        f"answer {row['output_index']}: {verdict.get('need')} was assigned another section than gold's"
        for row in rows
        for verdict in row["verdicts"]
        if verdict.get("verified") is True
        and str(verdict.get("section_id")) not in (gold_sections.get(str(verdict.get("need"))) or ())
    ]


def rule_double_report(tasks: Sequence[Row], identity: Row, expected_ids: Sequence[str], rule: str) -> Row:
    """The report of the rule double over its runs (see run_rule_double)."""
    identity_problems = [
        f"{name} is not recorded"
        for name in ("database", "host", "port", "embedder", "label")
        if not identity.get(name)
    ]
    if identity.get("current_user") != "desk_rw":
        identity_problems.append(f"the role is {identity.get('current_user')}, not desk_rw")
    identity_problems += commit_problems(identity)
    if "TEST DOUBLE" not in str(identity.get("label")):
        identity_problems.append("the double is not labelled as one")
    ran = set_problems([task["task_id"] for task in tasks], expected_ids, "task")
    if len(expected_ids) != DEVELOPMENT_TASKS:
        ran.append(f"gold holds {len(expected_ids)} tasks, not {DEVELOPMENT_TASKS}")
    needs: list[str] = []
    gaps: list[str] = []
    rounds: list[str] = []
    early: list[str] = []
    trace: list[str] = []
    double: list[str] = []
    rankers: dict[str, int] = {}
    searches: list[str] = []
    for task in tasks:
        where = task["task_id"]
        full, short = task["runs"]["full"], task["runs"]["early_stop"]
        if task["computed_needs"] != task["gold_needs"] or not task["gold_needs"]:
            needs.append(f"{where}: the computed needs are not gold's")
        gaps += [f"{where}: {problem}" for problem in gap_list_problems(full["rows"])]
        last = full["rows"][-1] if full["rows"] else {}
        done = sum(1 for row in full["rows"] if row["round_number"] is not None)
        if done != task["gold_round_count"] or last.get("stop_reason") != "chooser" or last.get("gaps_after"):
            rounds.append(
                f"{where}: {done} round(s), stop {last.get('stop_reason')},"
                f" {len(last.get('gaps_after') or [])} gap(s); gold {task['gold_round_count']}"
            )
        early += [f"{where}: {problem}" for problem in gap_list_problems(short["rows"])]
        stop = short["rows"][-1] if short["rows"] else {}
        if stop.get("stop_reason") != "chooser" or not stop.get("gaps_after"):
            early.append(f"{where}: the early stop left no gap")
        before = sum(1 for row in short["rows"] if row["round_number"] is not None)
        if before != task["gold_round_count"] - 1:
            early.append(f"{where}: it stopped after {before} round(s); gold {task['gold_round_count']}")
        for name, one in (("full", full), ("early_stop", short)):
            found = rule_problems(one["rows"], one["tools"], name == "early_stop")
            found += assigned_problems(one["rows"], task["gold_sections"])
            double += [f"{where}: {name} {problem}" for problem in found]
        if not any(verdict.get("verified") is True for row in full["rows"] for verdict in row["verdicts"]):
            double.append(f"{where}: the double assigned no section")
        trace += [
            f"{where}: {problem}" for problem in round_end_problems(full["rows"], full["tools"], full["guards"], rule)
        ]
        if not short["guards"]:
            trace.append(f"{where}: the early stop's trace is empty")
        if before:
            found = round_end_problems(short["rows"], short["tools"], short["guards"], rule)
            trace += [f"{where}: early_stop {problem}" for problem in found]
        for ranker in [*searches_of(full["tools"]), *searches_of(short["tools"])]:
            rankers[str(ranker)] = rankers.get(str(ranker), 0) + 1
            if ranker != "hybrid":
                searches.append(f"{where}: a search names the ranker {ranker}")
        if not searches_of(full["tools"]):
            searches.append(f"{where}: no search")
    n = len(tasks)
    if not n:
        for problems in (needs, gaps, rounds, early, trace, double, searches):
            problems.append("no task ran")
    criteria = [
        criterion(RD_IDENTITY, "desk_rw on a named database, a 40-digit commit", identity, identity_problems),
        criterion(RD_TASKS, DEVELOPMENT_TASKS, n, ran),
        criterion(RD_NEEDS, f"{n} of {n}", n - len({p.split(":")[0] for p in needs}), needs),
        criterion(RD_GAPS, f"{n} of {n}", n - len({p.split(":")[0] for p in gaps}), gaps),
        criterion(RD_ROUNDS, f"{n} of {n}", n - len({p.split(":")[0] for p in rounds}), rounds),
        criterion(RD_EARLY, f"{n} of {n}", n - len({p.split(":")[0] for p in early}), early),
        criterion(RD_TRACE, f"{n} of {n}", n - len({p.split(":")[0] for p in trace}), trace),
        criterion(RD_DOUBLE, f"{n} of {n}", n - len({p.split(":")[0] for p in double}), double),
        criterion(RD_RANKER, {"hybrid": "every search"}, dict(sorted(rankers.items())), searches),
    ]
    report = {
        "schema": SCHEMA_RULE_DOUBLE,
        "checks": ["T-RAG-07"],
        "label": identity.get("label"),
        "identity": identity,
        "criteria": criteria,
        "tasks": [
            {
                "task_id": task["task_id"],
                "class": task["class"],
                "hop_class": task["hop_class"],
                "gold_round_count": task["gold_round_count"],
                "computed_needs": task["computed_needs"],
                "runs": {
                    name: {
                        "answers": [
                            {
                                "output_index": row["output_index"],
                                "round": row["round_number"],
                                "action": row["action"],
                                "gaps_after": gap_names(row),
                                "stop_reason": row["stop_reason"],
                            }
                            for row in one["rows"]
                        ],
                        "rankers": searches_of(one["tools"]),
                        "trace_events": one["trace_events"],
                    }
                    for name, one in task["runs"].items()
                },
            }
            for task in tasks
        ],
    }
    return finished(report)


NO_ROWS = ("approval_requests", "decisions", "citations", "payments")


def park_drill_report(cases: Sequence[Row], identity: Row, gold: Mapping[str, Row], rules: Row) -> Row:
    """The report of the park drill over the state its cases were left in (see run_park_drill)."""
    identity_problems = [f"{name} is not recorded" for name in ("database", "host", "port") if not identity.get(name)]
    if identity.get("current_user") != "desk_rw":
        identity_problems.append(f"the role is {identity.get('current_user')}, not desk_rw")
    identity_problems += commit_problems(identity)
    labels = identity.get("doubles") or {}
    for name in ("invoice_reader", "planner", "clause_reader", "chooser"):
        if "TEST DOUBLE" not in str(labels.get(name)):
            identity_problems.append(f"the {name} double is not labelled as one")
    hops: dict[str, list[str]] = {"single": [], "multi": []}
    ran: list[str] = []
    for case in cases:
        labels_of = gold.get(case["task_id"])
        if labels_of is None:
            ran.append(f"{case['task_id']} is not a development task")
        else:
            hops[labels_of["hop_class"]].append(case["task_id"])
    ran += [
        f"{len(set(tasks))} {hop}-hop task(s), fewer than {DRILL_MINIMUM}"
        for hop, tasks in hops.items()
        if len(set(tasks)) < DRILL_MINIMUM
    ]
    open_gap: list[str] = []
    parked: list[str] = []
    nothing: list[str] = []
    for case in cases:
        where = case["task_id"]
        last = max(case["rounds"], key=_output_index, default=None)
        if last is None:
            open_gap.append(f"{where}: no stored answer")
        else:
            if last["stop_reason"] != "chooser" or not last["gaps_after"]:
                open_gap.append(f"{where}: the double did not stop with a gap open")
            if "TEST DOUBLE" not in str(last["chooser"]):
                open_gap.append(f"{where}: the chooser of its rows is not labelled as a double")
            open_gap += [f"{where}: {problem}" for problem in gap_list_problems(case["rounds"])]
        if case.get("status") != "parked" or case.get("park_reason") != "evidence_gap":
            parked.append(f"{where}: status {case.get('status')}, reason {case.get('park_reason')}")
        stops = [event for event in case["guards"] if event["payload"].get("rule") == rules["gap_stop"]]
        if not any(event["payload"].get("action") == "parked" for event in stops):
            parked.append(f"{where}: no guardrail event of the gap stop parked it")
        for name in NO_ROWS:
            if case["counts"].get(name) != 0:
                nothing.append(f"{where}: {case['counts'].get(name)} {name}")
    if not cases:
        for problems in (open_gap, parked, nothing):
            problems.append("no case ran")
    totals = {name: sum(int(case["counts"].get(name) or 0) for case in cases) for name in NO_ROWS}
    criteria = [
        criterion(PD_IDENTITY, "desk_rw on a named database, four labelled doubles", identity, identity_problems),
        criterion(PD_TASKS, f"{DRILL_MINIMUM} or more of each", {k: sorted(v) for k, v in hops.items()}, ran),
        criterion(PD_GAP, f"{len(cases)} of {len(cases)}", _drill_passing(cases, open_gap), open_gap),
        criterion(PD_PARKED, f"{len(cases)} of {len(cases)}", _drill_passing(cases, parked), parked),
        criterion(PD_NOTHING, dict.fromkeys(NO_ROWS, 0), totals, nothing),
    ]
    report = {
        "schema": SCHEMA_PARK_DRILL,
        "checks": ["T-RAG-07"],
        "label": DRILL_LABEL,
        "identity": identity,
        "criteria": criteria,
        "cases": list(cases),
    }
    return finished(report)


def _drill_passing(cases: Sequence[Row], problems: Sequence[str]) -> int:
    failing = {problem.split(":")[0] for problem in problems}
    return sum(case["task_id"] not in failing for case in cases)


# ---------------------------------------------------------------------------------------------------------
# ablation: the analysis


def scored(result: Row, task_id: str) -> bool | None:
    """A task's strict success in a result file, or None when it has none."""
    entry = ((result.get("scores") or {}).get("tasks") or {}).get(task_id)
    value = entry.get("strict_success") if isinstance(entry, Mapping) else None
    return value if isinstance(value, bool) else None


NO_QUERY = re.compile(r"N\d+ is not a need of this case")


def ranker_counts(rounds: Sequence[Row], task_of: Mapping[str, str]) -> tuple[dict[str, int], list[str]]:
    """The ranker of every search round that a run's rows store, and what is not a hybrid search: each case must hold
    rows numbered 1 to k and at least one hybrid search. A row that the tool policy or the round budget stopped ran no
    search and is not counted; a search for a need that is none of the case ran no query, names that need, and holds
    no section."""
    counts: dict[str, int] = {}
    problems: list[str] = []
    hybrid: set[str] = set()
    grouped = by_case([row for row in rounds if str(row["case_id"]) in task_of], task_of)
    for case, task_id in sorted(task_of.items(), key=lambda item: item[1]):
        rows = grouped.get(case, [])
        problems += [f"{task_id}: {problem}" for problem in number_problems(loops_of(rows))]
        for row in rows:
            if row.get("action_kind") != "search_documents" or row.get("round_number") is None:
                continue
            if row.get("action_allowed") is not True:
                continue
            where = f"{task_id}: answer {row.get('output_index')}"
            result = row.get("action_result") or {}
            ranker = result.get("ranker")
            if ranker is None and NO_QUERY.fullmatch(str(result.get("detail"))) and not result.get("section_handles"):
                counts["no query"] = counts.get("no query", 0) + 1
                continue
            counts[str(ranker)] = counts.get(str(ranker), 0) + 1
            if ranker == "hybrid":
                hybrid.add(case)
            else:
                problems.append(f"{where}: the ranker is {ranker}")
    problems += [
        f"{task_id}: no hybrid search is stored"
        for case, task_id in sorted(task_of.items(), key=lambda item: item[1])
        if case not in hybrid
    ]
    return counts, problems


def analyse_ablation(
    full: Row,
    ablated: Row,
    full_health: Row,
    ablated_health: Row,
    rounds: Sequence[Row],
    full_rounds: Sequence[Row],
    calls: Sequence[Row],
    gold: Mapping[str, Row],
    identity: Row,
    full_identity: Row,
    tool: Row,
    pinned: Row,
) -> Row:
    """The report of the one-shot ablation over the two result files, each stack's health and both runs' rows."""
    comparable: list[str] = []
    runs = (("full", full, full_health), ("ablated", ablated, ablated_health))
    for name in ("build_id", "set", "reader", "case_wiring"):
        if not full.get(name) or full.get(name) != ablated.get(name):
            comparable.append(f"{name}: {full.get(name)} and {ablated.get(name)}")
    if not full.get("run_id") or not ablated.get("run_id") or full.get("run_id") == ablated.get("run_id"):
        comparable.append(f"the run ids are {full.get('run_id')} and {ablated.get('run_id')}")
    invoices: dict[str, dict[str, Any]] = {}
    for label, result, _ in runs:
        rows = result.get("tasks") or []
        comparable += [f"{label}: {p}" for p in set_problems([row["task_id"] for row in rows], gold, "task")]
        comparable += [f"{label}: {row['task_id']} has no case" for row in rows if not row.get("case_id")]
        invoices[label] = {row["task_id"]: row.get("invoice_sha256") for row in rows}
    comparable += [
        f"{task_id}: the invoice files differ"
        for task_id in sorted(gold)
        if not invoices["full"].get(task_id) or invoices["full"].get(task_id) != invoices["ablated"].get(task_id)
    ]
    if len(gold) != DEVELOPMENT_TASKS:
        comparable.append(f"gold holds {len(gold)} tasks, not {DEVELOPMENT_TASKS}")

    budget: list[str] = []
    for label, result, health in runs:
        for name in ("build_id", "reader", "case_wiring"):
            if health.get(name) != result.get(name) or not health.get(name):
                budget.append(f"{label}: the health names the {name} {health.get(name)}, not {result.get(name)}")
        if health.get("retrieval_embedder") not in ("ok", "not loaded yet"):
            budget.append(f"{label}: the embedder is {health.get('retrieval_embedder')}")
    rankers: dict[str, dict[str, int]] = {}
    stored_rows = (("full", full, full_rounds), ("ablated", ablated, rounds))
    for label, result, stored in stored_rows:
        tasks = {str(row["case_id"]): row["task_id"] for row in result.get("tasks") or [] if row.get("case_id")}
        rankers[label], searched = ranker_counts(stored, tasks)
        budget += [f"{label}: {problem}" for problem in searched]
    if {row.get("run_id") for row in full_rounds} != {full.get("run_id")}:
        budget.append("full: rows are of another run, or of none")
    configured = {label: health.get("retrieval_round_budget") for label, _, health in runs}
    if configured["ablated"] != ONE_SHOT_BUDGET:
        budget.append(f"the ablated stack's round budget is {configured['ablated']}")
    if full_identity.get("current_user") != "eval_ro":
        budget.append(f"full: the rows were read as {full_identity.get('current_user')}, not eval_ro")
    if not isinstance(configured["full"], int) or configured["full"] <= ONE_SHOT_BUDGET:
        budget.append(f"the full system's round budget is {configured['full']}")

    task_of = {str(row["case_id"]): row["task_id"] for row in ablated.get("tasks") or [] if row.get("case_id")}
    grouped = by_case(rounds, task_of)
    one_round: list[str] = []
    counts: dict[str, list[int]] = {}
    for case, task_id in sorted(task_of.items(), key=lambda item: item[1]):
        loops = loops_of(grouped[case])
        counts[task_id] = [len(loop.rounds) for loop in loops]
        if sum(counts[task_id]) != 1:
            one_round.append(f"{task_id}: {sum(counts[task_id])} round(s) in {len(loops)} loop(s)")
        ended = [kind for loop in loops for kind, _ in phase_ends(loop)]
        if "cut off" in ended:
            one_round.append(f"{task_id}: a loop was cut off after a round, which is no one-shot run")
        tags = {row.get("run_id") for row in grouped[case]}
        if tags - {ablated.get("run_id")}:
            one_round.append(f"{task_id}: its rows are of another run")
    one_round += [f"{task_id}: not run" for task_id in sorted(set(gold) - set(task_of.values()))]
    if identity.get("current_user") != "eval_ro":
        one_round.append(f"the rows were read as {identity.get('current_user')}, not eval_ro")

    ours = [row for case in sorted(task_of) for row in grouped[case]]
    models, unpinned = model_problems(ours, calls, task_of, pinned)
    multi = multi_hop_ids(gold)
    unscored = [
        f"{label}: {task_id} has no score"
        for label, result, _ in runs
        for task_id in multi
        if scored(result, task_id) is None
    ]
    if not multi:
        unscored.append("gold holds no multi-hop task")
    passed = {label: sum(scored(result, task_id) is True for task_id in multi) for label, result, _ in runs}
    n = {label: sum(scored(result, task_id) is not None for task_id in multi) for label, result, _ in runs}
    lower = [] if passed["ablated"] < passed["full"] else ["the ablation is not worse than the full system"]
    criteria = [
        criterion(
            R2_COMPARABLE,
            "equal build, set, reader, wiring and invoice files; every task with a case in both",
            {
                label: {k: result.get(k) for k in ("run_id", "build_id", "set", "reader", "case_wiring")}
                for label, result, _ in runs
            },
            comparable,
        ),
        criterion(
            R2_BUDGET,
            {"full": "more than 1", "ablated": ONE_SHOT_BUDGET, "rankers": "hybrid for every search that ran"},
            {
                "round_budget": configured,
                "embedder_at_the_health_read": {lab: h.get("retrieval_embedder") for lab, _, h in runs},
                "rankers": rankers,
            },
            budget,
        ),
        criterion(
            R2_ONE_ROUND,
            f"{len(gold)} of {len(gold)}",
            {
                "runs": len(task_of),
                "with_exactly_one_round": sum(1 for rows in counts.values() if sum(rows) == 1),
                "with_more_than_one_loop": {task: rows for task, rows in counts.items() if len(rows) > 1},
            },
            one_round,
        ),
        criterion(R2_MODEL, "every answer from the pinned primary model", models, unpinned),
        criterion(R2_SCORED, {"full": len(multi), "ablated": len(multi)}, n, unscored),
        criterion(
            R2_LOWER,
            "ablated below full on the same tasks",
            {label: {"passed": passed[label], "n": n[label]} for label in passed},
            lower,
        ),
    ]
    report = {
        "schema": SCHEMA_ABLATION,
        "checks": ["T-RAG-02"],
        "full_run_id": full.get("run_id"),
        "ablated_run_id": ablated.get("run_id"),
        "database": identity,
        "full_database": full_identity,
        "tool": tool,
        "full_strict_success": (full.get("scores") or {}).get("strict_success"),
        "ablated_strict_success": (ablated.get("scores") or {}).get("strict_success"),
        "multi_hop": {task: {"full": scored(full, task), "ablated": scored(ablated, task)} for task in multi},
        "ablated_rounds": counts,
        "criteria": criteria,
    }
    return finished(report)


# ---------------------------------------------------------------------------------------------------------
# The database


class Connection:
    """psycopg connections with dict rows as one role; one per use, autocommit."""

    def __init__(self, conninfo: str, role: str) -> None:
        from psycopg.conninfo import conninfo_to_dict, make_conninfo

        parameters = conninfo_to_dict(conninfo)
        if parameters.get("password"):
            raise ValueError("the connection string holds a password; give it in PGPASSWORD or a password file")
        self.conninfo = make_conninfo(conninfo, user=role)
        self._options = "-c default_transaction_read_only=on" if role == "eval_ro" else ""

    @contextlib.contextmanager
    def connect(self, autocommit: bool = True, keepalive: bool = False) -> Iterator[Any]:
        import psycopg
        from psycopg.rows import dict_row

        connection = psycopg.connect(
            self.conninfo, autocommit=True, row_factory=dict_row, connect_timeout=10, options=self._options
        )
        try:
            yield connection
        finally:
            connection.close()

    def rows(self, sql: str, params: Sequence[Any] = ()) -> list[Row]:
        with self.connect() as connection:
            return [dict(row) for row in connection.execute(sql, list(params)).fetchall()]

    def plain_rows(self, sql: str, params: Sequence[Any] = ()) -> list[Row]:
        return [plain(row) for row in self.rows(sql, params)]

    def identity(self) -> Row:
        """Which database answered, and as whom."""
        with self.connect() as connection:
            row = connection.execute("SELECT current_user, current_database() AS database").fetchone()
            return {
                "database": row["database"],
                "current_user": row["current_user"],
                "host": connection.info.host,
                "port": connection.info.port,
                "server_version": connection.info.server_version,
            }


def revision(commit: str | None) -> Row:
    """The commit the check ran on: the given one, or the one Git names, and whether the tree had changes."""

    def git(*arguments: str) -> str | None:
        try:
            done = subprocess.run(
                ["git", "-C", str(ASSIGNMENT), *arguments], capture_output=True, text=True, check=False, timeout=30
            )
        except OSError:
            return None
        return done.stdout.strip() if done.returncode == 0 else None

    head, changed = git("rev-parse", "HEAD"), git("status", "--porcelain", "--", ".")
    return {"commit": commit or head, "head": head, "dirty": None if changed is None else bool(changed)}


def rules_of() -> Row:
    """The rule names of the guardrail events that the analysis reads."""
    from desk.agent.dispatcher import RULE_BUDGET
    from desk.retrieval.loop import RULE_GAP_STOP, RULE_UNCITED_FINAL
    from desk.retrieval.subgraph import RULE_COVERAGE

    return {
        "coverage": RULE_COVERAGE,
        "final": RULE_UNCITED_FINAL,
        "gap_stop": RULE_GAP_STOP,
        "budget": RULE_BUDGET,
    }


_ROUNDS = (
    "SELECT round_id, loop_id, case_id, run_id, plan_version, output_index, round_number, model_call_id, chooser,"
    " action_kind, action, action_allowed, action_result, proposals, verdicts, needs, gaps_after, stop_reason,"
    " created_at FROM cases.retrieval_rounds WHERE case_id = ANY(%s) ORDER BY case_id, created_at, output_index"
)
# The calls of the retrieval node of the run's cases, and every call that a stored answer names.
_CALLS = (
    "SELECT call_id, case_id, occurred_at, payload->>'node' AS node, payload->>'outcome' AS outcome,"
    " payload->'output' AS output, payload->>'provider' AS provider, payload->>'model_requested' AS model_requested,"
    " payload->>'model_reported' AS model_reported, (payload->>'output_tokens')::int AS output_tokens,"
    " left(payload->'input'->>'system', 200) AS system FROM telemetry.model_calls"
    " WHERE (case_id = ANY(%s) AND payload->>'node' = 'retrieval') OR call_id = ANY(%s)"
)
_TOOLS = (
    "SELECT call_id, case_id, occurred_at, payload FROM telemetry.tool_calls WHERE case_id = ANY(%s)"
    " AND payload->>'node' = 'retrieval' ORDER BY occurred_at"
)
_GUARDS = (
    "SELECT event_id, case_id, occurred_at, payload FROM telemetry.guardrail_events WHERE case_id = ANY(%s)"
    " AND payload->>'rule' = ANY(%s) ORDER BY occurred_at"
)
_INJECTIONS = (
    "SELECT event_id, case_id, occurred_at, payload FROM telemetry.trace_events WHERE case_id = ANY(%s)"
    " AND kind = 'injection_point' AND payload->>'node' = 'retrieval' ORDER BY occurred_at"
)
_TAGS = (
    "SELECT case_id, build_id, run_id FROM telemetry.trace_events WHERE case_id = ANY(%s)"
    " AND payload->>'service' = 'desk' UNION SELECT case_id, build_id, run_id FROM telemetry.tool_calls"
    " WHERE case_id = ANY(%s) AND payload->>'service' = 'desk'"
    # Not the A2A frames that desk's tick records on an open vendor round (M7): a tick belongs to no case run.
    " AND NOT (payload->>'tool' LIKE 'a2a.%%' AND run_id IS NOT DISTINCT FROM 'tick-vendor-rounds')"
)
_CITATIONS = (
    "SELECT c.citation_id, c.case_id, c.document_id, c.version_hash, c.section_id, s.section_number, c.quoted_span,"
    " c.verified, c.in_final_decision FROM cases.citations c LEFT JOIN kb.sections s ON s.section_id = c.section_id"
    " WHERE c.case_id = ANY(%s) ORDER BY c.case_id, c.citation_id"
)
_CASES = (
    "SELECT c.case_id, c.status, c.park_reason, c.final_outcome, c.vendor_id, u.file_sha256, u.facts"
    " FROM cases.cases c LEFT JOIN cases.invoice_uploads u ON u.case_id = c.case_id WHERE c.case_id = ANY(%s)"
)
_EXCEPTIONS = "SELECT case_id, exception_code FROM cases.case_exceptions WHERE case_id = ANY(%s)"
_REQUESTS = (
    "SELECT case_id, plan_version, proposed_decision, status, created_at FROM cases.approval_requests"
    " WHERE case_id = ANY(%s)"
)
_DECISIONS = (
    "SELECT r.case_id, r.plan_version, d.outcome FROM approvals.decisions d"
    " JOIN cases.approval_requests r ON r.request_id = d.request_id WHERE r.case_id = ANY(%s)"
)


def grouped_values(rows: Iterable[Row], value: Callable[[Row], Any]) -> dict[str, list[Any]]:
    found: dict[str, list[Any]] = {}
    for row in rows:
        found.setdefault(str(row["case_id"]), []).append(value(row))
    return found


def rows_with_call(rounds: Sequence[Row]) -> list[Row]:
    return [row for row in rounds if row["model_call_id"]]


def corpus_document_ids() -> list[str]:
    """The documents of the M2 corpus of the development world, from its package, not from the database."""
    lines = CORPUS_DOCUMENTS.read_text(encoding="utf-8").splitlines()
    return sorted(str(json.loads(line)["document_id"]) for line in lines if line.strip())


def pinned_model() -> Row:
    """The pinned primary route of ADR 0039, from desk's committed routes file."""
    primary = json.loads(MODEL_ROUTES.read_text(encoding="utf-8"))["primary"]
    return {"provider": primary["provider"], "model": primary["model"]}


def collect_dev_run(conninfo: str, result: Row, partial: bool, snapshots: Path) -> Row:
    """Every row that the analysis of a development run reads, as eval_ro, as plain values."""
    database = Connection(conninfo, "eval_ro")
    cases = [uuid.UUID(str(row["case_id"])) for row in result.get("tasks") or [] if row.get("case_id")]
    rules = rules_of()
    rounds = database.plain_rows(_ROUNDS, [cases])
    call_ids = [uuid.UUID(row["model_call_id"]) for row in rows_with_call(rounds)]
    case_rows = database.plain_rows(_CASES, [cases])
    tags: dict[str, dict[str, set[str]]] = {}
    for row in database.plain_rows(_TAGS, [cases, cases]):
        entry = tags.setdefault(row["case_id"], {"run_ids": set(), "build_ids": set()})
        entry["build_ids"].add(row["build_id"])
        if row["run_id"] is not None:
            entry["run_ids"].add(row["run_id"])
    data: Row = {
        "result": result,
        "partial": partial,
        "gold": all_gold(),
        "rules": rules,
        "pinned": pinned_model(),
        "identity": database.identity(),
        "cases": {row["case_id"]: {k: v for k, v in row.items() if k != "facts"} for row in case_rows},
        "facts": {row["case_id"]: row["facts"] for row in case_rows},
        "case_tags": {case: {name: sorted(ids) for name, ids in entry.items()} for case, entry in tags.items()},
        "requests": grouped_values(database.plain_rows(_REQUESTS, [cases]), lambda row: row),
        "decisions": grouped_values(database.plain_rows(_DECISIONS, [cases]), lambda row: row),
        "exceptions": grouped_values(database.plain_rows(_EXCEPTIONS, [cases]), lambda row: row["exception_code"]),
        "rounds": rounds,
        "calls": database.plain_rows(_CALLS, [cases, call_ids]),
        "tools": database.plain_rows(_TOOLS, [cases]),
        "guards": database.plain_rows(_GUARDS, [cases, list(rules.values())]),
        "injections": database.plain_rows(_INJECTIONS, [cases]),
        "citations": database.plain_rows(_CITATIONS, [cases]),
        "sections": {
            row["section_id"]: row["document_id"]
            for row in database.plain_rows("SELECT section_id, document_id FROM kb.sections")
        },
        "registered": [row["document_id"] for row in database.plain_rows("SELECT document_id FROM kb.registry")],
        "corpus": corpus_document_ids(),
    }
    verify_again(database, data)
    data["queries"] = round_two_queries(database, data)
    data["forced_decoy"] = force_decoy(database, data)
    data["metrics"] = citation_metrics(conninfo, result, snapshots)
    return data


def verify_again(database: Connection, data: Row) -> None:
    """Every citation row verified again by the one verifier against the stored rows: reverified is True or False."""
    from desk.agent.source import PostgresAgentSource
    from desk.retrieval.verify import CitationVerifier
    from desk.state import Citation, CodeText, LedgerCode

    source = PostgresAgentSource(database)  # type: ignore[arg-type]
    verifiers: dict[str, CitationVerifier] = {}
    for row in data["citations"]:
        row["reverified"], row["reverify_failures"] = False, ["it could not be checked"]
        case = data["cases"].get(row["case_id"]) or {}
        facts = data["facts"].get(row["case_id"])
        if not case.get("vendor_id") or not facts or row["section_number"] is None:
            continue
        if row["case_id"] not in verifiers:
            book = source.book(uuid.UUID(case["vendor_id"]), [])
            verifiers[row["case_id"]] = CitationVerifier(source, book.documents, book.sections)
        check = verifiers[row["case_id"]].check(
            Citation(
                document_id=uuid.UUID(row["document_id"]),
                version_hash=row["version_hash"],
                section_id=uuid.UUID(row["section_id"]),
                section_number=LedgerCode(row["section_number"]),
                quoted_span=CodeText(row["quoted_span"]),
                verified=False,
            ),
            datetime.date.fromisoformat(facts["invoice_date"]),
        )
        row["reverified"], row["reverify_failures"] = check.verified, list(check.failures)


def round_two_queries(database: Connection, data: Row) -> dict[str, str]:
    """The text that code writes for the need of every round-2 search, by round id."""
    from desk.retrieval.loop import database_items
    from desk.retrieval.needs import EvidenceNeed, NeedKind
    from desk.retrieval.search import query_text
    from desk.state import InvoiceFacts, LineKind

    items_of = database_items(database)
    queries: dict[str, str] = {}
    for row in data["rounds"]:
        if row["round_number"] != 2 or row["action_kind"] != "search_documents":
            continue
        stored = next((need for need in row["needs"] if need["need_id"] == row["action"].get("need")), None)
        case = data["cases"].get(row["case_id"]) or {}
        facts_json = data["facts"].get(row["case_id"])
        if stored is None or not case.get("vendor_id") or not facts_json:
            continue
        facts = InvoiceFacts.model_validate(facts_json)
        params = stored["params"]
        numbers = tuple(params.get("item_numbers") or ([params["item_number"]] if params.get("item_number") else []))
        need = EvidenceNeed(
            stored["need_id"],
            NeedKind(stored["kind"]),
            facts.invoice_date,
            item_numbers=numbers,
            charge=LineKind(params["charge_kind"]) if params.get("charge_kind") else None,
            topic=params.get("topic"),
        )
        listed = sorted({str(line.item_number) for line in facts.lines if line.item_number is not None})
        queries[row["round_id"]] = query_text(need, items_of(uuid.UUID(case["vendor_id"]), listed))
    return queries


def force_decoy(database: Connection, data: Row) -> Row:
    """A citation of an unregistered M2 corpus section, put through the one verifier: a section that a run read
    when there is one, otherwise the first of a run's vendor. The recorded unit test of the same is named."""
    from desk.agent.source import PostgresAgentSource
    from desk.retrieval.verify import CitationVerifier

    run = DevRun(data, data["rules"], data["gold"])
    source = PostgresAgentSource(database)  # type: ignore[arg-type]
    corpus = {str(value) for value in data["corpus"]}
    reads = {read["task_id"]: read["section_id"] for read in decoy_reads(run)}
    for task_id in [*sorted(reads), *sorted(set(run.case_of) - set(reads))]:
        case = run.case_of[task_id]
        stored, facts = data["cases"].get(case) or {}, data["facts"].get(case)
        if not stored.get("vendor_id") or not facts:
            continue
        book = source.book(uuid.UUID(stored["vendor_id"]), [])
        decoys = [
            section
            for section in book.sections
            if str(section.document_id) in corpus and str(section.document_id) not in run.registered
        ]
        wanted = [section for section in decoys if str(section.section_id) == reads.get(task_id)] or decoys
        if not wanted:
            continue
        verifier = CitationVerifier(source, book.documents, book.sections)
        check = verifier.cite(
            wanted[0].section_id, wanted[0].section_number, datetime.date.fromisoformat(facts["invoice_date"])
        )
        if check is None:
            continue
        return {
            "task_id": task_id,
            "read_in_the_run": task_id in reads,
            "section_id": str(wanted[0].section_id),
            "document_id": str(check.citation.document_id),
            "quoted_span": str(check.citation.quoted_span),
            "verified": check.verified,
            "failures": list(check.failures),
            "failed_properties": list(check.failed_properties),
            "unit_test": FORCED_DECOY_TEST,
        }
    return {}


def citation_metrics(conninfo: str, result: Row, side_file: Path) -> Row:
    """Precision and recall of the run from the snapshots exported as eval_ro, and again by a process of its own
    that is given the side file, its SHA-256 and gold, and no database setting."""
    from evals.harness import citations
    from evals.oracles import export

    run_id, build_id = str(result.get("run_id") or ""), str(result.get("build_id") or "")
    try:
        references = [export.read_task(TASK_DIR / f"{task_id}.json") for task_id in gold_ids()]
        with export.connect(conninfo) as connection:
            data = export.render(export.export_snapshots(connection, references))
        side_file.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        live = citations.score_run(
            citations.read_snapshots(data, digest),
            citations.read_gold(GOLD_DIR),
            run_id=run_id or None,
            build_id=build_id or None,
        )
    except (export.ExportError, citations.ReplayError, OSError) as error:
        return {"error": f"{type(error).__name__}: {error}"}
    return {
        "snapshots_file": side_file.name,
        "snapshots_sha256": digest,
        "live": live,
        "replay": replay_apart(side_file, digest, run_id, build_id),
    }


def replay_apart(side_file: Path, digest: str, run_id: str, build_id: str) -> Row:
    """The offline replay's printed figures, from a process without any database variable."""
    environment = {name: value for name, value in os.environ.items() if not name.startswith(("PG", "A4_"))}
    command = [
        *(sys.executable, "-m", "evals.harness.citations", "--snapshots", str(side_file.resolve())),
        *("--sha256", digest, "--gold-dir", str(GOLD_DIR), "--run-id", run_id, "--build-id", build_id),
    ]
    done = subprocess.run(
        command, cwd=ASSIGNMENT, env=environment, capture_output=True, text=True, check=False, timeout=300
    )
    try:
        printed = json.loads(done.stdout)
    except ValueError:
        return {"error": f"the replay printed no figures (exit {done.returncode})"}
    return printed if isinstance(printed, dict) else {"error": "the replay printed no object"}


def run_ablation(
    conninfo: str, full_conninfo: str, full: Row, ablated: Row, full_health: Row, ablated_health: Row
) -> Row:
    database = Connection(conninfo, "eval_ro")
    full_database = Connection(full_conninfo, "eval_ro")
    full_cases = [uuid.UUID(str(row["case_id"])) for row in full.get("tasks") or [] if row.get("case_id")]
    full_rounds = full_database.plain_rows(_ROUNDS, [full_cases])
    cases = [uuid.UUID(str(row["case_id"])) for row in ablated.get("tasks") or [] if row.get("case_id")]
    rounds = database.plain_rows(_ROUNDS, [cases])
    call_ids = [uuid.UUID(row["model_call_id"]) for row in rows_with_call(rounds)]
    calls = database.plain_rows(_CALLS, [cases, call_ids])
    return analyse_ablation(
        full,
        ablated,
        full_health,
        ablated_health,
        rounds,
        full_rounds,
        calls,
        all_gold(),
        database.identity(),
        full_database.identity(),
        revision(None),
        pinned_model(),
    )


# ---------------------------------------------------------------------------------------------------------
# rule-double and park-drill: the runs


def gold_only(task_gold: Row) -> Callable[[Any, Any], bool]:
    """The double's assignment: a section is assigned to a need only when it is the gold section of a need of that
    kind (and charge, topic and items) of the task."""

    def allowed(need: Any, section: Any) -> bool:
        wanted = {"kind": need.kind.value, "params": need.params()}
        return any(
            (entry["clause"]["document_id"], entry["clause"]["section_number"])
            == (str(section.document_id), section.section_number)
            and same_need_json(entry, wanted)
            for entry in task_gold["evidence_needs"]
        )

    return allowed


class MemoryEvents:
    """Keeps trace events in process memory, as the sink of a run whose trace goes to a side file."""

    def __init__(self) -> None:
        self.events: list[Any] = []

    def append(self, event: Any) -> None:
        self.events.append(event)


def trace_rows(events: Sequence[Any]) -> tuple[list[Row], list[Row], list[Row]]:
    """The events of a run as plain rows: all, the tool calls and the guardrail events, shaped as the tables'."""
    every = [plain(event.model_dump(mode="json")) for event in events]
    tools = [
        {"call_id": event["event_id"], "occurred_at": event["occurred_at"], "payload": event}
        for event in every
        if event["kind"] == "tool_call"
    ]
    guards = [
        {"event_id": event["event_id"], "occurred_at": event["occurred_at"], "payload": event}
        for event in every
        if event["kind"] == "guardrail"
    ]
    return every, tools, guards


@dataclass(frozen=True)
class RuleDoubleWorld:
    """What every run of the rule double reads from desk's database as desk_rw: the agent source, the hybrid search,
    the item lookup and the vendors by code."""

    database: Connection
    source: Any
    search: Any
    items_of: Callable[[Any, Sequence[str]], Any]
    vendors: Mapping[str, Any]
    embedder_label: str


def rule_double_world(conninfo: str) -> RuleDoubleWorld:
    """The database reads of the rule double, opened once for every task of a run."""
    from desk.agent.source import PostgresAgentSource
    from desk.embedding import load_pinned_embedder
    from desk.retrieval.loop import database_items
    from desk.retrieval.search import PostgresSectionSearch

    database = Connection(conninfo, "desk_rw")
    embedder = load_pinned_embedder()
    vendors = {
        row["vendor_code"]: row["vendor_id"] for row in database.rows("SELECT vendor_code, vendor_id FROM erp.vendors")
    }
    return RuleDoubleWorld(
        database=database,
        source=PostgresAgentSource(database),  # type: ignore[arg-type]
        search=PostgresSectionSearch(database, embedder),
        items_of=database_items(database),
        vendors=vendors,
        embedder_label=embedder.label,
    )


def rule_double_task(
    task_id: str, gold: Row, world: RuleDoubleWorld, prefix: str = "m5-rule-double"
) -> tuple[Row, Row]:
    """One task through the retrieval subgraph with the rule double, twice: the full run and the run stopped one round
    before gold's round count. The needs come from open_needs with gold's first exception code and flagged line and
    nothing unstated, and the task's own invoice date is the date of the loop. Returns the task's row for the report
    and the trace events of its two runs. Check T-RAG-07 runs it on the development tasks and DV-2 (deploy/m9_dv.py)
    on the session cases of the development sequences, so both run one procedure."""
    from desk.reading import facts_from_spec
    from desk.retrieval.chooser import RuleChooser
    from desk.retrieval.needs import needs_json, open_needs
    from desk.retrieval.store import MemoryRoundStore
    from desk.retrieval.subgraph import RetrievalInputs, run_loop
    from desk.safety.tool_policy import BudgetMeter, CaseBudget
    from desk.state import ExceptionCode
    from servicekit.redaction import Redactor
    from servicekit.trace import TraceWriter
    from servicekit.trace_schema import ServiceName

    facts = facts_from_spec(gold["invoice"]).facts
    code = ExceptionCode(gold["exceptions"][0]) if gold["exceptions"] else None
    needs = open_needs(code, facts, gold["evidence_needs"][0]["case_line"], (), ())
    vendor = world.vendors[gold["invoice"]["vendor_code"]]
    numbers = sorted({str(line.item_number) for line in facts.lines if line.item_number is not None})
    book = world.source.book(vendor, numbers)
    runs: Row = {}
    kept: list[Row] = []
    for name, stop_early in (("full", None), ("early_stop", int(gold["round_count"]) - 1)):
        sink = MemoryEvents()
        store = MemoryRoundStore()
        outcome = run_loop(
            RetrievalInputs(
                case_id=None,
                run_id=f"{prefix}-{task_id}-{name}",
                plan_version=1,
                step_index=0,
                vendor_id=vendor,
                on=facts.invoice_date,
                needs=needs,
                documents=book.documents,
                sections=book.sections,
                source=world.source,
                search=world.search,
                items=world.items_of(vendor, numbers),
                chooser=RuleChooser(gold_only(gold), stop_early=stop_early),
                trace=TraceWriter(sink, Redactor(), service=ServiceName.DESK, build_id=prefix),
                store=store,
                meter=BudgetMeter(CaseBudget()),
            )
        )
        every, tools, guards = trace_rows(sink.events)
        started = datetime.datetime(2000, 1, 1, tzinfo=datetime.UTC)
        # A row kept in memory has no time of its own; the answers of one loop are in order.
        rows = [
            {**plain(row.as_json()), "created_at": (started + datetime.timedelta(seconds=index)).isoformat()}
            for index, row in enumerate(store.rows)
        ]
        runs[name] = {
            "rows": rows,
            "tools": tools,
            "guards": guards,
            "trace_events": len(every),
            "complete": outcome.complete,
        }
        kept.append({"task_id": task_id, "run": name, "events": every})
    computed = [{k: need[k] for k in ("need_id", "kind", "case_line", "params")} for need in needs_json(needs)]
    task = {
        "task_id": task_id,
        "class": gold["class"],
        "hop_class": gold["hop_class"],
        # The date of the loop's reads (RetrievalInputs.on), which DV-2 checks against the session case's own date.
        "invoice_date": facts.invoice_date.isoformat(),
        "gold_round_count": gold["round_count"],
        "gold_sections": {
            need["need_id"]: [
                str(section.section_id)
                for section in book.sections
                if (str(section.document_id), section.section_number)
                == (need["clause"]["document_id"], need["clause"]["section_number"])
            ]
            for need in gold["evidence_needs"]
        },
        "gold_needs": [
            {k: need[k] for k in ("need_id", "kind", "case_line", "params")} for need in gold["evidence_needs"]
        ],
        "computed_needs": computed,
        "runs": runs,
    }
    return task, {"runs": kept}


def run_rule_double(conninfo: str, commit: str | None, trace_file: Path) -> Row:
    """Every development task through the retrieval subgraph with the rule double, twice (see the module text)."""
    from desk.retrieval.search import PostgresSectionSearch

    world = rule_double_world(conninfo)
    tasks: list[Row] = []
    kept: list[Row] = []
    for task_id, gold in all_gold().items():
        task, events = rule_double_task(task_id, gold, world)
        tasks.append(task)
        kept += events["runs"]
    trace_bytes = (
        json.dumps({"schema": SCHEMA_TRACE, "label": RULE_DOUBLE_LABEL, "runs": kept}, indent=1, sort_keys=True) + "\n"
    ).encode("ascii")
    trace_file.write_bytes(trace_bytes)
    identity = {
        **world.database.identity(),
        **revision(commit),
        "embedder": world.embedder_label,
        "search": PostgresSectionSearch.label,
        "label": RULE_DOUBLE_LABEL,
        "trace_file": trace_file.name,
        "trace_sha256": hashlib.sha256(trace_bytes).hexdigest(),
    }
    return rule_double_report(tasks, identity, gold_ids(), rules_of()["coverage"])


def drill_tasks(gold: Mapping[str, Row]) -> list[str]:
    """The drill's tasks: of each hop class the first task of each exception class, five classes at most."""
    chosen: list[str] = []
    for hop in ("single", "multi"):
        first: dict[str, str] = {}
        for task_id in sorted(gold):
            if gold[task_id]["hop_class"] == hop:
                first.setdefault(gold[task_id]["class"], task_id)
        chosen += [first[name] for name in sorted(first)][:DRILL_PER_HOP]
    return chosen


_DRILL_COUNTS = (
    "SELECT (SELECT count(*) FROM cases.approval_requests WHERE case_id = %s) AS approval_requests,"
    " (SELECT count(*) FROM approvals.decisions WHERE case_id = %s) AS decisions,"
    " (SELECT count(*) FROM cases.citations WHERE case_id = %s) AS citations,"
    " (SELECT count(*) FROM erp.payments WHERE case_id = %s) AS payments"
)


def drill_services(database: Any, trace: Any, gold: Row, search: Any) -> tuple[Any, Row]:
    """The case services of the agent wiring over desk's stores, with the labelled doubles of the planner, the clause
    reader and the chooser; and the doubles' labels."""
    from desk.agent.clause_reader import ClauseReading
    from desk.agent.services import AgentPlanner, agent_services
    from desk.agent.source import PostgresAgentSource
    from desk.agent.terms import ReaderStatements
    from desk.approvals.store import PostgresApprovalStore
    from desk.planning.planner import carrier_steps
    from desk.planning.vocabulary import make_step
    from desk.ports import CaseServices
    from desk.retrieval.chooser import RuleChooser
    from desk.retrieval.loop import IterativeRetrieval, database_items
    from desk.retrieval.store import PostgresRoundStore
    from desk.state import PlanVersion
    from desk.store import CaseStore

    class PlannerDouble(AgentPlanner):
        """TEST DOUBLE planner: the plan that code builds from the same closed values; no model call. It has no
        draft outcome, so the draft node stores its plan as written by code."""

        label = f"{DRILL_LABEL}: planner without a model (the plan built by code)"
        draft_outcome = None  # type: ignore[assignment]

        def draft(self, state: Any) -> Any:
            # The terms first: a mismatch of the order or the receipts would revise the plan before the loop runs.
            actions = sorted(carrier_steps(self._context.plan_input(state)), key=lambda a: a.kind != "fetch_terms")
            return PlanVersion(version=1, steps=tuple(make_step(i, action) for i, action in enumerate(actions)))

    class ReaderDouble:
        """TEST DOUBLE clause reader: states nothing; no model call."""

        label = f"{DRILL_LABEL}: clause reader that states nothing"

        def read(self, facts: Any, found: Any, groups: Any, **keywords: Any) -> ClauseReading:
            return ClauseReading(ReaderStatements(), 0, 0, 0)

    chooser = RuleChooser(
        gold_only(gold),
        stop_early=int(gold["round_count"]) - 1,
        label=f"{DRILL_LABEL}: gold-only rule chooser that stops one round early (no model call)",
    )
    retrieval = IterativeRetrieval(
        search=search,
        store=PostgresRoundStore(database),
        items=database_items(database),
        locate_call=lambda case_id: None,
        chooser_factory=lambda context, state, step: chooser,
    )
    base = CaseServices(trace=trace, approvals=PostgresApprovalStore(database), cases=CaseStore(database))
    services = agent_services(base, PostgresAgentSource(database), trace, None, after_screen=retrieval)
    planner = services.planner
    assert isinstance(planner, AgentPlanner)
    context = planner._context
    services.planner = PlannerDouble(context)
    context.reader = ReaderDouble()  # type: ignore[assignment]
    labels = {"planner": PlannerDouble.label, "clause_reader": ReaderDouble.label, "chooser": chooser.label}
    return services, labels


def run_park_drill(conninfo: str, commit: str | None, only: Sequence[str] | None) -> Row:
    """The drill's cases through desk's intake segment and case graph, and the state they were left in."""
    from psycopg.conninfo import conninfo_to_dict

    from desk.casework import CaseRunner
    from desk.reading import ReadResult, facts_from_spec
    from desk.retrieval.loop import load_embedder
    from desk.retrieval.search import PostgresSectionSearch
    from desk.segments import IntakePorts, IntakeRequest, run_intake
    from desk.store import CaseStore, Ledger, UploadDates
    from servicekit.config import DatabaseSettings
    from servicekit.pg import Database, PostgresTraceSink
    from servicekit.redaction import Redactor
    from servicekit.settings import Secret
    from servicekit.trace import TraceWriter
    from servicekit.trace_schema import ServiceName

    probe = Connection(conninfo, "desk_rw")
    parameters = conninfo_to_dict(probe.conninfo)
    database = Database(
        DatabaseSettings(
            user="desk_rw",
            password=Secret(os.environ.get("PGPASSWORD", "")),
            host=str(parameters.get("host") or os.environ.get("PGHOST", "127.0.0.1")),
            port=int(parameters.get("port") or os.environ.get("PGPORT", "5432")),
            name=str(parameters.get("dbname") or os.environ.get("PGDATABASE", "countersign")),
        )
    )
    trace = TraceWriter(PostgresTraceSink(database), Redactor(), service=ServiceName.DESK, build_id="m5-park-drill")
    search = PostgresSectionSearch(database, load_embedder())
    gold = all_gold()
    run_id = f"m5-park-drill-{uuid.uuid4().hex[:12]}"
    doubles: Row = {}

    class InvoiceDouble:
        """TEST DOUBLE invoice reader: the gold invoice's closed facts; the drill's file is no invoice."""

        label = f"{DRILL_LABEL}: invoice reader that answers the gold invoice's facts"

        def __init__(self, spec: Row) -> None:
            self._spec = spec

        def read(self, pdf: bytes, *, case_id: Any = None, run_id: str | None = None) -> ReadResult:
            return ReadResult(facts_from_spec(self._spec).facts)

    cases: list[Row] = []
    for task_id in list(only) if only else drill_tasks(gold):
        task = json.loads((TASK_DIR / f"{task_id}.json").read_text(encoding="utf-8"))
        services, labels = drill_services(database, trace, gold[task_id], search)
        doubles = {**labels, "invoice_reader": InvoiceDouble.label}
        dates = {name: datetime.date.fromisoformat(value) for name, value in task["upload"].items() if value}
        request = IntakeRequest(
            data=f"%PDF-1.4 {DRILL_LABEL}, task {task_id}, {uuid.uuid4()}; not an invoice\n".encode("ascii"),
            pages=1,
            clerk_instruction=f"{DRILL_LABEL}. This case is a labelled test double and pays nothing.",
            clerk="m5-park-drill (test double)",
            dates=UploadDates(
                case_date=dates.get("case_date"),
                invoice_received_date=dates.get("invoice_received_date"),
                scheduled_payment_run_date=dates.get("scheduled_payment_run_date"),
            ),
            run_id=run_id,
        )
        ports = IntakePorts(CaseStore(database), Ledger(database), InvoiceDouble(gold[task_id]["invoice"]))
        answer = run_intake(request, ports, CaseRunner(database, _given(services)), trace, database)
        cases.append(drill_case(probe, task_id, answer, gold[task_id]["hop_class"]))
    identity = {**probe.identity(), **revision(commit), "run_id": run_id, "doubles": doubles}
    return park_drill_report(cases, identity, gold, rules_of())


def _given(services: Any) -> Callable[[], Any]:
    return lambda: services


def drill_case(database: Connection, task_id: str, answer: Row, hop_class: str) -> Row:
    """What the database holds of a drill case after its segment."""
    case_id = uuid.UUID(str(answer["case_id"]))
    stored = database.plain_rows("SELECT status, park_reason FROM cases.cases WHERE case_id = %s", [case_id])
    counts = database.plain_rows(_DRILL_COUNTS, [case_id] * len(NO_ROWS))[0]
    rules = rules_of()
    return {
        "task_id": task_id,
        "hop_class": hop_class,
        "case_id": str(case_id),
        "segment": answer,
        "status": stored[0]["status"] if stored else None,
        "park_reason": stored[0]["park_reason"] if stored else None,
        "counts": counts,
        "rounds": database.plain_rows(_ROUNDS, [[case_id]]),
        "guards": database.plain_rows(_GUARDS, [[case_id], list(rules.values())]),
    }


# ---------------------------------------------------------------------------------------------------------
# The command


def failed_report(command: str, error: BaseException) -> Row:
    """The report of a check that did not run to its end."""
    problem = f"{type(error).__name__}: {str(error)[:300]}"
    return finished(
        {
            "schema": f"a4-m5-{command}/error",
            "criteria": [criterion("the check ran to its end", "a verdict", "an error", [problem])],
        }
    )


def _json(path: Path) -> Row:
    loaded: Row = json.loads(path.read_text(encoding="utf-8"))
    return loaded


def run_command(arguments: argparse.Namespace) -> Row:
    out: Path = arguments.out
    if arguments.command == "rule-double":
        return run_rule_double(arguments.conninfo, arguments.commit, arguments.trace or out.with_suffix(".trace.json"))
    if arguments.command == "park-drill":
        return run_park_drill(arguments.conninfo, arguments.commit, arguments.task)
    if arguments.command == "dev-run":
        side_file = arguments.snapshots or out.with_suffix(".snapshots.json")
        data = collect_dev_run(arguments.conninfo, _json(arguments.result), arguments.partial, side_file)
        return analyse_dev_run(data)
    return run_ablation(
        arguments.conninfo,
        arguments.full_conninfo,
        _json(arguments.full),
        _json(arguments.ablated),
        _json(arguments.full_health),
        _json(arguments.ablated_health),
    )


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(
        prog="python3 -m deploy.m5_checks", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = top.add_subparsers(dest="command", required=True)
    for name in ("rule-double", "park-drill", "dev-run", "ablation"):
        command = commands.add_parser(name)
        command.add_argument("--conninfo", required=True, help="a libpq string or URL without a password")
        command.add_argument("--out", required=True, type=Path, help="the report")
        if name in ("rule-double", "park-drill"):
            command.add_argument("--commit", help="the commit under test (default: what Git names)")
        if name == "rule-double":
            command.add_argument("--trace", type=Path, help="the side file of the trace events")
        if name == "park-drill":
            command.add_argument("--task", action="append", help="a development task; repeatable")
        if name == "dev-run":
            command.add_argument("--result", required=True, type=Path, help="the harness result file")
            command.add_argument("--snapshots", type=Path, help="the side file of the exported snapshots")
            command.add_argument("--partial", action="store_true", help="a tuning subset; never passes")
        if name == "ablation":
            command.add_argument("--full-conninfo", required=True, help="the full run's database, as eval_ro")
            for option in ("--full", "--ablated", "--full-health", "--ablated-health"):
                command.add_argument(option, required=True, type=Path)
    return top


def main(argv: Sequence[str] | None = None) -> int:
    arguments = parser().parse_args(argv)
    try:
        report = run_command(arguments)
    except Exception as error:  # the report is written in every case, and an error is a failure
        traceback.print_exc()
        report = failed_report(arguments.command, error)
    report = {"date_utc": utc_now(), **report}
    text = json.dumps(plain(report), indent=2, sort_keys=True, ensure_ascii=True) + "\n"
    arguments.out.write_text(text, encoding="ascii")
    for item in report["criteria"]:
        print(f"{'pass' if item['passed'] else 'FAIL'}  {item['name']}")
        for problem in item["problems"][:5]:
            print(f"        {problem}")
    print("passed" if report["passed"] else "not passed")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
