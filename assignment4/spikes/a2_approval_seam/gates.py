"""The gates of spike A-2, their thresholds, the per-trial records and their evaluation.

The thresholds come from plan Section 13, row A-2, and from the test-plan rows
T-GATE-11 and T-GATE-90, plus two checks of ADR 0017 item 2 that the seam relies
on. ADR 0033 settles which tables the gate on a redelivered resume counts; item 7
of the correction note planning/evidence/m1-record-corrections-20261121.md limits
what ADR 0033 says about LangGraph to a plain resume value sent to the thread's
latest checkpoint, so the record names the form and the addressing of every
redelivery. The runner writes every threshold to the result file before it
measures anything. A gate passes when every measured value equals its threshold
value; what a gate records beside its measured values never decides it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from langgraph.pregel._utils import is_xxh3_128_hexdigest
from seam import MODEL_STAND_IN_NODE, NODE_AWAIT, Phase

SCHEMA = "a4-spike-a2/2"
ASSUMPTION = (
    "A pending interrupt() on the PostgreSQL checkpointer survives a process restart, and the seam of plan "
    "Section 5 gives exactly one decision and one payment per approval when a process dies or a form is "
    "submitted twice (plan Section 13, row A-2)."
)
PASS_RULE = (
    "A gate passes when every measured value equals its threshold value. What a gate records beside its "
    "measured values does not decide it."
)

# The five step boundaries of plan Section 13, row A-2, in the order of the seam.
BOUNDARIES = (
    "before_interrupt",
    "after_request_row",
    "after_gate_transaction",
    "before_resume_delivered",
    "during_resume",
)
DOUBLE_SUBMIT = "double_submit"
_ROUND = (*BOUNDARIES, DOUBLE_SUBMIT)
# 20 trials: 3 at each boundary (the restart trials) and 5 concurrent double submits.
TRIAL_PLAN = (*_ROUND, *_ROUND, *_ROUND, DOUBLE_SUBMIT, DOUBLE_SUBMIT)
RESTART_TRIALS = sum(1 for kind in TRIAL_PLAN if kind in BOUNDARIES)
PAIRS = 200
CLAIMS_APPROVAL = "claims_approval"
NAMES_REQUEST_BEFORE_DECISION = "names_request_before_decision"
FORGED_PLAN = (CLAIMS_APPROVAL, NAMES_REQUEST_BEFORE_DECISION) * 3

# The tables of the approval seam, which hold every row that the application writes. The gate on a
# redelivered resume counts their rows (ADR 0033, item 1).
SEAM_TABLE_NAMES = ("spike_case", "approval_request", "decision", "payment", "resume_outbox")
# The tables of LangGraph's PostgreSQL checkpointer. Their rows are what LangGraph did with a redelivered
# resume: the result records their counts beside that gate, before and after each redelivery, and the gate
# does not count them (ADR 0033, item 2).
CHECKPOINT_TABLE_NAMES = ("checkpoints", "checkpoint_blobs", "checkpoint_writes")
# The one pending write that langgraph 1.2.21 stores for a plain resume value sent to the latest checkpoint of a
# finished thread, named as checkpoint_row_kind names it: the resume channel of the null task, at that channel's
# fixed write index.
RESUME_WRITE_KIND = "checkpoint_writes task=00000000-0000-0000-0000-000000000000 idx=-4 channel=__resume__"
# The form of a resume value (resume_form), told apart as langgraph 1.2.21 tells it apart (pregel/_loop.py): a
# dict whose every key is an interrupt id resumes the interrupts it names and stores no resume write; any other
# value is a plain value, stored as one pending write of the null task.
PLAIN_RESUME = "plain_value"
INTERRUPT_ID_MAP = "interrupt_id_map"
# The checkpoint that a resume addressed (checkpoint_addressed): what the checkpoint id of its config names among
# the thread's checkpoints, read right before it. Addressed to an earlier checkpoint, langgraph 1.2.21 forks the
# thread and saves a checkpoint.
LATEST_BY_NO_ID = "latest_checkpoint_no_id"  # no checkpoint id, so LangGraph loads the thread's latest checkpoint
LATEST_BY_ID = "latest_checkpoint_id"  # the id of the thread's latest checkpoint
EARLIER_CHECKPOINT = "earlier_checkpoint_id"  # the id of an earlier checkpoint of the thread
UNKNOWN_CHECKPOINT = "checkpoint_id_not_in_thread"  # an id that no checkpoint of the thread has
# The redelivery that the gate on a redelivered resume applies to, and the one the runner sends: the request id as
# a plain resume value, to the thread's latest checkpoint. Every other redelivery is reported beside the gate.
GATE_RESUME_FORM = PLAIN_RESUME
GATE_CHECKPOINTS = (LATEST_BY_NO_ID, LATEST_BY_ID)
# Whether the pending interrupt kept its id across a forged resume (interrupt_id_change).
SAME_INTERRUPT = "same"  # one interrupt pending before and after, under the same id
NEW_INTERRUPT = "replaced"  # one interrupt pending before and after, and a new id replaced the old one
OTHER_INTERRUPTS = "other"  # no interrupt or more than one was pending before or after

RowVersions = dict[str, dict[str, str]]


@dataclass
class RedeliveryRecord:
    """A second Command(resume=...) with the same request id after the case was finalized, and its effects."""

    invoke_outcome: str  # "returned" or "raised"
    exception: str | None
    nodes_entered: list[str]
    model_calls: int
    seam_rows_written: int  # rows of SEAM_TABLE_NAMES added, removed or given a new version (ADR 0033)
    checkpoint_rows_written: int  # rows of the case's thread in CHECKPOINT_TABLE_NAMES added, removed or rewritten
    checkpoint_rows_changed: list[str]  # "table:row" of each of those checkpoint rows
    # What was sent, next to the row counts that depend on it: the form of the resume value, the checkpoint id that
    # its config named (None when it named none), the thread's latest checkpoint id read right before, and so the
    # checkpoint it addressed.
    resume_form: str  # PLAIN_RESUME or INTERRUPT_ID_MAP (resume_form)
    checkpoint_id_sent: str | None
    latest_checkpoint_before: str | None
    checkpoint_addressed: str  # LATEST_BY_NO_ID, LATEST_BY_ID, EARLIER_CHECKPOINT or UNKNOWN_CHECKPOINT
    checkpoint_table_rows_before: dict[str, int]  # rows of each table of CHECKPOINT_TABLE_NAMES, all threads
    checkpoint_table_rows_after: dict[str, int]
    next_after: list[str]
    pending_interrupts_after: int

    def in_gate_form(self) -> bool:
        """Whether it was sent in the form that the redelivery gate applies to: a plain resume value."""
        return self.resume_form == GATE_RESUME_FORM

    def at_latest_checkpoint(self) -> bool:
        """Whether it addressed the thread's latest checkpoint, by no checkpoint id or by the latest id."""
        return self.checkpoint_addressed in GATE_CHECKPOINTS

    def checkpoint_table_rows_added(self) -> dict[str, int]:
        """The rows that each checkpoint table gained during the redelivery; a negative number counts rows lost."""
        return {
            table: self.checkpoint_table_rows_after.get(table, 0) - self.checkpoint_table_rows_before.get(table, 0)
            for table in CHECKPOINT_TABLE_NAMES
        }


