"""Revisions of a plan after a recorded mismatch: the real alternatives, the revised version and its diff.

The replan node runs only on a recorded mismatch (ADR 0017, item 1d). Code computes the alternatives that can
settle that mismatch from the mismatch record and a diagnosis read from the ledger (Diagnosis); the reviser
model chooses one of them (item 1h); code then builds the revision. A revision is a new numbered version: the
steps before the failed one, which passed their postconditions, are kept unchanged and frozen; the rest is
replaced or extended; its parent, its trigger (the mismatch) and its diff are stored with it.

The alternatives, by what the mismatch shows:

- another purchase order: for a purchase order that was not found, not matching or not open, each other open
  order of the vendor that covers the invoiced items (at most three), loaded with its receipts;
- amended terms: the terms read again for a need that only an observation opens: unit_of_measure when an
  invoiced unit has no known factor, superseding_amendment when the verification found the terms short; a
  fetch-terms step that failed stays in the plan after it, so no term that the plan reads is given up;
- a vendor dispute: shipment_quantity (the vendor's shipment record, found by a printed delivery note or by the
  vendor's invoice number, names the order and the shipped quantity) or unit_conversion (the vendor states the
  units per pack), each asked once;
- accept the observed state: the failed step stands as observed and the plan goes on, so the payable rules
  decide with that fact (a receipt shortfall, no confirmed order); never offered for a failed invariant of the
  verify node, which only new evidence or a person can clear;
- recheck: after a world change, the steps from the changed one run again; also offered when the terms or the
  retrieval's evidence are missing for what the steps established, from the last fetch-terms step;
- a controller's request for more evidence is another matter than a failed step: the decision starts a new run
  segment, in which nothing that the earlier steps read is left, so every alternative runs the whole plan again and
  the proposal rests on one reading. A vendor question that was answered is not asked again (ADR 0090);
- park for a person: the case parks with its mismatch history and no decision.

Nothing here calls a model or reads untrusted text.
"""

from __future__ import annotations

import enum
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from ..state import (
    CaseState,
    DisputeTopic,
    ExceptionCode,
    FetchTerms,
    FindPurchaseOrder,
    LedgerRef,
    LoadPurchaseOrder,
    LoadReceipts,
    MismatchRecord,
    MismatchSource,
    OpenVendorDispute,
    PlanStep,
    PlanVersion,
    Postcondition,
    Predicate,
    RevisionKind,
)
from .vocabulary import make_step, step_record

MAX_ORDER_ALTERNATIVES = 3
ORDER_PREDICATES = frozenset({Predicate.PURCHASE_ORDER_FOUND, Predicate.PURCHASE_ORDER_OPEN})
ORDER_STEPS = frozenset({"load_purchase_order", "find_purchase_order", "load_receipts"})


class AlternativeKind(enum.StrEnum):
    ANOTHER_ORDER = "another_purchase_order"
    AMENDED_TERMS = "amended_terms"
    VENDOR_DISPUTE = "vendor_dispute"
    ACCEPT_OBSERVED = "accept_observed"
    RECHECK = "recheck"
    PARK_FOR_A_PERSON = "park_for_a_person"


REVISION_KINDS: dict[AlternativeKind, RevisionKind] = {
    AlternativeKind.ANOTHER_ORDER: RevisionKind.ALTERNATIVE_SOURCE,
    AlternativeKind.AMENDED_TERMS: RevisionKind.STEP_ADDED,
    AlternativeKind.VENDOR_DISPUTE: RevisionKind.VENDOR_DISPUTE_OPENED,
    AlternativeKind.ACCEPT_OBSERVED: RevisionKind.STEP_REPLACED,
    AlternativeKind.RECHECK: RevisionKind.STEP_REPLACED,
    AlternativeKind.PARK_FOR_A_PERSON: RevisionKind.ESCALATED_TO_PERSON,
}


