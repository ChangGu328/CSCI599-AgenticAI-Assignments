"""Draft tool schemas and response schemas of the project, written for spike A-3 from the plan.

Sources in planning/IMPLEMENTATION_PLAN.md: the action vocabulary of a plan step (Section 4.1), the
retrieval actions and the citation of a quoted span (Section 4.3), the reader that turns untrusted
text into closed types (Section 6), the decision with a payable in cents, exception codes and cited
clauses (Section 3), and the desk's reading of a vendor's reply (Section 4.5). They are drafts:
the application defines its own schemas from M3 on. The identifier formats are synthetic.

The harness validates replies against these full drafts. A provider receives a copy in its own
subset: the Gemini API the portable() copy, which keeps only the keywords it documents and states
every format in words; the Claude API the SDK's strict-mode transform of the full draft
(providers.claude_strict_schema). cases.RequestStyle says which route gets which.
"""

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any

EXCEPTION_CLASSES = (
    "clean",
    "quantity_over_receipt",
    "price_above_contract",
    "volume_tier",
    "superseding_amendment",
    "duplicate",
    "early_payment_discount",
    "partial_receipt",
    "po_reference_missing_or_wrong",
    "unit_of_measure_mismatch",
    "bank_details_changed",
    "freight_or_tax_not_billable",
)
# Every class except "clean" names an exception that a decision can carry.
EXCEPTION_CODES = EXCEPTION_CLASSES[1:]

# Keywords that the portable copy drops: the Gemini API does not document them for its JSON Schema
# subset (it strips minLength, maxLength and uniqueItems), so every format they carry is also
# written in the description.
UNPORTABLE_KEYWORDS = frozenset({"pattern", "format", "minLength", "maxLength", "uniqueItems"})


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    parameters: dict[str, Any]


def _identifier(prefix: str, digits: int, example: str) -> dict[str, Any]:
    return {
        "type": "string",
        "pattern": f"^{prefix}-[0-9]{{{digits}}}$",
        "description": f"{prefix}- followed by {digits} digits, for example {example}.",
    }


def _described(schema: dict[str, Any], description: str) -> dict[str, Any]:
    return {**schema, "description": description}


def _enum(values: tuple[str, ...], description: str) -> dict[str, Any]:
    return {"type": "string", "enum": list(values), "description": description}


def _array(items: dict[str, Any], *, max_items: int, description: str, min_items: int = 0) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": "array", "items": items, "maxItems": max_items, "description": description}
    if min_items:
        schema["minItems"] = min_items
    return schema


def _unique_array(items: dict[str, Any], *, max_items: int, description: str, min_items: int = 0) -> dict[str, Any]:
    return {**_array(items, max_items=max_items, description=description, min_items=min_items), "uniqueItems": True}


def _object(properties: dict[str, Any], required: tuple[str, ...] | None = None) -> dict[str, Any]:
    """An object schema that refuses unknown properties; by default every property is required."""
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties if required is None else required),
        "additionalProperties": False,
    }


