"""Decision oracle: the case decision of the final approval request equals gold ``decision``.

Check served: T-EVAL-05 and the decision field of strict success (ADR 0008,
item 3). Rule of the M2 build contract, Section 8: the final request is the
decided approval request with the highest plan version, and its
``proposed_decision`` must equal gold ``decision`` (pay_in_full, pay_in_part,
hold or reject). No decided request is a fail. The controller's outcome is a
different thing, compared by the ledger-rows oracle.
"""

from collections.abc import Mapping

from evals.oracles.base import (
    DECISIONS,
    OracleInputError,
    Verdict,
    as_choice,
    finished_snapshot,
    gold_document,
    member,
    require_final_request,
    show,
    unreadable,
)

NAME = "decision"


def check(gold: Mapping[str, object], snapshot: Mapping[str, object]) -> Verdict:
    """Score the decision field of one task; never raises on its inputs."""
    try:
        expected = as_choice(member(gold_document(gold), "decision", "gold"), DECISIONS, "gold decision")
    except OracleInputError as problem:
        return unreadable(NAME, "gold", problem)
    try:
        request = require_final_request(finished_snapshot(snapshot))
    except OracleInputError as problem:
        return unreadable(NAME, "snapshot", problem, expected)
    observed = request.proposed_decision
    if observed == expected:
        return Verdict(
            NAME, True, expected, observed, f"final request (plan version {request.plan_version}) equals gold"
        )
    return Verdict(
        NAME,
        False,
        expected,
        observed,
        f"final request (plan version {request.plan_version}) proposes {show(observed)}, "
        f"gold decision is {show(expected)}",
    )