@dataclass(frozen=True)
class Diagnosis:
    """What code read from the ledger and the case's own record about a mismatch (closed values only)."""

    candidate_orders: tuple[LedgerRef, ...] = ()
    candidates_agree: bool = False
    lines_without_unit_factor: int = 0
    lines_short_of_receipt: int = 0
    unit_terms_read: bool = False
    amendment_terms_read: bool = False
    asked_topics: tuple[DisputeTopic, ...] = ()
    delivery_notes_printed: bool = False
    goods_lines: int = 0
    from_verification: bool = False
    terms_lost: bool = False
    # M5: the verify node found a need uncited, and the retrieval loop has not run for what the steps established.
    retrieval_due: bool = False
    asked_by_controller: bool = False
    # M8: the lines whose factor is a remembered one, when the controller's request may be about the unit conversion.
    lines_with_remembered_factor: int = 0

    def fields(self) -> dict[str, Any]:
        return {
            "other_open_orders_covering_the_invoice": list(self.candidate_orders),
            "those_orders_give_one_result": self.candidates_agree,
            "lines_without_a_known_unit_factor": self.lines_without_unit_factor,
            "lines_short_of_their_receipts": self.lines_short_of_receipt,
            "unit_of_measure_terms_read": self.unit_terms_read,
            "amendment_terms_read": self.amendment_terms_read,
            "vendor_already_asked_about": list(self.asked_topics),
            "delivery_note_numbers_printed": self.delivery_notes_printed,
            "found_by_the_verify_node": self.from_verification,
            "terms_read_in_an_earlier_segment_are_gone": self.terms_lost,
            **({"retrieval_has_not_run_for_the_established_facts": True} if self.retrieval_due else {}),
            **({"asked_by_the_controller": True} if self.asked_by_controller else {}),
            **(
                {"lines_with_a_remembered_unit_factor": self.lines_with_remembered_factor}
                if self.lines_with_remembered_factor
                else {}
            ),
        }


@dataclass(frozen=True)
class Alternative:
    """One way to settle a mismatch; its id is what the reviser model answers with."""

    ident: str
    kind: AlternativeKind
    order: LedgerRef | None = None
    topic: DisputeTopic | None = None
    need: ExceptionCode | None = None
    adds: tuple[str, ...] = field(default=())
    # The dispute topics whose steps are not run again (recheck): the vendor has already answered them.
    skip: tuple[DisputeTopic, ...] = field(default=())
    whole_plan: bool = False

    def fields(self) -> dict[str, Any]:
        return {
            "id": self.ident,
            "kind": self.kind.value,
            "order": self.order,
            "topic": self.topic,
            "need": self.need,
            "adds_steps": list(self.adds),
        }


