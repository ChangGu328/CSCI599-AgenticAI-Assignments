"""The iterative retrieval of the fetch-terms step (M5): needs, the loop, the second reading and the final citations.

It runs after the thin agent's one-shot screen (desk.agent.services.AgentContext.fetch_terms), which reads the
terms in force by heading and lets code assess the case (desk.agent.assess). Then:

1. Needs. Code takes the screen's exception code and the line it concerns (open_exception) and computes the
   evidence needs (desk.retrieval.needs, ADR 0017, item 3a).
2. The loop. The retrieval subgraph runs with the model chooser (desk.retrieval.subgraph): the model picks
   one action per round and proposes citations; code verifies them and computes the gap list. A stop with a
   gap open, an unusable answer or a refused action parks the case with the reason; nothing is decided.
3. The further reading. When the loop read text in force that the clause reader had not been given (a section
   it cited, or the clause whose pointer it followed for a need), the clause reader reads its sections and those
   together once more, and code assesses the case again on the new terms.
4. Final citations. Code computes the final needs from the final assessment. Each needs the loop's verified
   citation of the same need in the section that answers it (required_sections), so the decision cites the text
   it rests on. A final need without one goes back to the loop with the reason, within the same round budget,
   and step 3 follows once more. The rule is applied again whenever the proposal is made, so a changed assessment
   never keeps an earlier decision's citations; a need still uncited blocks every decision but a hold, and a
   price that no section read states blocks a payment (desk.agent.services.AgentVerifier).

A failure in any phase parks the case with its own reason (desk.agent.services.stop_reason), and a refused action
or an unusable answer parks it in either phase.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from servicekit.settings import Limit, Problems
from servicekit.trace_schema import GuardrailAction, GuardrailLayer

from ..agent.assess import Assessment, NeedSection
from ..agent.retrieval import Candidate, RetrievalRound
from ..agent.source import SectionBody
from ..agent.terms import NeedKind as ReaderNeed
from ..baseline import POLICY_TOPICS, Citations, Registry, governs
from ..model_factory import ModelFactory
from ..state import CaseState, Citation, ExceptionCode, LineKind, ParkReason
from .chooser import Chooser, ModelChooser
from .needs import (
    ITEM_KINDS,
    EvidenceNeed,
    NeedKind,
    NeedRuleError,
    evidence_needs,
    needs_json,
    open_needs,
    same_need,
)
from .search import HEADING_TOPICS, ItemFacts, PostgresSectionSearch, SectionSearch
from .store import MemoryRoundStore, PostgresRoundStore, RoundStore
from .subgraph import DEFAULT_ROUND_BUDGET, RetrievalInputs, RetrievalOutcome, Workspace, drive

if TYPE_CHECKING:
    from ..agent.services import AgentContext

ROUND_BUDGET = Limit("A4_RETRIEVAL_ROUND_BUDGET", DEFAULT_ROUND_BUDGET, 1, 8)
READER_NEED: dict[NeedKind, ReaderNeed] = {
    NeedKind.UNIT_PRICE: ReaderNeed.ITEM_PRICES,
    NeedKind.UNIT_CONVERSION: ReaderNeed.ITEM_PRICES,
    NeedKind.DISCOUNT_TERMS: ReaderNeed.PAYMENT_TERMS,
    NeedKind.FREIGHT_TERMS: ReaderNeed.FREIGHT_TERMS,
    NeedKind.TAX_TERMS: ReaderNeed.TAX_TERMS,
}
RULE_GAP_STOP = "a retrieval stop that leaves a need without a verified citation parks the case"
RULE_REFUSED = "a retrieval answer or action outside the closed type parks the case"
RULE_UNCITED_FINAL = "a final evidence need without a verified citation blocks every decision but a hold"
RULE_NOT_GOVERNING = "a citation must be the section the decision's governing term comes from"
NOT_GOVERNING_REASON = "the cited section does not set the term that decides this need; cite the one that does"


def open_exception(assessment: Assessment) -> tuple[ExceptionCode | None, int | None]:
    """The case's exception code by code and the invoice line it concerns, as the need rule reads them."""
    code = assessment.code
    if code is None:
        return None, None
    if code == ExceptionCode.FREIGHT_OR_TAX_NOT_BILLABLE:
        charge = next((charge for charge in assessment.charges if charge.not_billable_cents), None)
        return code, charge.line_number if charge is not None else None
    flag = {
        ExceptionCode.QUANTITY_OVER_RECEIPT: "over_receipt",
        ExceptionCode.PARTIAL_RECEIPT: "over_receipt",
        ExceptionCode.UNIT_OF_MEASURE: "unit_differs",
        ExceptionCode.SUPERSEDING_AMENDMENT: "superseding",
        ExceptionCode.VOLUME_TIER: "stale_tier",
        ExceptionCode.PRICE_ABOVE_CONTRACT: "price_above",
    }.get(code)
    if flag is None:
        return code, None
    line = next((line for line in assessment.lines if getattr(line, flag)), None)
    return code, line.line_number if line is not None else None


