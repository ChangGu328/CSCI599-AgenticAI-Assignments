"""Shared types, readers and rules of the six strict-success oracles.

Check served: T-EVAL-05 and the strict-success rule of ADR 0008, item 3
(decision, payable to the cent, exceptions, route, clauses and ledger rows all
equal gold). An oracle is a pure function ``(gold, snapshot) -> Verdict`` that
compares one field of a gold file (schema ``a4-gold/1``, M2 build contract
Section 6.3) with the state snapshot of the task's final database state
(schema ``a4-snapshot/1``, contract Sections 6.5 and 8).

What every oracle shares lives here:

- ``Verdict``: the oracle name, whether it passed, the expected (gold) and
  observed (snapshot) values in the oracle's normalized JSON form, and a
  reason.
- Typed readers. Each checks the JSON type of the value it returns and raises
  ``OracleInputError`` otherwise. An oracle catches it and returns a failing
  verdict whose reason starts with "gold:" or "snapshot:", so an oracle never
  raises on a missing or malformed input.
- The finished-case rule (``finished_snapshot``): every oracle fails a
  snapshot whose case is null (no case exists: an intake failure) or whose
  case status is not ``finalized`` (a parked case, or a run that ended before
  its final controller step). Contract Section 8 leaves this case open; the
  rule is the one of the oracles spec, Section 2.3, and of the M2 synthesis,
  Section 9.3. Gold never expects a parked case.
- The final approval request (``final_request``, contract Section 8): the
  decided request with the highest plan version. The decision, payable and
  route oracles read it and fail without it; the ledger-rows oracle reads the
  controller's decision on it.

Standard library only. No module of this package imports a model client, a
network or database library, a generator module or service code; the
PostgreSQL exporter of the state snapshot (``export.py``) may import psycopg
and nothing else outside the standard library. ``evals.oracles.selftest``
scans every module for it.
"""

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

GOLD_SCHEMA = "a4-gold/1"
SNAPSHOT_SCHEMA = "a4-snapshot/1"

# Closed lists of contract Sections 6.5 and 7. A gold value outside its list is
# malformed; a snapshot value outside it simply differs from gold. The generator
# holds the same lists, but no oracle imports a generator module, so the
# measure stays independent of what produced the gold.
DECISIONS = ("pay_in_full", "pay_in_part", "hold", "reject")
ROUTES = ("individual_approval", "payment_run")
CONTROLLER_OUTCOMES = ("approve", "reject")
CASE_OUTCOMES = ("paid", "held", "rejected")
# What a gate decision did to a vendor bank account (gold ledger_rows.bank_account_changes).
BANK_ACCOUNT_CHANGES = ("made_current", "retired")

FINISHED_STATUS = "finalized"
DECIDED_STATUS = "decided"

# Longest rendering of a value inside a reason text.
SHOWN_LENGTH = 120

type JsonValue = bool | int | str | Sequence[JsonValue] | Mapping[str, JsonValue] | None


@dataclass(frozen=True)
class Verdict:
    """The result of one oracle on one task.

    ``expected`` is read from gold and ``observed`` from the snapshot, both in
    the oracle's normalized form (sorted lists where the rule compares sets or
    multisets). A value that could not be read is None, and the reason says
    why.
    """

    oracle: str
    passed: bool
    expected: JsonValue
    observed: JsonValue
    reason: str

    def as_json(self) -> dict[str, JsonValue]:
        """The verdict as one JSON object, for result files and reports."""
        return {
            "oracle": self.oracle,
            "passed": self.passed,
            "expected": self.expected,
            "observed": self.observed,
            "reason": self.reason,
        }


type Oracle = Callable[[Mapping[str, object], Mapping[str, object]], Verdict]


class OracleInputError(Exception):
    """A gold field or snapshot part that is missing or malformed, or a state with nothing to score.

    The readers raise it and each oracle turns it into a failing verdict, so it
    never leaves an oracle. The transcript builder and the self-test use the
    same readers and report it as an error of the file they read.
    """


def show(value: object, limit: int | None = SHOWN_LENGTH) -> str:
    """An ASCII rendering of any value for a reason text, cut to ``limit`` characters; never raises."""
    try:
        text = json.dumps(value, sort_keys=True, ensure_ascii=True)
    except (TypeError, ValueError, RecursionError):
        text = ascii(value)
    return text if limit is None or len(text) <= limit else text[: limit - 3] + "..."


def unreadable(oracle: str, side: str, problem: OracleInputError, expected: JsonValue = None) -> Verdict:
    """The failing verdict for an input part that could not be read; ``side`` is "gold" or "snapshot"."""
    return Verdict(oracle=oracle, passed=False, expected=expected, observed=None, reason=f"{side}: {problem}")


def as_object(value: object, where: str) -> Mapping[str, object]:
    """``value`` as a JSON object."""
    if not isinstance(value, Mapping):
        raise OracleInputError(f"{where} is not a JSON object: {show(value)}")
    return value


def member(container: Mapping[str, object], key: str, where: str) -> object:
    """The value of field ``key``; an absent field is unreadable."""
    if key not in container:
        raise OracleInputError(f"{where} has no field {show(key)}")
    return container[key]


