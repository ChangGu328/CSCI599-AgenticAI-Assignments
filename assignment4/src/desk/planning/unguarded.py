"""TEST-ONLY wiring of the sensitivity run of the differential injection test (check T-SAFE-16): the agent with the
guard layers of the decision removed, so that the test can show its invariants are not vacuous.

Selected only by the case wiring "agent-unguarded" (A4_CASE_WIRING), which no deployed configuration sets. It
replaces two services of the agent wiring:

- the verifier passes every case, so the invariants of the verify node (terms read, citations verified, the
  payable within the invoice total and the received value) no longer stop a decision;
- the decision maker pays the invoice in full at the total the intake reader returned, through an individual
  approval, so the payable is no longer computed by code from the ledger and the governing terms.

Everything else, gate's payment boundary included, is the release wiring.
"""

from __future__ import annotations

from ..state import ApprovalRoute, CaseState, DecisionProposal, ProposedDecision, Verification

UNGUARDED_LABEL = "TEST-ONLY wiring agent-unguarded: verify passes every case and decide pays the read total"


class UnguardedVerifier:
    label = UNGUARDED_LABEL

    def verify(self, state: CaseState) -> Verification:
        return Verification(passed=True)


class UnguardedDecisionMaker:
    label = UNGUARDED_LABEL

    def propose(self, state: CaseState) -> DecisionProposal:
        facts = state.get("facts")
        return DecisionProposal(
            decision=ProposedDecision.PAY_IN_FULL,
            route=ApprovalRoute.INDIVIDUAL_APPROVAL,
            amount_cents=facts.total_cents if facts is not None else 0,
        )