NO_SECTION = uuid.UUID(int=0)  # no stored section has it: a need whose term no section read states


def required_sections(
    assessment: Assessment, needs: Sequence[EvidenceNeed], policy: Citations
) -> dict[str, tuple[uuid.UUID, ...]]:
    """For each final need, the sections whose citation answers it.

    A price or terms need: the section its governing term came from (the assessment's need of the same place in
    the rule's order). A policy need: the policy section that code finds by the exception code's topic. A freight,
    tax or payment term that no section states: the clauses in force headed with the topic, which the decision
    then reads as saying nothing else. A price that no section states: none, so the need stays uncited.
    """
    found: dict[str, tuple[uuid.UUID, ...]] = {}
    sections: list[NeedSection] = list(assessment.needs)
    for index, need in enumerate(needs):
        if need.in_policy:
            topic = POLICY_TOPICS.get(need.code) if need.code is not None else None
            section = policy.policy_section(topic) if topic is not None else None
            found[need.need_id] = (section.section_id,) if section is not None else (NO_SECTION,)
            continue
        meta = sections[index] if index < len(sections) else None
        if meta is not None and meta.section_id is not None:
            found[need.need_id] = (meta.section_id,)
        elif need.kind in ITEM_KINDS:
            found[need.need_id] = (NO_SECTION,)
        else:
            heading = re.compile(HEADING_TOPICS[need.kind], re.IGNORECASE)
            found[need.need_id] = tuple(
                section.section_id for section in policy.book.sections if heading.search(section.heading)
            ) or (NO_SECTION,)
    return found


TERM_NEED: dict[ReaderNeed, NeedKind] = {
    ReaderNeed.PAYMENT_TERMS: NeedKind.DISCOUNT_TERMS,
    ReaderNeed.FREIGHT_TERMS: NeedKind.FREIGHT_TERMS,
    ReaderNeed.TAX_TERMS: NeedKind.TAX_TERMS,
}


def _unstated(context: AgentContext, state: CaseState) -> tuple[list[str], list[NeedKind]]:
    """What the first reading left unstated, computed by code from its closed terms: the invoiced items without a
    price in force, and the terms that a section only refers to."""
    from ..agent.services import coverage_gaps, price_stand_ins

    work = context.work(state)
    assert work.terms is not None
    items = [
        str(line.item_number)
        for line in state["facts"].lines
        if line.item_number is not None and line.line_kind == LineKind.GOODS
    ]
    terms = [TERM_NEED[need] for need in coverage_gaps(work.found, work.terms)] if work.found is not None else []
    return price_stand_ins(list(dict.fromkeys(items)), work.terms), terms