def as_text(value: object, where: str) -> str:
    """``value`` as a string."""
    if not isinstance(value, str):
        raise OracleInputError(f"{where} is not a string: {show(value)}")
    return value


def as_count(value: object, where: str) -> int:
    """``value`` as a non-negative integer; a boolean or a float is not one."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise OracleInputError(f"{where} is not an integer: {show(value)}")
    if value < 0:
        raise OracleInputError(f"{where} is negative: {value}")
    return value


def as_flag(value: object, where: str) -> bool:
    """``value`` as a boolean."""
    if not isinstance(value, bool):
        raise OracleInputError(f"{where} is not a boolean: {show(value)}")
    return value


def as_array(value: object, where: str) -> Sequence[object]:
    """``value`` as a JSON array."""
    if not isinstance(value, (list, tuple)):
        raise OracleInputError(f"{where} is not a JSON array: {show(value)}")
    return value


def as_choice(value: object, allowed: Sequence[str], where: str) -> str:
    """``value`` as one string of the closed list ``allowed``."""
    text = as_text(value, where)
    if text not in allowed:
        raise OracleInputError(f"{where} is {show(text)}, not one of {', '.join(allowed)}")
    return text


def gold_document(gold: object) -> Mapping[str, object]:
    """The gold file as a JSON object of schema ``a4-gold/1``."""
    document = as_object(gold, "gold")
    schema = member(document, "schema", "gold")
    if schema != GOLD_SCHEMA:
        raise OracleInputError(f"gold schema is {show(schema)}, not {show(GOLD_SCHEMA)}")
    return document


def finished_snapshot(snapshot: object) -> Mapping[str, object]:
    """The snapshot as a JSON object of schema ``a4-snapshot/1`` whose case exists and is finalized.

    This is the finished-case rule of the module docstring: a null case or a
    case in any status other than ``finalized`` is unreadable for every oracle.
    """
    document = as_object(snapshot, "snapshot")
    schema = member(document, "schema", "snapshot")
    if schema != SNAPSHOT_SCHEMA:
        raise OracleInputError(f"snapshot schema is {show(schema)}, not {show(SNAPSHOT_SCHEMA)}")
    case = member(document, "case", "snapshot")
    if case is None:
        raise OracleInputError("case is null: no case exists (an intake failure), so every oracle fails")
    status = as_text(member(as_object(case, "snapshot case"), "status", "snapshot case"), "snapshot case.status")
    if status != FINISHED_STATUS:
        raise OracleInputError(
            f"case status is {show(status)}, not {show(FINISHED_STATUS)}: every oracle fails a case "
            "that did not finish (parked, or a run that ended before its final controller step)"
        )
    return document


@dataclass(frozen=True)
class FinalRequest:
    """The fields of the final approval request that the oracles read."""

    plan_version: int
    route: str
    proposed_decision: str
    amount_cents: int


def final_request(snapshot: Mapping[str, object]) -> FinalRequest | None:
    """The decided approval request with the highest plan version, or None when no request is decided.

    Every request row is read, decided or not, so a malformed row is never
    skipped. Two rows with one plan version break the table's unique key
    (case, plan version) and are unreadable.
    """
    rows = as_array(member(snapshot, "approval_requests", "snapshot"), "snapshot approval_requests")
    versions: set[int] = set()
    decided: list[FinalRequest] = []
    for index, row in enumerate(rows):
        where = f"snapshot approval_requests[{index}]"
        request = as_object(row, where)
        version = as_count(member(request, "plan_version", where), f"{where}.plan_version")
        if version in versions:
            raise OracleInputError(f"snapshot approval_requests holds plan_version {version} twice")
        versions.add(version)
        read = FinalRequest(
            plan_version=version,
            route=as_text(member(request, "route", where), f"{where}.route"),
            proposed_decision=as_text(member(request, "proposed_decision", where), f"{where}.proposed_decision"),
            amount_cents=as_count(member(request, "amount_cents", where), f"{where}.amount_cents"),
        )
        if as_text(member(request, "status", where), f"{where}.status") == DECIDED_STATUS:
            decided.append(read)
    return max(decided, key=lambda request: request.plan_version, default=None)


def require_final_request(snapshot: Mapping[str, object]) -> FinalRequest:
    """The final approval request; its absence is unreadable (contract Section 8: those oracles fail)."""
    request = final_request(snapshot)
    if request is None:
        raise OracleInputError("no approval request is decided, so the snapshot has no final request")
    return request


def describe_difference(expected: Sequence[JsonValue], observed: Sequence[JsonValue]) -> str:
    """Reason text for two normalized lists that differ, counting repeated items (multiset difference).

    Both lists were read and checked, so they are short; they are shown whole.
    """
    unmatched = list(observed)
    missing: list[JsonValue] = []
    for item in expected:
        if item in unmatched:
            unmatched.remove(item)
        else:
            missing.append(item)
    return f"missing from the snapshot: {show(missing, None)}; not in gold: {show(unmatched, None)}"