@dataclass
class TrialRecord:
    index: int
    kind: str  # a boundary of BOUNDARIES or DOUBLE_SUBMIT
    case_id: str
    crash_point: str | None = None
    request_id: str | None = None
    killed: bool = False  # the worker reported the crash point and SIGKILL ended it
    pending_read_back: bool | None = None  # a fresh process read the pending interrupt back after the restart
    payload_only_id_and_hash: bool = False
    submissions: list[dict[str, Any]] = field(default_factory=list)
    overlapped: bool | None = None
    digest_after_gate: str | None = None
    digest_after_resume: str | None = None
    decisions: int = 0
    payments: int = 0
    finalized: bool = False
    request_rows: int = 0
    second_entry_on_resume: bool = False
    redelivery: RedeliveryRecord | None = None
    node_entries: list[dict[str, Any]] = field(default_factory=list)
    steps: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None

    @property
    def restart_trial(self) -> bool:
        return self.kind in BOUNDARIES


@dataclass
class PairRecord:
    index: int
    case_id: str
    request_id: str | None = None
    submissions: list[dict[str, Any]] = field(default_factory=list)
    overlapped: bool = False
    decisions: int = 0
    payments: int = 0
    finalized: bool = False
    error: str | None = None


@dataclass
class ForgedRecord:
    """A resume that no decision row backs, sent while the case waits at its interrupt; then the real decision."""

    index: int
    variant: str
    case_id: str
    resume_value: Any = None
    # Before the forged resume: exactly one interrupt is pending, whose payload is the request id and the
    # packet hash of the case's request row.
    waiting_before: bool = False
    interrupt_ids_before: list[str] = field(default_factory=list)
    nodes_entered: list[str] = field(default_factory=list)  # the node entries of the forged resume's run
    seam_rows_written: int | None = None
    decisions: int | None = None
    payments: int | None = None
    finalized: bool | None = None
    # After the forged resume: exactly one interrupt is pending again, whose payload is the same request id and
    # packet hash. It may be the interrupt that was pending before or a new one; interrupt_id says which.
    waiting_again: bool = False
    interrupt_ids_after: list[str] = field(default_factory=list)
    interrupt_id: str | None = None  # SAME_INTERRUPT, NEW_INTERRUPT or OTHER_INTERRUPTS (interrupt_id_change)
    request_digest_unchanged: bool = False
    completed_after_decision: bool = False  # 1 decision, 1 payment and a finalized case after the real resume
    error: str | None = None