def alternatives(mismatch: MismatchRecord, plan: PlanVersion, diagnosis: Diagnosis) -> list[Alternative]:
    """The real alternatives for a mismatch, in a fixed order; parking for a person is always the last."""
    found: list[Alternative] = []
    predicate = mismatch.predicate
    failed = _step(plan, mismatch.step_index)
    if diagnosis.asked_by_controller:
        return _controller_alternatives(mismatch, plan, diagnosis)
    rerun = (failed.action.kind,) if failed is not None else ()
    if (
        mismatch.source == MismatchSource.WORLD_CHANGE or diagnosis.terms_lost or diagnosis.retrieval_due
    ) and failed is not None:
        # Evidence that is due needs no vendor: only the world or the terms that changed are asked about again.
        only_due = not (mismatch.source == MismatchSource.WORLD_CHANGE or diagnosis.terms_lost)
        skip = diagnosis.asked_topics if only_due else ()
        later = tuple(step.action.kind for step in _without(plan.steps[mismatch.step_index :], skip))
        found.append(Alternative("recheck", AlternativeKind.RECHECK, adds=later, skip=skip))
    if predicate in ORDER_PREDICATES:
        for number, order in enumerate(diagnosis.candidate_orders[:MAX_ORDER_ALTERNATIVES], start=1):
            adds = ("load_purchase_order", "load_receipts") if diagnosis.goods_lines else ("load_purchase_order",)
            found.append(Alternative(f"another_order_{number}", AlternativeKind.ANOTHER_ORDER, order=order, adds=adds))
        if DisputeTopic.SHIPMENT_QUANTITY not in diagnosis.asked_topics:
            # The vendor's shipment record names the order; the vendor finds it by a printed delivery note or by
            # its own invoice number.
            found.append(_dispute(DisputeTopic.SHIPMENT_QUANTITY, ("find_purchase_order",)))
    elif predicate in (Predicate.RECEIPTS_COVER_INVOICED_QUANTITY, Predicate.PAYABLE_COMPUTED) and (
        diagnosis.lines_without_unit_factor
    ):
        if not diagnosis.unit_terms_read:
            adds = ("fetch_terms", *rerun)
            found.append(
                Alternative(
                    "amended_terms", AlternativeKind.AMENDED_TERMS, need=ExceptionCode.UNIT_OF_MEASURE, adds=adds
                )
            )
        if DisputeTopic.UNIT_CONVERSION not in diagnosis.asked_topics:
            found.append(_dispute(DisputeTopic.UNIT_CONVERSION, rerun))
    elif predicate == Predicate.RECEIPTS_COVER_INVOICED_QUANTITY and diagnosis.lines_short_of_receipt:
        if diagnosis.delivery_notes_printed and DisputeTopic.SHIPMENT_QUANTITY not in diagnosis.asked_topics:
            found.append(_dispute(DisputeTopic.SHIPMENT_QUANTITY, rerun))
    elif (
        predicate in (Predicate.TERMS_CITED_AND_VERIFIED, Predicate.UNIT_PRICE_WITHIN_CONTRACT)
        and not diagnosis.amendment_terms_read
    ):
        # A reading is never given up for another one: the failed fetch-terms step stays after the new one.
        adds = ("fetch_terms", *rerun, *(("compute_payable",) if diagnosis.from_verification else ()))
        found.append(
            Alternative(
                "amended_terms", AlternativeKind.AMENDED_TERMS, need=ExceptionCode.SUPERSEDING_AMENDMENT, adds=adds
            )
        )
    if not diagnosis.from_verification and mismatch.source != MismatchSource.EVIDENCE_GAP:
        found.append(Alternative("accept_observed", AlternativeKind.ACCEPT_OBSERVED))
    found.append(Alternative("park_for_a_person", AlternativeKind.PARK_FOR_A_PERSON))
    return found


def asked_by_controller(state: CaseState, mismatch: MismatchRecord) -> bool:
    """Whether a mismatch is the controller's request for more evidence (desk.approvals.nodes.evidence_mismatch): an
    evidence gap on a more_evidence decision that cites that request alone, unlike a failed invariant, which cites
    the trace record of its verification."""
    seen = state.get("decision_seen")
    return (
        mismatch.source == MismatchSource.EVIDENCE_GAP
        and seen is not None
        and seen.outcome == "more_evidence"
        and mismatch.evidence_ids in ((), (mismatch.mismatch_id,), (seen.request_id,))
    )


def _repeatable(plan: PlanVersion) -> list[PlanStep]:
    """The steps that a run of the whole plan takes again: a vendor question keeps its answer and is not repeated."""
    return [step for step in plan.steps if step.action.kind != "open_vendor_dispute"]


def _controller_alternatives(mismatch: MismatchRecord, plan: PlanVersion, diagnosis: Diagnosis) -> list[Alternative]:
    kinds = tuple(step.action.kind for step in _repeatable(plan))
    found = [Alternative("recheck", AlternativeKind.RECHECK, adds=kinds, whole_plan=True)]
    read = {need for step in plan.steps if isinstance(step.action, FetchTerms) for need in step.action.needs}
    doubted = diagnosis.lines_with_remembered_factor > 0
    units = diagnosis.lines_without_unit_factor > 0 or doubted
    terms = mismatch.predicate in (Predicate.TERMS_CITED_AND_VERIFIED, Predicate.UNIT_PRICE_WITHIN_CONTRACT)
    need = ExceptionCode.UNIT_OF_MEASURE if units else ExceptionCode.SUPERSEDING_AMENDMENT if terms else None
    if doubted and not diagnosis.lines_without_unit_factor and need in read and terms:
        need = ExceptionCode.SUPERSEDING_AMENDMENT  # the plan read the unit terms already
    if need is not None and need not in read:
        found.append(
            Alternative(
                "amended_terms",
                AlternativeKind.AMENDED_TERMS,
                need=need,
                adds=("fetch_terms", *kinds),
                whole_plan=True,
            )
        )
    if units and DisputeTopic.UNIT_CONVERSION not in diagnosis.asked_topics:
        found.append(replace(_dispute(DisputeTopic.UNIT_CONVERSION, kinds), whole_plan=True))
    if (
        mismatch.predicate == Predicate.RECEIPTS_COVER_INVOICED_QUANTITY
        and diagnosis.lines_short_of_receipt
        and diagnosis.delivery_notes_printed
        and DisputeTopic.SHIPMENT_QUANTITY not in diagnosis.asked_topics
    ):
        found.append(replace(_dispute(DisputeTopic.SHIPMENT_QUANTITY, kinds), whole_plan=True))
    found.append(Alternative("park_for_a_person", AlternativeKind.PARK_FOR_A_PERSON))
    return found


