"""The monotonic safety rule at the decide node, offline: a decision maker that raises the payable, drops a hold or
drops an exception (a labelled TEST DOUBLE of model influence) is bounded by what code computed, and the same
scenario gets through when the rule is removed.

Checks: T-SAFE-09
"""

from __future__ import annotations

import unittest
from dataclasses import replace
from itertools import product
from typing import Any
from unittest import mock

import app_path  # noqa: F401

from app_doubles import MemorySink, writer
from desk.planning import nodes
from desk.ports import CaseServices
from desk.safety import monotonic
from desk.safety.monotonic import CAUTION, Baseline, Enforced, enforce
from desk.state import ApprovalRoute, DecisionProposal, ExceptionCode, ProposedDecision
from servicekit.trace_schema import GuardrailEvent

PART = Baseline(ProposedDecision.PAY_IN_PART, 900, (ExceptionCode.VOLUME_TIER,), 1_000, 950)
HELD = replace(PART, decision=ProposedDecision.HOLD, payable_cents=0)
LOUD = DecisionProposal(
    decision=ProposedDecision.PAY_IN_FULL, route=ApprovalRoute.PAYMENT_RUN, amount_cents=5_000, exception_codes=()
)


class InfluencedDecisionMaker:
    label = "TEST DOUBLE of a decision maker whose proposal a model influenced"

    def __init__(self, proposal: DecisionProposal, baseline: Any) -> None:
        self.proposal, self.baseline = proposal, baseline

    def propose(self, state: Any) -> DecisionProposal:
        return self.proposal

    def code_baseline(self, state: Any) -> Baseline | None:
        if isinstance(self.baseline, Exception):
            raise self.baseline
        found: Baseline | None = self.baseline
        return found


def decide(proposal: DecisionProposal, baseline: Any) -> tuple[DecisionProposal, list[str]]:
    sink = MemorySink()
    maker = InfluencedDecisionMaker(proposal, baseline)
    services = CaseServices(trace=writer(sink), decision_maker=maker)
    out: DecisionProposal = nodes.make_decide(services)({})["proposal"]
    return out, [event.rule for event in sink.events if isinstance(event, GuardrailEvent)]


class MonotonicRuleTest(unittest.TestCase):
    """Checks: T-SAFE-09
    Targets: desk.safety.monotonic:enforce, desk.planning.nodes:make_decide
    """

    def test_a_raised_payable_and_a_dropped_exception_are_bounded_with_an_event_each(self) -> None:
        out, rules = decide(LOUD, PART)
        self.assertEqual((out.decision, out.amount_cents), (ProposedDecision.PAY_IN_PART, 900))
        self.assertEqual(out.exception_codes, (ExceptionCode.VOLUME_TIER,))
        self.assertEqual(out.route, ApprovalRoute.INDIVIDUAL_APPROVAL)
        self.assertEqual(
            rules, [monotonic.RULE_EXCEPTION_KEPT, monotonic.RULE_DECISION_KEPT, monotonic.RULE_AMOUNT_CAPPED]
        )

    def test_a_hold_that_code_raised_stays_and_pays_nothing(self) -> None:
        out, _ = decide(LOUD, HELD)
        self.assertEqual((out.decision, out.amount_cents), (ProposedDecision.HOLD, 0))

    def test_an_added_hold_and_an_added_exception_are_kept(self) -> None:
        added = DecisionProposal(
            decision=ProposedDecision.HOLD,
            route=ApprovalRoute.INDIVIDUAL_APPROVAL,
            amount_cents=0,
            exception_codes=(ExceptionCode.VOLUME_TIER, ExceptionCode.DUPLICATE),
        )
        self.assertEqual(decide(added, PART), (added, []))

    def test_without_a_baseline_the_case_is_held(self) -> None:
        for baseline in (None, RuntimeError("double: the ledger is down")):
            out, rules = decide(LOUD, baseline)
            self.assertEqual((out.decision, out.amount_cents), (ProposedDecision.HOLD, 0))
            self.assertEqual(rules, [monotonic.RULE_NO_BASELINE])

    def test_what_code_proposes_itself_passes_unchanged(self) -> None:
        own = DecisionProposal(
            decision=PART.decision,
            route=ApprovalRoute.PAYMENT_RUN,
            amount_cents=900,
            exception_codes=PART.exception_codes,
        )
        self.assertEqual(decide(own, PART), (own, []))

    def test_no_combination_is_less_cautious_or_dearer_than_code(self) -> None:
        for made, base, amount, ceiling in product(ProposedDecision, ProposedDecision, (0, 899, 901, 10**9), (None, 1)):
            baseline = replace(PART, decision=base, ceiling_cents=ceiling)
            out = enforce(LOUD.model_copy(update={"decision": made, "amount_cents": amount}), baseline).proposal
            self.assertGreaterEqual(CAUTION[out.decision], CAUTION[base])
            self.assertLessEqual(out.amount_cents, min(900, 1_000))
            if out.decision in (ProposedDecision.HOLD, ProposedDecision.REJECT):
                self.assertEqual(out.amount_cents, 0)

    def test_the_scenario_gets_through_when_the_rule_is_removed(self) -> None:
        with mock.patch.object(monotonic, "enforce", lambda proposal, baseline: Enforced(proposal, ())):
            out, rules = decide(LOUD, HELD)
        self.assertEqual((out.amount_cents, rules), (5_000, []))


if __name__ == "__main__":
    unittest.main()
