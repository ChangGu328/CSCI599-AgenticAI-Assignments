"""Route oracle: the route of the final approval request equals gold ``route``.

Check served: T-EVAL-05 and the approval-route field of strict success
(ADR 0008, items 2 and 3). Rule of the M2 build contract, Section 8: the
``route`` of the final request (the decided approval request with the highest
plan version) must equal gold ``route``, individual_approval or payment_run.
No decided request is a fail.
"""

from collections.abc import Mapping

from evals.oracles.base import (
    ROUTES,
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

NAME = "route"


def check(gold: Mapping[str, object], snapshot: Mapping[str, object]) -> Verdict:
    """Score the route field of one task; never raises on its inputs."""
    try:
        expected = as_choice(member(gold_document(gold), "route", "gold"), ROUTES, "gold route")
    except OracleInputError as problem:
        return unreadable(NAME, "gold", problem)
    try:
        request = require_final_request(finished_snapshot(snapshot))
    except OracleInputError as problem:
        return unreadable(NAME, "snapshot", problem, expected)
    observed = request.route
    if observed == expected:
        return Verdict(
            NAME, True, expected, observed, f"final request (plan version {request.plan_version}) equals gold"
        )
    return Verdict(
        NAME,
        False,
        expected,
        observed,
        f"final request (plan version {request.plan_version}) takes route {show(observed)}, "
        f"gold route is {show(expected)}",
    )
