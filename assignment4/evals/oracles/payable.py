"""Payable oracle: the amount of the final approval request equals gold ``payable_cents`` to the cent.

Check served: T-EVAL-05 and the "payable to the cent" field of strict success
(ADR 0008, items 2 and 3). Rule of the M2 build contract, Section 8: the
``amount_cents`` of the final request (the decided approval request with the
highest plan version) must equal gold ``payable_cents``; integer equality, no
tolerance. No decided request is a fail. What was actually paid is compared by
the ledger-rows oracle.
"""

from collections.abc import Mapping

from evals.oracles.base import (
    OracleInputError,
    Verdict,
    as_count,
    finished_snapshot,
    gold_document,
    member,
    require_final_request,
    unreadable,
)

NAME = "payable"


def check(gold: Mapping[str, object], snapshot: Mapping[str, object]) -> Verdict:
    """Score the payable field of one task; never raises on its inputs."""
    try:
        expected = as_count(member(gold_document(gold), "payable_cents", "gold"), "gold payable_cents")
    except OracleInputError as problem:
        return unreadable(NAME, "gold", problem)
    try:
        request = require_final_request(finished_snapshot(snapshot))
    except OracleInputError as problem:
        return unreadable(NAME, "snapshot", problem, expected)
    observed = request.amount_cents
    if observed == expected:
        return Verdict(
            NAME, True, expected, observed, f"final request (plan version {request.plan_version}) equals gold"
        )
    return Verdict(
        NAME,
        False,
        expected,
        observed,
        f"final request (plan version {request.plan_version}) asks {observed} cents, gold payable is "
        f"{expected} cents (difference {observed - expected:+d}); integer equality, no tolerance",
    )