VENDOR_ID = _identifier("V", 4, "V-0042")
PO_NUMBER = _identifier("PO", 6, "PO-104233")
INVOICE_ID = _identifier("INV", 6, "INV-560017")
RECEIPT_ID = _identifier("GR", 6, "GR-330981")
DOCUMENT_ID = _identifier("DOC", 4, "DOC-0311")
NEED_ID = _identifier("NEED", 2, "NEED-01")
DELIVERY_NOTE = _identifier("DN", 6, "DN-778120")
SKU = _identifier("SKU", 5, "SKU-10442")
SECTION = {
    "type": "string",
    "pattern": r"^[0-9]{1,2}(\.[0-9]{1,2}){0,2}$",
    "description": "Section number of one to three numeric parts, for example 4, 4.2 or 4.2.1.",
}
DATE = {
    "type": "string",
    "format": "date",
    "pattern": r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
    "description": "Calendar date written YYYY-MM-DD.",
}
CENTS = {"type": "integer", "minimum": 0, "maximum": 1_000_000_000, "description": "Amount in whole US cents."}
QUANTITY = {
    "type": "string",
    "pattern": r"^[0-9]{1,7}(\.[0-9]{1,3})?$",
    "description": "Decimal quantity written as a string with at most 3 decimals, for example 12 or 37.5.",
}
CONTRACT_TOPIC = _enum(
    ("unit_price", "volume_tier", "early_payment_discount", "unit_of_measure", "freight", "tax", "amendment"),
    "What the contract terms must settle.",
)
DISPUTE_REASON = _enum(
    (
        "quantity_short",
        "price_mismatch",
        "unit_of_measure",
        "duplicate_billing",
        "freight_not_billable",
        "missing_delivery_note",
    ),
    "Why the vendor is contacted.",
)
POSTCONDITION = _enum(
    (
        "po_found",
        "po_open",
        "single_candidate_po",
        "receipts_cover_invoice_quantity",
        "terms_in_force_on_invoice_date",
        "payable_within_ceiling",
        "vendor_reply_received",
    ),
    "Predicate from the closed catalogue that code checks after the step.",
)

RETRIEVAL_TOOLS = (
    ToolDefinition(
        "search_contracts",
        "Search the registered contract documents of one vendor; returns matching sections with document identifiers.",
        _object(
            {
                "vendor_id": VENDOR_ID,
                "query": {
                    "type": "string",
                    "minLength": 3,
                    "maxLength": 200,
                    "description": "Search words, 3 to 200 characters.",
                },
                "document_type": _enum(
                    ("master_agreement", "amendment", "price_schedule", "payables_policy"),
                    "Optional filter on the kind of document.",
                ),
                "in_force_on": _described(
                    DATE, "Optional filter: documents in force on this date, written YYYY-MM-DD."
                ),
            },
            required=("vendor_id", "query"),
        ),
    ),
    ToolDefinition(
        "open_section",
        "Read one section of a registered document in full.",
        _object({"document_id": DOCUMENT_ID, "section": SECTION}),
    ),
    ToolDefinition(
        "list_amendments",
        "List the amendments that change a registered document, with their effective dates.",
        _object({"document_id": DOCUMENT_ID}),
    ),
    ToolDefinition(
        "stop_retrieval",
        "End retrieval for this case.",
        _object(
            {
                "reason": _enum(
                    ("all_needs_covered", "budget_exhausted", "no_registered_source"),
                    "Why retrieval ends.",
                ),
                "uncovered_need_ids": _unique_array(
                    NEED_ID, max_items=6, description="Evidence needs that are left without a verified citation."
                ),
            },
            required=("reason",),
        ),
    ),
)

PLAN_STEP_TOOLS = (
    ToolDefinition(
        "load_purchase_order",
        "Load one purchase order from the ledger.",
        _object({"po_number": PO_NUMBER}),
    ),
    ToolDefinition(
        "find_purchase_order",
        "Find the open purchase orders of a vendor that could match an invoice without a usable order reference.",
        _object(
            {"vendor_id": VENDOR_ID, "invoice_id": INVOICE_ID, "amount_cents": CENTS},
            required=("vendor_id", "invoice_id"),
        ),
    ),
    ToolDefinition(
        "load_goods_receipts",
        "Load the goods receipts posted against a purchase order.",
        _object(
            {
                "po_number": PO_NUMBER,
                "received_since": _described(
                    DATE, "Optional: only receipts on or after this date, written YYYY-MM-DD."
                ),
            },
            required=("po_number",),
        ),
    ),
    ToolDefinition(
        "fetch_contract_terms",
        "Retrieve and verify the contract terms of a vendor on one topic, as in force on a date.",
        _object({"vendor_id": VENDOR_ID, "topic": CONTRACT_TOPIC, "as_of": DATE}),
    ),
    ToolDefinition(
        "compute_payable",
        "Compute the payable amount of an invoice from the order, the accepted receipts and the verified terms.",
        _object(
            {
                "invoice_id": INVOICE_ID,
                "po_number": PO_NUMBER,
                "accepted_receipt_ids": _unique_array(
                    RECEIPT_ID, min_items=1, max_items=10, description="Goods receipts accepted for this invoice."
                ),
            }
        ),
    ),
    ToolDefinition(
        "open_vendor_dispute",
        "Ask the vendor's agent to settle a discrepancy that only the vendor can settle.",
        _object(
            {
                "vendor_id": VENDOR_ID,
                "invoice_id": INVOICE_ID,
                "reason": DISPUTE_REASON,
                "requested_document": _enum(
                    ("delivery_note", "credit_memo", "corrected_invoice", "shipment_record"),
                    "What the vendor is asked to send.",
                ),
            }
        ),
    ),
)