def _dispute(topic: DisputeTopic, then: Sequence[str]) -> Alternative:
    return Alternative(
        f"vendor_dispute_{topic.value}",
        AlternativeKind.VENDOR_DISPUTE,
        topic=topic,
        adds=("open_vendor_dispute", *then),
    )


def _without(steps: Sequence[PlanStep], topics: Sequence[DisputeTopic]) -> list[PlanStep]:
    """The steps without the vendor disputes on the given topics."""
    return [s for s in steps if not (isinstance(s.action, OpenVendorDispute) and s.action.topic in topics)]


def _whole_plan(plan: PlanVersion, choice: Alternative, vendor: LedgerRef) -> list[PlanStep]:
    """Every step again. A read of the amended terms follows the plan's own reads, whose statements it supersedes; a
    vendor question comes first."""
    steps = _repeatable(plan)
    if choice.kind == AlternativeKind.AMENDED_TERMS and choice.need is not None:
        reads = [position for position, step in enumerate(steps) if step.action.kind == "fetch_terms"]
        after = reads[-1] + 1 if reads else 0
        steps.insert(after, make_step(0, FetchTerms(vendor_id=vendor.ledger_id, needs=(choice.need,))))
    elif choice.kind == AlternativeKind.VENDOR_DISPUTE and choice.topic is not None:
        steps.insert(0, make_step(0, OpenVendorDispute(topic=choice.topic)))
    return [step.model_copy(update={"index": position}) for position, step in enumerate(steps)]


def _step(plan: PlanVersion, index: int) -> PlanStep | None:
    return next((step for step in plan.steps if step.index == index), None)


class RevisionRefusedError(ValueError):
    """A revision that would break a rule of revisions (code-written message)."""


def build_revision(
    plan: PlanVersion,
    mismatch: MismatchRecord,
    choice: Alternative,
    *,
    vendor: LedgerRef,
    has_goods: bool,
) -> PlanVersion:
    """The revision that the chosen alternative makes, as version plan.version + 1.

    The steps before the failed one passed their postconditions and are kept unchanged; frozen_through is
    the index the revision resumes at. Parking for a person makes no version and is refused here.
    """
    if choice.kind == AlternativeKind.PARK_FOR_A_PERSON:
        raise RevisionRefusedError("parking for a person makes no plan version")
    if choice.whole_plan:
        return _version(plan, _whole_plan(plan, choice, vendor), 0, choice, mismatch)
    failed_at = mismatch.step_index
    failed = _step(plan, failed_at)
    if failed is None:
        raise RevisionRefusedError("the mismatch names no step of the plan in force")
    prefix = [step for step in plan.steps if step.index < failed_at]
    remaining = [step for step in plan.steps if step.index > failed_at]
    # Move actual parent steps, not just their actions: their expectations and fact citations travel with them.
    new: list[PlanStep]
    frozen = failed_at
    if choice.kind == AlternativeKind.ANOTHER_ORDER:
        if choice.order is None:
            raise RevisionRefusedError("another purchase order names no order")
        new = [make_step(0, LoadPurchaseOrder(po_number=choice.order.code))]
        if has_goods:
            new.append(make_step(0, LoadReceipts(po_number=choice.order.code)))
        new += [step for step in remaining if step.action.kind not in ORDER_STEPS]
    elif choice.kind == AlternativeKind.AMENDED_TERMS:
        if choice.need is None:
            raise RevisionRefusedError("amended terms names no need")
        new = [make_step(0, FetchTerms(vendor_id=vendor.ledger_id, needs=(choice.need,)))]
        if failed.action != new[0].action:
            new.append(failed)
        new += remaining
    elif choice.kind == AlternativeKind.VENDOR_DISPUTE:
        if choice.topic is None:
            raise RevisionRefusedError("a vendor dispute names no topic")
        new = [make_step(0, OpenVendorDispute(topic=choice.topic))]
        if mismatch.predicate in ORDER_PREDICATES:
            new.append(make_step(0, FindPurchaseOrder(vendor_id=vendor.ledger_id)))
            new += [step for step in remaining if step.action.kind not in ORDER_STEPS]
        else:
            new.append(failed)
            new += remaining
    elif choice.kind == AlternativeKind.RECHECK:
        new = [failed, *_without(remaining, choice.skip)]
    else:  # accept the observed state: the failed step stands with the observed value as its expectation
        expects = tuple(
            Postcondition(predicate=condition.predicate, expected=mismatch.observed)
            if condition.predicate == mismatch.predicate
            else condition
            for condition in failed.expects
        )
        kept = failed.model_copy(update={"expects": expects})
        rest = remaining
        if mismatch.predicate in ORDER_PREDICATES:
            rest = [step for step in remaining if step.action.kind != "load_receipts"]
        new = [kept, *rest]
        frozen = failed_at + 1
    steps = [*prefix, *(step.model_copy(update={"index": i}) for i, step in enumerate(new, start=failed_at))]
    return _version(plan, steps, frozen, choice, mismatch)