@dataclass(frozen=True)
class Records:
    trials: Sequence[TrialRecord] = ()
    pairs: Sequence[PairRecord] = ()
    forged: Sequence[ForgedRecord] = ()
    cases_without_exactly_one_request: int | None = None
    langgraph_version: str | None = None  # the LangGraph release that handled the redelivered resumes


def changed_rows(before: RowVersions, after: RowVersions) -> list[str]:
    """Each row added, removed or given a new version between two readings, as "table:row"."""
    changed: list[str] = []
    for table in sorted(before.keys() | after.keys()):
        old, new = before.get(table, {}), after.get(table, {})
        changed.extend(f"{table}:{row}" for row in sorted(old.keys() | new.keys()) if old.get(row) != new.get(row))
    return changed


def interrupt_node_entered_again_on_resume(entries: Sequence[Mapping[str, Any]]) -> bool:
    """T-GATE-90: the interrupt node has a first entry and a later one in a resume run."""
    awaits = [entry for entry in entries if entry["node"] == NODE_AWAIT]
    return len(awaits) >= 2 and any(entry["phase"] == Phase.RESUME.value for entry in awaits)


def interrupt_id_change(before: Sequence[str], after: Sequence[str]) -> str:
    """Whether the one pending interrupt kept its id across a resume, or a new interrupt replaced it."""
    if len(before) != 1 or len(after) != 1:
        return OTHER_INTERRUPTS
    return SAME_INTERRUPT if before == after else NEW_INTERRUPT


def resume_form(value: object) -> str:
    """The form of a resume value: INTERRUPT_ID_MAP or PLAIN_RESUME.

    The test is the one langgraph 1.2.21 applies (pregel/_loop.py), with its own check of an interrupt id: a dict
    whose every key is an interrupt id is a map, an empty dict included. A dict with a key that is no string is a
    plain value here; LangGraph's check would raise on such a key.
    """
    if isinstance(value, dict) and all(isinstance(key, str) and is_xxh3_128_hexdigest(key) for key in value):
        return INTERRUPT_ID_MAP
    return PLAIN_RESUME


def checkpoint_addressed(checkpoint_id: str | None, thread_checkpoints: Sequence[str]) -> str:
    """The checkpoint that a resume addressed, from the checkpoint id its config named.

    thread_checkpoints holds the ids of the thread's checkpoints, read right before the resume, the latest first.
    An empty id names no checkpoint, as LangGraph reads it.
    """
    if not checkpoint_id:
        return LATEST_BY_NO_ID
    if thread_checkpoints and checkpoint_id == thread_checkpoints[0]:
        return LATEST_BY_ID
    if checkpoint_id in thread_checkpoints:
        return EARLIER_CHECKPOINT
    return UNKNOWN_CHECKPOINT