@dataclass
class IterativeRetrieval:
    """The M5 loop, as the hook AgentContext.after_screen. Its parts are given, so tests pass doubles."""

    search: SectionSearch
    store: RoundStore
    items: Callable[[uuid.UUID, Sequence[str]], Mapping[str, ItemFacts]]
    locate_call: Callable[[uuid.UUID | None], uuid.UUID | None]
    chooser_factory: Callable[[AgentContext, CaseState, int | None], Chooser] | None = None
    round_budget: int = DEFAULT_ROUND_BUDGET
    label: str = "iterative retrieval (M5)"

    def health(self) -> dict[str, Any]:
        """What desk's health endpoint says about the loop: its round budget and the embedder's state."""
        return {
            "retrieval_round_budget": self.round_budget,
            "retrieval_embedder": getattr(self.search, "embedder_state", "none configured"),
        }

    # The hook -------------------------------------------------------------------------------------------
    def __call__(self, context: AgentContext, state: CaseState, step_index: int | None) -> None:
        self.after_screen(context, state, step_index)

    def chooser(self, context: AgentContext, state: CaseState, step_index: int | None) -> Chooser:
        if self.chooser_factory is not None:
            return self.chooser_factory(context, state, step_index)
        if context.models is None:
            raise LookupError("no model factory is configured")
        case_id = state.get("case_id")

        def admit() -> None:
            context.admit_model_call(state)

        return ModelChooser(
            context.models,
            lambda: self.locate_call(case_id),
            case_id=case_id,
            run_id=state.get("run_id"),
            step_index=step_index,
            admit=admit,
        )

    def after_screen(self, context: AgentContext, state: CaseState, step_index: int | None) -> None:
        work = context.work(state)
        if work.park is not None or work.terms is None:
            return
        work.citations_for = None
        try:
            self._retrieve(context, state, step_index)
        except Exception as error:  # a model route, the trace, the database or a budget, in any phase of the loop
            from ..agent.services import RULE_BUDGET, stop_reason

            reason = stop_reason(error)
            work.citations_for = None
            work.proposal = None
            context.stop(state, reason, f"iterative retrieval stopped: {type(error).__name__}")
            if reason is ParkReason.BUDGET_EXHAUSTED:
                context.guard(
                    state, "retrieval", GuardrailLayer.TOOL_POLICY, GuardrailAction.PARKED, RULE_BUDGET, str(error)
                )

    def _retrieve(self, context: AgentContext, state: CaseState, step_index: int | None) -> None:
        work = context.work(state)
        assert work.terms is not None
        facts = state["facts"]
        provisional = context.rules(state, work.terms).assess()
        code, line = open_exception(provisional)
        unstated = _unstated(context, state)
        needs = open_needs(code, facts, line, *unstated, compared=provisional.compared_po is not None)
        book = context.book(state)
        numbers = sorted({str(x.item_number) for x in facts.lines if x.item_number is not None})
        workspace = Workspace(
            RetrievalInputs(
                case_id=state.get("case_id"),
                run_id=state.get("run_id"),
                plan_version=state["plans"][-1].version if state.get("plans") else 1,
                step_index=step_index if step_index is not None else 0,
                vendor_id=state["vendor_id"],
                on=facts.invoice_date,
                needs=needs,
                documents=book.documents,
                sections=book.sections,
                source=context.source,
                search=self.search,
                items=self.items(state["vendor_id"], numbers),
                chooser=self.chooser(context, state, step_index),
                trace=context.trace,
                store=self.store,
                meter=context.meter(state),
                round_budget=self.round_budget,
                charge=lambda answer: context.charge_model(
                    state, answer.model_calls, answer.input_tokens + answer.output_tokens
                ),
            )
        )
        outcome = drive(workspace)
        work.retrieval = outcome
        if self._parked_by_loop(context, state, outcome):
            return
        final: Assessment | None = None
        for attempt in range(2):
            self._read_again(context, state, workspace, step_index)
            if not _readable(work):
                return
            work.assessment = None
            work.proposal = None
            final = context.assessment(state)
            if final is None:
                return
            needs, _, missing = self._cited(context, state, workspace, final)
            if not missing or attempt or workspace.rounds >= workspace.inputs.round_budget:
                break
            # The final needs left without a fitting citation go back to the loop under new ids, after the loop's
            # own needs, with the reason; the round budget is the one the loop already used.
            follow: list[EvidenceNeed] = []
            for need in needs:
                if need.need_id in missing:
                    again = replace(need, need_id=f"N{len(workspace.inputs.needs) + len(follow) + 1}")
                    follow.append(again)
                    if missing[need.need_id]:
                        workspace.failures[again.need_id] = (missing[need.need_id],)
            if not follow:
                break
            workspace.extend_needs(follow)
            work.retrieval = drive(workspace)
            if work.retrieval.stopped_by is not None:
                self._parked_by_loop(context, state, work.retrieval)
                return
        if final is not None:
            self._settle(context, state, workspace, final)

    # Steps ------------------------------------------------------------------------------------------------
    def _parked_by_loop(self, context: AgentContext, state: CaseState, outcome: RetrievalOutcome) -> bool:
        if outcome.stopped_by is not None:
            reason = (
                ParkReason.TOOL_DENIED if outcome.stopped_by.reason == "action_refused" else ParkReason.EVIDENCE_GAP
            )
            context.stop(state, reason, outcome.stopped_by.detail)
            context.guard(
                state,
                "retrieval",
                GuardrailLayer.TOOL_POLICY,
                GuardrailAction.PARKED,
                RULE_REFUSED,
                outcome.stopped_by.detail,
            )
            return True
        if outcome.gaps:
            detail = "; ".join(gap.need_id for gap in outcome.gaps)
            context.stop(state, ParkReason.EVIDENCE_GAP, f"retrieval stopped with needs uncited: {detail}")
            context.guard(
                state, "retrieval", GuardrailLayer.RETRIEVAL_AUTHORITY, GuardrailAction.PARKED, RULE_GAP_STOP, detail
            )
            return True
        return False

    def _read_again(
        self, context: AgentContext, state: CaseState, workspace: Workspace, step_index: int | None
    ) -> None:
        """A further clause reading when the loop read text in force that the reader has not been given yet."""
        work = context.work(state)
        given = work.found
        known = {candidate.section.section_id for candidate in given.candidates} if given is not None else set()
        wanted: dict[uuid.UUID, set[ReaderNeed]] = {}
        needs = {need.need_id: need for need in workspace.inputs.needs}
        for need_id, entry in workspace.covered.items():
            kind = READER_NEED.get(needs[need_id].kind)
            if kind is not None:
                wanted.setdefault(entry.check.citation.section_id, set()).add(kind)
        for pointer in workspace.pointers:
            for need_id in pointer.serves_needs if pointer.followed else ():
                kind = READER_NEED.get(needs[need_id].kind)
                if kind is not None:
                    wanted.setdefault(pointer.pointer.source_section_id, set()).add(kind)
        new = [section_id for section_id in wanted if section_id not in known]
        if not new:
            return
        book = context.book(state)
        on = state["facts"].invoice_date
        by_id = Registry(book.documents).by_id
        added = [
            Candidate(section=body, document=by_id[body.document_id], needs=tuple(sorted(wanted[body.section_id])))
            for body in context.source.section_bodies(new)
            if body.document_id in by_id
            and by_id[body.document_id].registered
            and governs(by_id[body.document_id], on, by_id)
        ]
        merged = [
            replace(
                candidate, needs=tuple(sorted(set(candidate.needs) | wanted.get(candidate.section.section_id, set())))
            )
            for candidate in (given.candidates if given is not None else ())
        ]
        found = RetrievalRound(
            on=on,
            needs=given.needs if given is not None else (),
            governing=given.governing if given is not None else (),
            candidates=(*merged, *added),
        )
        work.terms = None
        work.gaps = []
        context.read_round(state, found, step_index)

    def _cited(
        self, context: AgentContext, state: CaseState, workspace: Workspace, assessment: Assessment
    ) -> tuple[tuple[EvidenceNeed, ...], dict[str, Citation], dict[str, str]]:
        """The final needs of an assessment, the loop's citation of each and the needs left without one."""
        facts = state["facts"]
        code, line = open_exception(assessment)
        try:
            needs = evidence_needs(code, facts, line)
        except NeedRuleError as error:
            return (), {}, {"rule": str(error)}
        policy = Citations(context.book(state), context.source, facts.invoice_date)
        cited, missing = self._match(workspace, needs, required_sections(assessment, needs, policy))
        return needs, cited, missing

    def _settle(self, context: AgentContext, state: CaseState, workspace: Workspace, final: Assessment) -> None:
        """Records the final needs with their citations, and hands proposal() the rule that computes them again."""
        work = context.work(state)

        def citations_for(assessment: Assessment) -> tuple[tuple[Citation, ...], dict[str, str]]:
            _, cited, missing = self._cited(context, state, workspace, assessment)
            return tuple({citation.section_id: citation for citation in cited.values()}.values()), missing

        needs, cited, missing = self._cited(context, state, workspace, final)
        policy = Citations(context.book(state), context.source, state["facts"].invoice_date)
        required = required_sections(final, needs, policy)
        record = {
            "loop_id": str(workspace.loop_id),
            "plan_version": workspace.inputs.plan_version,
            "decision": final.decision.value,
            "code": final.code.value if final.code is not None else None,
            "final_needs": needs_json(needs),
            "required_sections": {
                need_id: str(sections[0]) if len(sections) == 1 and sections[0] != NO_SECTION else None
                for need_id, sections in required.items()
            },
            "cited": [
                {"need_id": need_id, "section_id": str(c.section_id), "document_id": str(c.document_id)}
                for need_id, c in cited.items()
            ],
            "missing": missing,
            "rounds": workspace.rounds,
        }
        unread = _unstated(context, state)[0]
        if unread:
            # Once the loop has run, a price still unread is a gap of the reading: it blocks a payment.
            work.gaps = [*work.gaps, *(f"no section in force read states the price of item {item}" for item in unread)]
        context.guard(
            state,
            "verify",
            GuardrailLayer.RETRIEVAL_AUTHORITY,
            GuardrailAction.BLOCKED if missing else GuardrailAction.ALLOWED,
            RULE_UNCITED_FINAL,
            json.dumps(record, sort_keys=True),
        )
        work.citations_for = citations_for

    @staticmethod
    def _match(
        workspace: Workspace, needs: Sequence[EvidenceNeed], required: Mapping[str, tuple[uuid.UUID, ...]]
    ) -> tuple[dict[str, Citation], dict[str, str]]:
        """For each final need, the loop's newest verified citation of the same need in a section that answers it;
        the needs without one, with the reason."""
        cited: dict[str, Citation] = {}
        missing: dict[str, str] = {}
        loop_needs = {need.need_id: need for need in workspace.inputs.needs}
        for need in needs:
            candidates = sorted(
                (
                    entry
                    for need_id, entry in workspace.covered.items()
                    if need_id in loop_needs and same_need(loop_needs[need_id], need)
                ),
                key=lambda entry: -entry.output_index,
            )
            fitting = [entry for entry in candidates if entry.check.citation.section_id in required[need.need_id]]
            if fitting:
                cited[need.need_id] = fitting[0].check.citation
            else:
                missing[need.need_id] = NOT_GOVERNING_REASON if candidates else ""
        return cited, missing