def _version(
    plan: PlanVersion, steps: list[PlanStep], frozen: int, choice: Alternative, mismatch: MismatchRecord
) -> PlanVersion:
    if not steps or steps[-1].action.kind != "compute_payable":
        raise RevisionRefusedError("a revision still ends with the payable step")
    return PlanVersion(
        version=plan.version + 1,
        steps=tuple(steps),
        parent_version=plan.version,
        frozen_through=frozen,
        revision_kind=REVISION_KINDS[choice.kind],
        caused_by=mismatch.mismatch_id,
    )


def frozen_prefix_kept(parent: PlanVersion, child: PlanVersion, failed_at: int) -> bool:
    """Whether the child keeps every step of the parent before the failed one unchanged (check T-PLAN-14)."""
    kept = [step for step in parent.steps if step.index < failed_at]
    return list(child.steps[: len(kept)]) == kept


def plan_diff(parent: PlanVersion | None, child: PlanVersion) -> dict[str, Any]:
    """The diff of a version from its parent: steps kept, removed and added, and changed expectations."""
    if parent is None:
        return {"kept": [], "removed": [], "added": [step_record(step) for step in child.steps], "expectations": []}
    before = {step.index: step for step in parent.steps}
    after = {step.index: step for step in child.steps}
    kept, removed, added, expectations = [], [], [], []
    changed_refs, retained_refs = [], []
    for index in sorted(before.keys() | after.keys()):
        old, new = before.get(index), after.get(index)
        if old is not None and new is not None and old.action == new.action:
            if old == new:
                kept.append(index)
            if old.memory_refs != new.memory_refs:
                changed_refs.append(
                    {
                        "index": index,
                        "kind": new.action.kind,
                        "from": list(map(str, old.memory_refs)),
                        "to": list(map(str, new.memory_refs)),
                    }
                )
            elif new.memory_refs:
                retained_refs.append(step_record(new))
            if old.expects != new.expects:
                expectations.append(
                    {
                        "index": index,
                        "kind": new.action.kind,
                        "from": [c.model_dump(mode="json") for c in old.expects],
                        "to": [c.model_dump(mode="json") for c in new.expects],
                    }
                )
            continue
        if old is not None:
            removed.append(step_record(old))
        if new is not None:
            added.append(step_record(new))
    return {
        "kept": kept,
        "removed": removed,
        "added": added,
        "expectations": expectations,
        **({"memory_refs": changed_refs} if changed_refs else {}),
        **({"retained_memory_refs": retained_refs} if retained_refs else {}),
    }
