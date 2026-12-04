"""The vendor contact's view of the thin agent's case work (desk.agent), and the vendor facts for its rules.

AgentDisputeLedger implements desk.vendors.contact.DisputeLedger over desk.agent.services.AgentContext:

- the vendor code is read from erp.vendors by the case's vendor id (a ledger row), never from the invoice's
  printed text;
- the candidate orders are the printed order when it covers the invoice, else every open order of the vendor
  that does (class C09-c), also when they give one result: the vendor's record may name any of them. A unit
  dispute is about the order that the plan established (an order step before the dispute step), when it did;
- the lines of a unit-conversion dispute are the invoice lines whose billed unit differs from the order
  line's unit and for which neither the contract nor the ledger gives a factor (class C10-c);
- the ledger answers are the purchase-order numbers of the candidates, the delivery-note numbers of their
  goods receipts and the vendor's part numbers of the invoice's items;
- a stop or a model call is passed to the agent's own budget and park reason.

vendor_record_facts turns the accepted evidence rows of cases.vendor_evidence into VendorRecordFacts, which
the payable rules (desk.agent.assess) read: the order a vendor's shipment record names and the pack factor a
vendor's shipment line states. accept_facts has already checked both against the ledger.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from servicekit.pg import Database

from ..state import CaseState, DisputeTopic, ParkReason
from .facts import PackFactor, ShipmentOrderFact, facts_from_data

if TYPE_CHECKING:
    from ..agent.assess import VendorRecordFacts
    from ..agent.services import AgentContext


def vendor_record_facts(rows: Sequence[Mapping[str, Any]]) -> VendorRecordFacts:
    """The vendor facts of a case from its accepted evidence rows (topic and facts as stored)."""
    from ..agent.assess import VendorRecordFacts

    orders: list[str] = []
    factors: dict[tuple[str, str], int] = {}
    for row in rows:
        facts = row.get("facts") or {}
        if row.get("topic") == DisputeTopic.SHIPMENT_QUANTITY.value:
            named = sorted({str(item["buyer_po_number"]) for item in facts.get("shipments") or []})
            if len(named) == 1:
                orders.append(named[0])
        elif row.get("topic") == DisputeTopic.UNIT_CONVERSION.value:
            for item in facts.get("conversions") or []:
                if item.get("units_per_pack") is not None:
                    factors[(str(item["item_number"]), str(item["uom"]))] = int(item["units_per_pack"])
    return VendorRecordFacts(named_orders=tuple(dict.fromkeys(orders)), pack_factors=factors)


class AgentDisputeLedger:
    def __init__(self, context: AgentContext, database: Database | None) -> None:
        self._context = context
        self._database = database

    def vendor_code(self, state: CaseState) -> str | None:
        if self._database is None or state.get("vendor_id") is None:
            return None
        with self._database.connect() as conn:
            row = conn.execute(
                "SELECT vendor_code FROM erp.vendors WHERE vendor_id = %s", (state["vendor_id"],)
            ).fetchone()
        return str(row["vendor_code"]) if row else None

    def _established(self, state: CaseState) -> Any:
        """The order that the plan's own steps established. A process that resumes at the dispute step has run no
        step, so the order is read from the plan: the last order it loads before the dispute step."""
        work = self._context.work(state)
        if work.order_step_ran and work.order is not None:
            return work.order
        plans = state.get("plans") or []
        done = state.get("next_step", 0)
        loaded = [
            step.action.po_number
            for step in (plans[-1].steps if plans else ())
            if step.index < done and step.action.kind == "load_purchase_order"
        ]
        return self._context.order_of(state, str(loaded[-1])) if loaded else None

    def _candidates(self, state: CaseState, topic: DisputeTopic) -> list[Any]:
        rules = self._context.rules(state, self._context.work(state).terms).rules
        if topic == DisputeTopic.UNIT_CONVERSION:
            established = self._established(state)
            if established is not None:
                return [established]
        cited = rules.cited_order()
        if cited is not None and rules.matches(cited):
            return [cited]
        return self._context.covering_orders(state)

    def candidate_orders(self, state: CaseState, topic: DisputeTopic) -> Sequence[str]:
        return [order.po_number for order in self._candidates(state, topic)]

    def dispute_lines(self, state: CaseState, topic: DisputeTopic) -> Sequence[tuple[str, str]]:
        if topic != DisputeTopic.UNIT_CONVERSION:
            return []
        rules = self._context.rules(state, self._context.work(state).terms)
        units = {line.line_number: str(line.unit) for line in state["facts"].lines}
        lines: list[tuple[str, str]] = []
        remembered_lines: list[tuple[str, str]] = []
        compared = [line for order in self._candidates(state, topic) for line in rules.compare(order)]
        for assessed in compared:
            # A factor remembered from an earlier case (M8) that reconciles is asked about only when it is the reason of
            # the dispute (the controller's doubt): then the vendor's own record can replace it. Beside lines without
            # any factor it would be one more question the vendor may not be able to answer.
            if not assessed.unit_differs or assessed.item_number is None:
                continue
            wanted = lines if assessed.factor is None else remembered_lines if assessed.from_memory else None
            pair = (assessed.item_number, units[assessed.line_number])
            if wanted is not None and pair not in wanted:
                wanted.append(pair)
        return lines or remembered_lines

    def ledger_answers(self, state: CaseState, topic: DisputeTopic) -> Mapping[str, Sequence[str]]:
        book = self._context.book(state)
        candidates = self._candidates(state, topic)
        order_lines = {line.po_line_id for order in candidates for line in order.lines}
        notes = sorted({receipt.delivery_note_number for receipt in book.receipts if receipt.po_line_id in order_lines})
        invoiced = {str(line.item_number) for line in state["facts"].lines if line.item_number is not None}
        parts = sorted(
            {item.vendor_part_number for item in book.items if item.item_number in invoiced and item.vendor_part_number}
        )
        return {
            "purchase_order": [order.po_number for order in candidates],
            "delivery_note": notes,
            "vendor_part_number": parts,
        }

    def stop(self, state: CaseState, reason: ParkReason, detail: str) -> None:
        self._context.stop(state, reason, detail)

    def admit_model_call(self, state: CaseState) -> None:
        self._context.admit_model_call(state)

    def charge_model(self, state: CaseState, calls: int, tokens: int) -> None:
        self._context.charge_model(state, calls, tokens)

    def evidence_changed(self, state: CaseState) -> None:
        """Accepted vendor facts change the rules' inputs: the case's assessment is computed again."""
        self._context.vendor_evidence_changed(state)


def case_vendor_facts(database: Database | None, case_id: uuid.UUID | None) -> VendorRecordFacts:
    """The accepted vendor facts of a case, read as desk_rw; none without a database or a case."""
    from ..agent.assess import VendorRecordFacts

    if database is None or case_id is None:
        return VendorRecordFacts()
    with database.connect() as conn:
        rows = conn.execute(
            "SELECT topic, facts FROM cases.vendor_evidence WHERE case_id = %s AND accepted ORDER BY created_at",
            (case_id,),
        ).fetchall()
    return vendor_record_facts([{"topic": row["topic"], "facts": row["facts"]} for row in rows])


def accepted_reply_facts(database: Database | None, case_id: uuid.UUID | None) -> list[PackFactor | ShipmentOrderFact]:
    """The accepted vendor facts of a case as closed records: each pack factor a vendor's shipment line stated
    and each order a vendor's shipment record named (the shape M4's planning facts read)."""
    if database is None or case_id is None:
        return []
    with database.connect() as conn:
        rows = conn.execute(
            "SELECT topic, facts FROM cases.vendor_evidence WHERE case_id = %s AND accepted ORDER BY created_at",
            (case_id,),
        ).fetchall()
    found: list[PackFactor | ShipmentOrderFact] = []
    for row in rows:
        facts = facts_from_data({"countersign": "evidence/1", **dict(row["facts"])})
        found.extend(factor for factor in facts.conversions if factor.units_per_pack is not None)
        found.extend(
            ShipmentOrderFact(delivery_note_number=record.delivery_note_number, buyer_po_number=record.buyer_po_number)
            for record in facts.shipments
        )
    return found