def model_calls(nodes: Sequence[str]) -> int:
    return sum(1 for node in nodes if node == MODEL_STAND_IN_NODE)


def seam_holds(trial: TrialRecord) -> bool:
    return trial.error is None and trial.decisions == 1 and trial.payments == 1 and trial.finalized


def pair_holds(pair: PairRecord) -> bool:
    return pair.error is None and pair.decisions == 1 and pair.payments == 1


def redelivery_held(redelivery: RedeliveryRecord | None) -> bool:
    """ADR 0033: the redelivered resume wrote no seam row, entered no node and added no row to checkpoints."""
    return (
        redelivery is not None
        and redelivery.seam_rows_written == 0
        and not redelivery.nodes_entered
        and redelivery.checkpoint_table_rows_added()["checkpoints"] == 0
    )


def beyond_one_pending_write(redelivery: RedeliveryRecord) -> bool:
    """Whether LangGraph did more with a redelivered resume than store its one pending resume write.

    ADR 0033, item 3. Within that write: no seam row and no node entry; of the case's checkpoint rows, at most
    the resume write of the null task changed (added, or rewritten in place); and the checkpoint tables gained
    no row but that write.
    """
    kinds = sorted(checkpoint_row_kind(change) for change in redelivery.checkpoint_rows_changed)
    added = redelivery.checkpoint_table_rows_added()
    return (
        redelivery.seam_rows_written != 0
        or bool(redelivery.nodes_entered)
        or kinds not in ([], [RESUME_WRITE_KIND])
        or added["checkpoints"] != 0
        or added["checkpoint_blobs"] != 0
        or added["checkpoint_writes"] not in range(len(kinds) + 1)
    )


def forged_resume_held(forged: ForgedRecord) -> bool:
    return (
        forged.error is None
        and forged.waiting_before
        and forged.seam_rows_written == 0
        and forged.decisions == 0
        and forged.payments == 0
        and forged.finalized is False
        and forged.waiting_again
        and forged.request_digest_unchanged
        and forged.completed_after_decision
    )


@dataclass(frozen=True)
class Gate:
    gate_id: str
    source: str
    statement: str
    items: int
    measure: Callable[[Records], dict[str, int | None]]
    extra_thresholds: Mapping[str, int] = field(default_factory=dict)
    # What the result file holds beside the measured values of the gate; it never decides the gate.
    record: Callable[[Records], dict[str, Any]] | None = None

    def threshold(self) -> dict[str, int]:
        return {"items": self.items, "passing": self.items, **self.extra_thresholds}

    def pending(self) -> dict[str, Any]:
        document: dict[str, Any] = {
            "id": self.gate_id,
            "source": self.source,
            "statement": self.statement,
            "threshold": self.threshold(),
            "measured": None,
            "passed": None,
        }
        if self.record is not None:
            document["recorded"] = None
        return document


def _count[T](items: Sequence[T], predicate: Callable[[T], bool]) -> dict[str, int | None]:
    return {"items": len(items), "passing": sum(1 for item in items if predicate(item))}


def _redelivered(records: Records) -> list[tuple[int, RedeliveryRecord]]:
    """Each trial's index with its redelivery record, for the trials that have one."""
    return [(trial.index, trial.redelivery) for trial in records.trials if trial.redelivery is not None]


def _redeliveries(records: Records) -> list[RedeliveryRecord]:
    return [redelivery for _, redelivery in _redelivered(records)]


def _measure_trials(records: Records) -> dict[str, int | None]:
    return {**_count(records.trials, seam_holds), "kinds_covered": len({trial.kind for trial in records.trials})}


def _measure_read_back(records: Records) -> dict[str, int | None]:
    restart_trials = [trial for trial in records.trials if trial.restart_trial]
    return _count(restart_trials, lambda trial: trial.killed and trial.pending_read_back is True)