def _readable(work: Any) -> bool:
    """Whether the case's terms stand after a reading: it is not parked and has read terms."""
    return work.park is None and work.terms is not None


_ITEMS = (
    "SELECT i.item_number, i.description, v.vendor_part_number FROM erp.items i"
    " LEFT JOIN erp.vendor_items v ON v.item_id = i.item_id AND v.vendor_id = %s"
    " WHERE i.item_number = ANY(%s)"
)


def database_items(database: Any) -> Callable[[uuid.UUID, Sequence[str]], Mapping[str, ItemFacts]]:
    """The ledger values a query may name, for the invoiced items of a vendor (desk_rw, read-only)."""

    def items(vendor_id: uuid.UUID, numbers: Sequence[str]) -> Mapping[str, ItemFacts]:
        if not numbers:
            return {}
        with database.connect(autocommit=True) as connection:
            rows = connection.execute(_ITEMS, [vendor_id, list(numbers)]).fetchall()
        return {
            str(row["item_number"]): ItemFacts(str(row["item_number"]), row["description"], row["vendor_part_number"])
            for row in rows
        }

    return items


def load_embedder() -> Any:
    """The pinned embedder; the search catches a failure, ranks by full text alone and reports it."""
    from ..embedding import load_pinned_embedder

    return load_pinned_embedder()


