"""TEST-ONLY WIRING: the decision maker of the rules-only baseline (plan Section 7; ADR 0054, item 7).

The rules it applies are desk.baseline's, which the agent shares; only this decision maker, which replaces the
agent's, is test-only wiring, carried by the evaluation image of desk alone (ADR 0008, item 13).
"""

from __future__ import annotations

from desk.baseline import Citations, Rules
from desk.baseline_ledger import BaselineSource, PostgresBaselineLedger
from desk.state import ApprovalRoute, CaseState, DecisionProposal, ProposedDecision
from desk.store import Ledger

BASELINE_LABEL = "test-only wiring: rules-only baseline (no model call)"


class RulesDecisionMaker:
    """The baseline's decision maker; desk's decide node calls propose and writes the codes and citations."""

    label = BASELINE_LABEL

    def __init__(self, ledger: Ledger | BaselineSource) -> None:
        if isinstance(ledger, Ledger):
            self._source: BaselineSource = PostgresBaselineLedger(ledger.database)
        else:
            self._source = ledger

    def propose(self, state: CaseState) -> DecisionProposal:
        facts = state["facts"]
        item_numbers = sorted({str(line.item_number) for line in facts.lines if line.item_number is not None})
        book = self._source.book(state["vendor_id"], item_numbers)
        case_date = state.get("case_date") or facts.invoice_date
        bank_change = bool(state.get("bank_change"))
        assessment = Rules(book, facts, case_date).assess(bank_change)
        if assessment.reject:
            decision, amount = ProposedDecision.REJECT, 0
        elif assessment.hold:
            decision, amount = ProposedDecision.HOLD, 0
        else:
            amount = max(facts.total_cents - assessment.reduction_cents, 0)
            decision = ProposedDecision.PAY_IN_FULL if amount == facts.total_cents else ProposedDecision.PAY_IN_PART
        individual = bool(assessment.codes) or facts.total_cents >= book.settings.threshold_cents or bank_change
        citations = Citations(book, self._source, facts.invoice_date)
        cited = [citations.cite(section) for section in citations.needed(assessment, facts)]
        return DecisionProposal(
            decision=decision,
            route=ApprovalRoute.INDIVIDUAL_APPROVAL if individual else ApprovalRoute.PAYMENT_RUN,
            amount_cents=amount,
            exception_codes=assessment.codes,
            citations=tuple(citation for citation in cited if citation is not None),
        )