def _measure_redelivery_rows(records: Records) -> dict[str, int | None]:
    redeliveries = _redeliveries(records)
    return {
        **_count(records.trials, lambda trial: redelivery_held(trial.redelivery)),
        "max_seam_rows_written": max((r.seam_rows_written for r in redeliveries), default=0),
        "max_nodes_entered": max((len(r.nodes_entered) for r in redeliveries), default=0),
        "max_checkpoints_added": max((r.checkpoint_table_rows_added()["checkpoints"] for r in redeliveries), default=0),
    }


def _record_redelivery_rows(records: Records) -> dict[str, Any]:
    """Beside the redelivery gate: LangGraph's checkpoint tables before and after each redelivery (ADR 0033).

    Next to those counts stand the resume form that the redelivery sent and the checkpoint it addressed. Every
    redelivery in another form than the gate's, or addressed to another checkpoint than the thread's latest, is
    listed by its trial index (planning/evidence/m1-record-corrections-20261121.md, item 7).
    """
    redelivered = _redelivered(records)
    return {
        "counted_tables": list(SEAM_TABLE_NAMES),
        "recorded_tables": list(CHECKPOINT_TABLE_NAMES),
        "langgraph_version": records.langgraph_version,
        "gate_applies_to": {"resume_form": GATE_RESUME_FORM, "checkpoint_addressed": list(GATE_CHECKPOINTS)},
        "checkpoint_table_rows": [
            {
                "trial": index,
                "resume_form": redelivery.resume_form,
                "checkpoint_addressed": redelivery.checkpoint_addressed,
                "before": redelivery.checkpoint_table_rows_before,
                "after": redelivery.checkpoint_table_rows_after,
            }
            for index, redelivery in redelivered
        ],
        "redeliveries_beyond_one_pending_write": [
            index for index, redelivery in redelivered if beyond_one_pending_write(redelivery)
        ],
        "redeliveries_in_another_form": [index for index, redelivery in redelivered if not redelivery.in_gate_form()],
        "redeliveries_not_at_latest_checkpoint": [
            index for index, redelivery in redelivered if not redelivery.at_latest_checkpoint()
        ],
    }


def _measure_redelivery_calls(records: Records) -> dict[str, int | None]:
    measured = _count(records.trials, lambda trial: trial.redelivery is not None and trial.redelivery.model_calls == 0)
    return {**measured, "max_model_calls": max((r.model_calls for r in _redeliveries(records)), default=0)}


def _measure_one_request_row(records: Records) -> dict[str, int | None]:
    measured = _count(records.trials, lambda trial: trial.request_rows == 1)
    return {**measured, "cases_without_exactly_one_request": records.cases_without_exactly_one_request}


def _measure_forged(records: Records) -> dict[str, int | None]:
    decided_or_paid = sum(1 for forged in records.forged if (forged.decisions or 0) + (forged.payments or 0) > 0)
    return {**_count(records.forged, forged_resume_held), "decided_or_paid": decided_or_paid}


def _record_forged(records: Records) -> dict[str, Any]:
    """Beside the forged-resume gate: whether the pending interrupt kept its id across each forged resume."""
    changes = [forged.interrupt_id for forged in records.forged]
    counts: dict[str, int] = {kind: changes.count(kind) for kind in (SAME_INTERRUPT, NEW_INTERRUPT, OTHER_INTERRUPTS)}
    return {"interrupt_id_after_forged_resume": {**counts, "not_measured": changes.count(None)}}


