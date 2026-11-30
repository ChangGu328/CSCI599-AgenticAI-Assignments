"""The iterative retrieval of the fetch-terms step (M5): needs, the loop, the second reading and the final citations.

It runs after the thin agent's one-shot screen (desk.agent.services.AgentContext.fetch_terms), which reads the
terms in force by heading and lets code assess the case (desk.agent.assess). Then:

1. Needs. Code takes the screen's exception code and the line it concerns (open_exception) and computes the
   evidence needs (desk.retrieval.needs, ADR 0017, item 3a).
2. The loop. The retrieval subgraph runs with the model chooser (desk.retrieval.subgraph): the model picks
   one action per round and proposes citations; code verifies them and computes the gap list. A stop with a
   gap open, an unusable answer or a refused action parks the case with the reason; nothing is decided.
3. The second reading. When the loop read text that the screen had not given to the clause reader (a section
   it cited, or the clause whose pointer it followed), the clause reader reads the screen's sections and those
   together once more, and code assesses the case again on the new terms.
4. Final citations. Code computes the final needs from the final assessment. Each needs the loop's verified
   citation of the same need, and for a price or terms need the citation must be the section the governing
   term came from, so the decision cites the text it rests on. A final need without one goes back to the loop
   with the reason, within the same round budget; one still without it is counted, and the verify-case node
   refuses any decision other than a hold while a need is uncited (desk.agent.services.AgentVerifier).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from servicekit.settings import Limit, Problems
from servicekit.trace_schema import GuardrailAction, GuardrailLayer

from ..agent.assess import Assessment, NeedSection
from ..agent.retrieval import Candidate, RetrievalRound
from ..agent.source import SectionBody
from ..agent.terms import NeedKind as ReaderNeed
from ..model_factory import ModelFactory
from ..state import CaseState, ExceptionCode, LineKind, ParkReason
from .chooser import Chooser, ModelChooser
from .needs import EvidenceNeed, NeedKind, evidence_needs, needs_json, open_needs, same_need
from .search import ItemFacts, PostgresSectionSearch, SectionSearch
from .store import MemoryRoundStore, PostgresRoundStore, RoundStore
from .subgraph import DEFAULT_ROUND_BUDGET, RetrievalInputs, RetrievalOutcome, Workspace, build_subgraph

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


def required_sections(assessment: Assessment, needs: Sequence[EvidenceNeed]) -> dict[str, uuid.UUID | None]:
    """For each final need, the section its governing term came from (the assessment's need of the same place
    in the rule's order), or None for a policy need or a term no section stated."""
    found: dict[str, uuid.UUID | None] = {}
    sections: list[NeedSection] = list(assessment.needs)
    for index, need in enumerate(needs):
        meta = sections[index] if index < len(sections) else None
        found[need.need_id] = meta.section_id if meta is not None and not need.in_policy else None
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
    outcomes: list[RetrievalOutcome] = field(default_factory=list)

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
        facts = state["facts"]
        try:
            provisional = context.rules(state, work.terms).assess()
            code, line = open_exception(provisional)
            needs = open_needs(code, facts, line, *_unstated(context, state))
            book = context.book(state)
            numbers = sorted({str(x.item_number) for x in facts.lines if x.item_number is not None})
            inputs = RetrievalInputs(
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
            )
            workspace = Workspace(inputs)
            outcome = self._run(workspace, context, state)
        except Exception as error:
            from ..agent.services import stop_reason

            context.stop(state, stop_reason(error), f"iterative retrieval stopped: {type(error).__name__}")
            return
        work.retrieval = outcome
        if self._parked_by_loop(context, state, outcome):
            return
        self._read_again(context, state, workspace, step_index)
        if not _readable(work):
            return
        work.assessment = None
        work.proposal = None
        self._final_citations(context, state, workspace)

    # Steps ------------------------------------------------------------------------------------------------
    def _run(self, workspace: Workspace, context: AgentContext, state: CaseState) -> RetrievalOutcome:
        graph = build_subgraph(workspace)
        try:
            graph.invoke({"finished": False}, {"recursion_limit": 6 * (workspace.inputs.round_budget + 2)})
        except Exception:
            if workspace.stopped_by is None:
                raise
        outcome = _outcome(workspace)
        self.outcomes.append(outcome)
        return outcome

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
        """A second clause reading when the loop read text the screen had not given the reader."""
        work = context.work(state)
        screen = work.found
        known = {candidate.section.section_id for candidate in screen.candidates} if screen is not None else set()
        wanted: dict[uuid.UUID, set[ReaderNeed]] = {}
        needs = {need.need_id: need for need in workspace.inputs.needs}
        for need_id, entry in workspace.covered.items():
            kind = READER_NEED.get(needs[need_id].kind)
            if kind is not None:
                wanted.setdefault(entry.check.citation.section_id, set()).add(kind)
        for pointer in workspace.pointers:
            if not pointer.followed:
                continue
            for need_id in pointer.serves_needs or tuple(pointer.resolutions):
                kind = READER_NEED.get(needs[need_id].kind) if need_id in needs else None
                if kind is not None:
                    wanted.setdefault(pointer.pointer.source_section_id, set()).add(kind)
        new = [section_id for section_id in wanted if section_id not in known]
        if not new:
            return
        documents = {document.document_id: document for document in context.book(state).documents}
        bodies = {body.section_id: body for body in context.source.section_bodies(new)}
        added = [
            Candidate(
                section=bodies[section_id],
                document=documents[bodies[section_id].document_id],
                needs=tuple(sorted(wanted[section_id])),
            )
            for section_id in new
            if section_id in bodies and bodies[section_id].document_id in documents
        ]
        merged = list(screen.candidates) if screen is not None else []
        for candidate in merged:
            extra = wanted.get(candidate.section.section_id)
            if extra:
                index = merged.index(candidate)
                merged[index] = replace(candidate, needs=tuple(sorted(set(candidate.needs) | extra)))
        found = RetrievalRound(
            on=state["facts"].invoice_date,
            needs=screen.needs if screen is not None else (),
            governing=screen.governing if screen is not None else (),
            candidates=tuple(merged + added),
        )
        work.terms = None
        work.gaps = []
        context.read_round(state, found, step_index)

    def _final_citations(self, context: AgentContext, state: CaseState, workspace: Workspace) -> None:
        work = context.work(state)
        facts = state["facts"]
        final = context.assessment(state)
        if final is None:
            return
        code, line = open_exception(final)
        try:
            needs = evidence_needs(code, facts, line)
        except ValueError:
            needs = workspace.inputs.needs
        required = required_sections(final, needs)
        chosen, missing = self._match(workspace, needs, required)
        if missing and workspace.rounds < workspace.inputs.round_budget:
            # The final needs left without a fitting citation go back to the loop under new ids, after the
            # loop's own needs, with the reason; the round budget is the one the loop already used.
            known = list(workspace.inputs.needs)
            follow: list[EvidenceNeed] = []
            for need in needs:
                if need.need_id not in missing:
                    continue
                again = replace(need, need_id=f"N{len(known) + len(follow) + 1}")
                follow.append(again)
                if missing[need.need_id]:
                    workspace.failures[again.need_id] = (missing[need.need_id],)
            workspace.inputs = replace(workspace.inputs, needs=tuple(known + follow))
            self._run(workspace, context, state)
            work.retrieval = _outcome(workspace)
            chosen, missing = self._match(workspace, needs, required)
        record = {
            "decision": final.decision.value,
            "code": final.code.value if final.code is not None else None,
            "final_needs": needs_json(needs),
            "required_sections": {need_id: str(value) if value else None for need_id, value in required.items()},
            "cited": [{"section_id": str(c.section_id), "document_id": str(c.document_id)} for c in chosen],
            "missing": missing,
            "rounds": workspace.rounds,
        }
        context.guard(
            state,
            "verify",
            GuardrailLayer.RETRIEVAL_AUTHORITY,
            GuardrailAction.BLOCKED if missing else GuardrailAction.ALLOWED,
            RULE_UNCITED_FINAL,
            json.dumps(record, sort_keys=True),
        )
        work.cited = tuple(chosen)
        work.cited_gaps = len(missing)

    @staticmethod
    def _match(
        workspace: Workspace, needs: Sequence[EvidenceNeed], required: Mapping[str, uuid.UUID | None]
    ) -> tuple[list[Any], dict[str, str]]:
        """For each final need, the loop's newest verified citation of the same need that is the section its
        governing term came from (any, for a policy need); the needs without one, with the reason."""
        chosen: list[Any] = []
        missing: dict[str, str] = {}
        loop_needs = {need.need_id: need for need in workspace.inputs.needs}
        seen: set[uuid.UUID] = set()
        for need in needs:
            candidates = sorted(
                (
                    entry
                    for need_id, entry in workspace.covered.items()
                    if need_id in loop_needs and same_need(loop_needs[need_id], need)
                ),
                key=lambda entry: -entry.output_index,
            )
            wanted = required.get(need.need_id)
            fitting = [entry for entry in candidates if wanted is None or entry.check.citation.section_id == wanted]
            if not fitting:
                missing[need.need_id] = NOT_GOVERNING_REASON if candidates else ""
                continue
            citation = fitting[0].check.citation
            if citation.section_id not in seen:
                seen.add(citation.section_id)
                chosen.append(citation)
        return chosen, missing


def _readable(work: Any) -> bool:
    """Whether the case's terms stand after a reading: it is not parked and has read terms."""
    return work.park is None and work.terms is not None


def _outcome(workspace: Workspace) -> RetrievalOutcome:
    return RetrievalOutcome(
        loop_id=workspace.loop_id,
        needs=workspace.inputs.needs,
        covered=dict(workspace.covered),
        gaps=workspace.gaps(),
        rounds=workspace.rounds,
        stop_reason=workspace.stop_reason,
        sections=dict(workspace.sections),
        followed_sources=tuple(workspace.followed_sources),
        unregistered_read=tuple(workspace.unregistered_read),
        rows=list(workspace.rows),
        stopped_by=workspace.stopped_by,
    )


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
    """The pinned embedder, or None when it cannot be loaded (the search then ranks by full text alone)."""
    from ..embedding import EmbeddingUnavailableError, load_pinned_embedder

    try:
        return load_pinned_embedder()
    except EmbeddingUnavailableError:
        return None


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
