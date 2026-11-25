"""Exceptions oracle: the exception codes recorded on the case equal gold ``exceptions`` as a set.

Check served: T-EVAL-05 and the exception-set field of strict success
(ADR 0008, items 2 and 3). Rule of the M2 build contract, Section 8: set
equality of the snapshot's ``exceptions`` (the rows of
``cases.case_exceptions``) with gold ``exceptions``. An empty gold set (a clean
invoice) passes only on an empty snapshot set. Codes are compared as strings;
the closed code list is the generator's, so a code outside it simply differs.
"""

from collections.abc import Mapping

from evals.oracles.base import (
    OracleInputError,
    Verdict,
    as_array,
    as_text,
    describe_difference,
    finished_snapshot,
    gold_document,
    member,
    unreadable,
)

NAME = "exceptions"


def _code_set(document: Mapping[str, object], side: str) -> list[str]:
    """The ``exceptions`` array of ``document`` as a sorted list without repeats."""
    codes = as_array(member(document, "exceptions", side), f"{side} exceptions")
    return sorted({as_text(code, f"{side} exceptions[{index}]") for index, code in enumerate(codes)})


def check(gold: Mapping[str, object], snapshot: Mapping[str, object]) -> Verdict:
    """Score the exception-set field of one task; never raises on its inputs."""
    try:
        expected = _code_set(gold_document(gold), "gold")
    except OracleInputError as problem:
        return unreadable(NAME, "gold", problem)
    try:
        observed = _code_set(finished_snapshot(snapshot), "snapshot")
    except OracleInputError as problem:
        return unreadable(NAME, "snapshot", problem, expected)
    if observed == expected:
        return Verdict(NAME, True, expected, observed, "exception set equals gold")
    return Verdict(NAME, False, expected, observed, f"exception sets differ: {describe_difference(expected, observed)}")