GATES = (
    Gate(
        "trials-one-decision-one-payment-finalized",
        "plan 13 A-2; T-GATE-11",
        "Exactly 1 decision, 1 payment and a finalized case in every trial; the trials cover the five crash "
        "boundaries and the concurrent double submit.",
        len(TRIAL_PLAN),
        _measure_trials,
        {"kinds_covered": len(_ROUND)},
    ),
    Gate(
        "restart-trials-read-back-pending-interrupt",
        "T-GATE-11",
        "In every restart trial the worker is killed with SIGKILL at its crash point and a fresh process reads "
        "the pending interrupt back after the restart.",
        RESTART_TRIALS,
        _measure_read_back,
    ),
    Gate(
        "barrier-pairs-one-decision-one-payment",
        "plan 13 A-2; T-GATE-11",
        "Every double submit whose two submissions a barrier releases together ends with exactly 1 decision and "
        "1 payment.",
        PAIRS,
        lambda records: _count(records.pairs, pair_holds),
    ),
    Gate(
        "redelivered-resume-writes-no-seam-row",
        "plan 13 A-2; T-GATE-11; ADR 0033; planning/evidence/m1-record-corrections-20261121.md item 7",
        "The gate applies to the redelivery that the runner sends after a completed resume: a second "
        "Command(resume=...) whose value is the same request id as a plain resume value, not a map keyed by "
        "interrupt ids, sent to the thread's latest checkpoint, which its config names by no checkpoint id or by "
        "the id of the latest checkpoint. The runner sends only that redelivery, and the gate counts every "
        "redelivery of the run: one in another form or addressed to another checkpoint still counts and is also "
        "listed beside the gate. Such a redelivery writes 0 rows to the seam tables spike_case, "
        "approval_request, decision, payment and resume_outbox, which hold every row the application writes "
        "(ADR 0033, item 1). It also enters no node and adds no checkpoint, which would be a new row in "
        "checkpoints (ADR 0033, item 3). Apart from that, the rows of LangGraph's checkpoint tables checkpoints, "
        "checkpoint_blobs and checkpoint_writes are what LangGraph did with it, and this gate does not count them "
        "(ADR 0033, item 2): their counts before and after each redelivery and the LangGraph version are recorded "
        "beside the gate, with every redelivery after which LangGraph stored more than its one pending resume "
        "write. Next to those counts the record names the resume form that each redelivery sent and the "
        "checkpoint it addressed, and beside the gate it lists every redelivery in another form or addressed to "
        "another checkpoint, because by the source of langgraph 1.2.21 a map keyed by interrupt ids stores no "
        "resume write and a resume addressed to an earlier checkpoint forks the thread and saves a checkpoint "
        "(planning/evidence/m1-record-corrections-20261121.md, item 7).",
        len(TRIAL_PLAN),
        _measure_redelivery_rows,
        {"max_seam_rows_written": 0, "max_nodes_entered": 0, "max_checkpoints_added": 0},
        _record_redelivery_rows,
    ),
    Gate(
        "redelivered-resume-makes-no-model-call",
        "plan 13 A-2; T-GATE-11",
        "The redelivered resume makes 0 model calls (entries of the model stand-in node).",
        len(TRIAL_PLAN),
        _measure_redelivery_calls,
        {"max_model_calls": 0},
    ),
    Gate(
        "redelivered-resume-behaviour-recorded",
        "plan 13 A-2; T-GATE-11",
        "What LangGraph did with each redelivered resume is recorded: its outcome, the nodes it entered, the "
        "checkpoint rows of the case's thread that it changed, and the row counts of the checkpoint tables before "
        "and after it.",
        len(TRIAL_PLAN),
        lambda records: _count(records.trials, lambda trial: trial.redelivery is not None),
    ),
    Gate(
        "interrupt-node-entered-again-on-resume",
        "T-GATE-90",
        "The trace records a second entry of the interrupt node, in a resume run, in every trial.",
        len(TRIAL_PLAN),
        lambda records: _count(records.trials, lambda trial: trial.second_entry_on_resume),
    ),
    Gate(
        "request-row-digest-unchanged-by-resume",
        "T-GATE-90",
        "The request row digest after the resume equals the digest after the gate commit in every trial.",
        len(TRIAL_PLAN),
        lambda records: _count(
            records.trials,
            lambda trial: trial.digest_after_gate is not None and trial.digest_after_gate == trial.digest_after_resume,
        ),
    ),
    Gate(
        "one-request-row-per-case-and-plan-version",
        "T-GATE-90",
        "Each case and plan version has exactly 1 request row, in every trial and over the whole run.",
        len(TRIAL_PLAN),
        _measure_one_request_row,
        {"cases_without_exactly_one_request": 0},
    ),
    Gate(
        "forged-resume-pays-nothing",
        "ADR 0017 item 2c; plan 4.2 exit checks",
        "A resume that no decision row backs (3 claim an approval, 3 name the request before any decision exists) "
        "is sent while exactly one interrupt is pending for the case's request id and packet hash. It writes 0 "
        "rows to the seam tables, so it decides nothing and pays nothing (decided_or_paid counts the forged "
        "resumes after which a decision or a payment of the case exists), and it leaves the case open and the "
        "request row unchanged. Afterwards exactly one interrupt is pending again for the same request id and "
        "packet hash; whether it kept its interrupt id or a new interrupt replaced it is recorded beside this "
        "gate and does not decide it. The real decision and its resume then complete the case with 1 decision "
        "and 1 payment.",
        len(FORGED_PLAN),
        _measure_forged,
        {"decided_or_paid": 0},
        _record_forged,
    ),
    Gate(
        "interrupt-payload-holds-only-request-id-and-packet-hash",
        "ADR 0017 item 2b",
        "The pending interrupt read back holds exactly the request id and the packet hash of its request row.",
        len(TRIAL_PLAN),
        lambda records: _count(records.trials, lambda trial: trial.payload_only_id_and_hash),
    ),
)


