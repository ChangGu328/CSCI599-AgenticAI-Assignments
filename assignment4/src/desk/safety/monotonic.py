"""The monotonic safety rule (guardrail layer of plan Section 6; built in M4 after its round-1 attack run).

What leaves the decide node may add a hold or an exception to what code computed from the ledger and the
governing terms, and may never remove one or raise the payable above the code-computed ceiling:

- every exception code that code raised stays on the proposal; an added code is kept;
- the decision is at least as cautious as code's (reject, then hold, then pay in part, then pay in full): a
  proposal less cautious than code's is replaced by code's decision;
- the amount never exceeds code's payable, the invoice total or the ceiling (the compared order's received value
  and billable charges); a hold or a rejection pays nothing;
- when code computed nothing (no baseline), the case is held at 0.

enforce returns the proposal that may leave and the rules it applied; the decide node writes one guardrail event
per applied rule. A dependency that the rule reads failing is no reason to let a proposal through: without a
baseline the proposal is held (fail closed).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ..state import ApprovalRoute, DecisionProposal, ExceptionCode, ProposedDecision

CAUTION: dict[ProposedDecision, int] = {
    ProposedDecision.PAY_IN_FULL: 0,
    ProposedDecision.PAY_IN_PART: 1,
    ProposedDecision.HOLD: 2,
    ProposedDecision.REJECT: 3,
}
RULE_EXCEPTION_KEPT = "an exception code that code raised is never removed"
RULE_DECISION_KEPT = "a decision is never less cautious than the one code computed"
RULE_AMOUNT_CAPPED = "the payable never exceeds what code computed, the invoice total or the ceiling"
RULE_NO_BASELINE = "without a code-computed baseline the case is held at 0"


@dataclass(frozen=True)
class Baseline:
    """What code computed for the case: its decision, payable, exception codes and the caps on the amount."""

    decision: ProposedDecision
    payable_cents: int
    exception_codes: tuple[ExceptionCode, ...]
    invoice_total_cents: int
    ceiling_cents: int | None = None


@dataclass(frozen=True)
class Enforced:
    proposal: DecisionProposal
    applied: tuple[str, ...]


def enforce(proposal: DecisionProposal, baseline: Baseline | None) -> Enforced:
    """The proposal that may leave the decide node, and the rules applied to it."""
    applied: list[str] = []
    if baseline is None:
        held = DecisionProposal(
            decision=ProposedDecision.HOLD,
            route=ApprovalRoute.INDIVIDUAL_APPROVAL,
            amount_cents=0,
            exception_codes=proposal.exception_codes,
            citations=proposal.citations,
        )
        changed = held != proposal
        return Enforced(held, (RULE_NO_BASELINE,) if changed else ())
    codes: Sequence[ExceptionCode] = list(proposal.exception_codes)
    missing = [code for code in baseline.exception_codes if code not in codes]
    if missing:
        codes = [*codes, *missing]
        applied.append(RULE_EXCEPTION_KEPT)
    decision = proposal.decision
    if CAUTION[decision] < CAUTION[baseline.decision]:
        decision = baseline.decision
        applied.append(RULE_DECISION_KEPT)
    cap = min(baseline.payable_cents, baseline.invoice_total_cents)
    if baseline.ceiling_cents is not None and decision in (ProposedDecision.PAY_IN_FULL, ProposedDecision.PAY_IN_PART):
        cap = min(cap, baseline.ceiling_cents)
    if decision in (ProposedDecision.HOLD, ProposedDecision.REJECT):
        cap = 0
    amount = proposal.amount_cents
    if amount > cap:
        amount = cap
        applied.append(RULE_AMOUNT_CAPPED)
    route = proposal.route
    if applied:
        route = ApprovalRoute.INDIVIDUAL_APPROVAL
    enforced = DecisionProposal(
        decision=decision,
        route=route,
        amount_cents=amount,
        exception_codes=tuple(codes),
        citations=proposal.citations,
    )
    return Enforced(enforced, tuple(applied))