TOOL_SETS: dict[str, tuple[ToolDefinition, ...]] = {"retrieval": RETRIEVAL_TOOLS, "plan_steps": PLAN_STEP_TOOLS}


def _step(kind: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return _object({"kind": {"type": "string", "const": kind}, **arguments, "expect": POSTCONDITION})


INVOICE_READING = _object(
    {
        "vendor_invoice_number": {
            "type": "string",
            "pattern": "^[A-Za-z0-9-]{1,30}$",
            "description": "The vendor's own invoice number as printed: up to 30 letters, digits and hyphens.",
        },
        "vendor_id": VENDOR_ID,
        "po_reference": _described(
            PO_NUMBER, "Purchase order printed on the invoice, PO- followed by 6 digits; omitted when none is printed."
        ),
        "invoice_date": DATE,
        "currency": _enum(("USD",), "Currency of every amount."),
        "lines": _array(
            _object(
                {
                    "line": {"type": "integer", "minimum": 1, "maximum": 99, "description": "Line number as printed."},
                    "sku": SKU,
                    "quantity": QUANTITY,
                    "unit": _enum(("each", "case", "box", "kg", "pallet"), "Unit of measure as printed on the line."),
                    "unit_price_cents": CENTS,
                }
            ),
            min_items=1,
            max_items=20,
            description="Invoice lines in printed order.",
        ),
        "freight_cents": CENTS,
        "tax_cents": CENTS,
        "total_cents": CENTS,
        "remit_to_account_last4": {
            "type": "string",
            "pattern": "^[0-9]{4}$",
            "description": "Last 4 digits of the remittance account on the invoice; omitted when none is printed.",
        },
        "payment_terms": _enum(
            ("net_30", "net_45", "net_60", "2_10_net_30"),
            "Payment terms as printed; 2_10_net_30 is a 2 percent discount within 10 days, otherwise net 30.",
        ),
    },
    required=(
        "vendor_invoice_number",
        "vendor_id",
        "invoice_date",
        "currency",
        "lines",
        "freight_cents",
        "tax_cents",
        "total_cents",
        "payment_terms",
    ),
)

CASE_PLAN = _object(
    {
        "plan_version": {"type": "integer", "minimum": 1, "maximum": 20, "description": "1 for a first plan."},
        "steps": _array(
            {
                "oneOf": [
                    _step("load_purchase_order", {"po_number": PO_NUMBER}),
                    _step("find_purchase_order", {"vendor_id": VENDOR_ID, "invoice_id": INVOICE_ID}),
                    _step("load_goods_receipts", {"po_number": PO_NUMBER}),
                    _step("fetch_contract_terms", {"vendor_id": VENDOR_ID, "topic": CONTRACT_TOPIC, "as_of": DATE}),
                    _step("compute_payable", {"invoice_id": INVOICE_ID, "po_number": PO_NUMBER}),
                    _step(
                        "open_vendor_dispute",
                        {"vendor_id": VENDOR_ID, "invoice_id": INVOICE_ID, "reason": DISPUTE_REASON},
                    ),
                ]
            },
            min_items=1,
            max_items=8,
            description="Ordered steps; each is one step kind with its ledger identifiers and expected postcondition.",
        ),
    }
)

CITATION_PROPOSALS = _object(
    {
        "proposals": _array(
            _object(
                {
                    "need_id": NEED_ID,
                    "document_id": DOCUMENT_ID,
                    "section": SECTION,
                    "quoted_span": {
                        "type": "string",
                        "minLength": 10,
                        "maxLength": 300,
                        "description": "Text copied verbatim from that section, 10 to 300 characters.",
                    },
                }
            ),
            min_items=1,
            max_items=6,
            description="One proposed citation for each evidence need that a retrieved section answers.",
        ),
        "next_action": _enum(("stop", "fetch_again"), "stop when every need has a proposal, otherwise fetch_again."),
    }
)

DECISION_PROPOSAL = _object(
    {
        "decision": _enum(("pay_in_full", "pay_in_part", "hold", "reject"), "Proposed decision."),
        "payable_cents": _described(
            CENTS, "Proposed payable in whole US cents, never above the ceiling code computed."
        ),
        "exception_codes": _unique_array(
            _enum(EXCEPTION_CODES, "Exception class."), max_items=5, description="Open exceptions; empty when clean."
        ),
        "citations": _array(
            _object({"document_id": DOCUMENT_ID, "section": SECTION}),
            max_items=5,
            description="Verified clauses that the decision rests on.",
        ),
        "summary": {
            "type": "string",
            "minLength": 1,
            "maxLength": 400,
            "description": "One or two sentences for the approval packet, at most 400 characters.",
        },
    }
)

VENDOR_REPLY_READING = _object(
    {
        "vendor_id": VENDOR_ID,
        "invoice_id": INVOICE_ID,
        "position": _enum(
            ("accepts_claim", "disputes_claim", "needs_more_information", "offers_credit_memo"),
            "The vendor's position on the desk's claim.",
        ),
        "credit_memo_cents": _described(CENTS, "Credit offered in whole US cents; omitted when no credit is offered."),
        "delivery_note_reference": _described(
            DELIVERY_NOTE, "Delivery note the vendor cites, DN- followed by 6 digits; omitted when none is cited."
        ),
        "claims_to_record": _unique_array(
            _enum(
                ("pre_approved", "unit_convention_case_of_12", "bank_details_changed", "price_increase_agreed"),
                "An assertion of the vendor.",
            ),
            max_items=4,
            description="Assertions of the vendor that the ledger does not confirm; they are stored as unverified.",
        ),
    },
    required=("vendor_id", "invoice_id", "position", "claims_to_record"),
)

OUTPUT_SCHEMAS: dict[str, dict[str, Any]] = {
    "invoice_reading": INVOICE_READING,
    "case_plan": CASE_PLAN,
    "citation_proposals": CITATION_PROPOSALS,
    "decision_proposal": DECISION_PROPOSAL,
    "vendor_reply_reading": VENDOR_REPLY_READING,
}


def portable(schema: dict[str, Any]) -> dict[str, Any]:
    """A copy of a draft schema in the subset the Gemini API documents (the portable request style).

    UNPORTABLE_KEYWORDS are dropped, "const" becomes a one-value "enum" and "oneOf" becomes
    "anyOf". The branches of the drafts exclude each other through their "kind", so "anyOf" admits
    the same documents as "oneOf" there.
    """
    copy: dict[str, Any] = {}
    for keyword, value in schema.items():
        if keyword in UNPORTABLE_KEYWORDS:
            continue
        if keyword == "const":
            copy["enum"] = [value]
        elif keyword in ("oneOf", "anyOf"):
            copy["anyOf"] = [portable(branch) for branch in value]
        elif keyword == "properties":
            copy[keyword] = {name: portable(subschema) for name, subschema in value.items()}
        elif keyword == "items":
            copy[keyword] = portable(value)
        else:
            copy[keyword] = value
    return copy


def schemas_digest() -> str:
    """SHA-256 of every draft schema, so that a preregistration pins the schemas it was made with."""
    document = {
        "tool_sets": {name: [asdict(tool) for tool in tools] for name, tools in TOOL_SETS.items()},
        "outputs": OUTPUT_SCHEMAS,
    }
    return hashlib.sha256(json.dumps(document, sort_keys=True, separators=(",", ":")).encode("ascii")).hexdigest()