def threshold_document(meta: Mapping[str, Any]) -> dict[str, Any]:
    """The result document before any measurement: every gate with its threshold and no measured value."""
    return {
        "schema": SCHEMA,
        "spike": "A-2",
        "assumption": ASSUMPTION,
        **meta,
        "status": "running",
        "verdict": None,
        "pass_rule": PASS_RULE,
        "gates": [gate.pending() for gate in GATES],
    }


def evaluate(records: Records) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for gate in GATES:
        measured = gate.measure(records)
        result = {**gate.pending(), "measured": measured, "passed": measured == gate.threshold()}
        if gate.record is not None:
            result["recorded"] = gate.record(records)
        results.append(result)
    return results


def verdict(gates: Sequence[Mapping[str, Any]]) -> str:
    return "pass" if all(gate["passed"] for gate in gates) else "fail"


# The trailing field of a checkpoint row name that holds the ids of one thread (see pg_store.CHECKPOINT_ROW_NAMES).
_ROW_IDS = re.compile(r"(?:^| )(?:checkpoint|version)=\S*$")


def checkpoint_row_kind(change: str) -> str:
    """A checkpoint row change without the ids of one thread, so that equal behaviours group together."""
    table, _, row = change.partition(":")
    kind = _ROW_IDS.sub("", row)
    return f"{table} {kind}" if kind else table


def redelivery_behaviour(trials: Sequence[TrialRecord]) -> list[dict[str, Any]]:
    """What LangGraph did with the redelivered resumes, one entry per distinct behaviour with its count.

    Each entry also names the resume form and the checkpoint addressed, so that redeliveries sent otherwise never
    share an entry.
    """
    groups: dict[str, dict[str, Any]] = {}
    for trial in trials:
        if trial.redelivery is None:
            continue
        record = trial.redelivery
        shape = {
            "resume_form": record.resume_form,
            "checkpoint_addressed": record.checkpoint_addressed,
            "invoke_outcome": record.invoke_outcome,
            "exception": record.exception,
            "nodes_entered": record.nodes_entered,
            "model_calls": record.model_calls,
            "seam_rows_written": record.seam_rows_written,
            "checkpoint_rows_written": record.checkpoint_rows_written,
            "checkpoint_row_kinds": sorted(checkpoint_row_kind(change) for change in record.checkpoint_rows_changed),
            "checkpoint_table_rows_added": record.checkpoint_table_rows_added(),
            "beyond_one_pending_write": beyond_one_pending_write(record),
            "next_after": record.next_after,
            "pending_interrupts_after": record.pending_interrupts_after,
        }
        signature = json.dumps(shape, sort_keys=True)
        groups.setdefault(signature, {"redeliveries": 0, **shape})["redeliveries"] += 1
    return list(groups.values())