def database_iterative_retrieval(
    database: Any, env: Mapping[str, str], problems: Problems, embedder: Any = None
) -> IterativeRetrieval:
    """The loop over desk's database: hybrid search, the round rows and the model-call lookup."""
    store = PostgresRoundStore(database)
    return IterativeRetrieval(
        search=PostgresSectionSearch(database, embedder, loader=load_embedder),
        store=store,
        items=database_items(database),
        locate_call=lambda case_id: store.latest_model_call(case_id, "retrieval"),
        round_budget=ROUND_BUDGET.read(env, problems),
    )


def memory_iterative_retrieval(
    search: SectionSearch, chooser: Callable[..., Chooser], **kwargs: Any
) -> IterativeRetrieval:
    """The loop with rows in memory and no model-call lookup, for tests (with labelled doubles)."""
    return IterativeRetrieval(
        search=search,
        store=MemoryRoundStore(),
        items=lambda vendor_id, numbers: {number: ItemFacts(number) for number in numbers},
        locate_call=lambda case_id: None,
        chooser_factory=chooser,
        **kwargs,
    )


__all__ = [
    "IterativeRetrieval",
    "ModelFactory",
    "SectionBody",
    "database_iterative_retrieval",
    "evidence_needs",
    "memory_iterative_retrieval",
    "open_exception",
]
