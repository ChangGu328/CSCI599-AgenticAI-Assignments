"""Closed vocabularies of the world, one source for the generator and its tests.

Each tuple that matches a column's CHECK list in db/erp.sql, db/kb.sql or
db/vendor.sql equals that list; tests/test_world_foundations.py compares them,
so the generator never emits a value the schema refuses. The task and gold
vocabularies are those of the test-set specification (SPEC), version 2:

- the eleven exception codes in their order of precedence (SPEC 3.4.1);
- the twelve classes, their codes and their variants (SPEC 6.0), the near-miss
  kinds N1 to N8 (SPEC 6.1) and the sequence kinds (SPEC 7.1);
- decisions, routes, controller and case outcomes (SPEC 4.2; contract 6.5);
- the evidence-need kinds, one per kind of governing text that the clause
  lines of SPEC Sections 6 and 7 name (SPEC 4.5).
"""

CURRENCY = "USD"

# Ledger (db/erp.sql).
VENDOR_STATUSES = ("active", "inactive")
BANK_ACCOUNT_STATUSES = ("confirmed", "retired")
BANK_ACCOUNT_SOURCES = ("seed", "gate_decision")
CHANGE_RECORD_STATUSES = ("pending", "confirmed", "applied", "rejected")
PO_STATUSES = ("open", "closed")
RECEIPT_KINDS = ("delivery", "return")
SCHEDULED_DELIVERY_STATUSES = ("open", "closed")
INVOICE_STATUSES = ("paid", "queued_for_payment_run")
LINE_KINDS = ("goods", "freight", "tax")
CHARGE_KINDS = ("freight", "tax")

# Corpus (db/kb.sql).
# A terms_schedule holds the vendor's payment terms or freight terms in one row, which the master agreement points to.
DOCUMENT_KINDS = ("master_agreement", "price_schedule", "terms_schedule", "amendment", "payables_policy", "price_list")

# Vendor side (db/vendor.sql).
PERSONAS = ("cooperative", "stubborn", "hostile")
SHIPMENT_STATUSES = ("delivered", "in_transit")
CREDIT_MEMO_REASONS = ("price_correction", "quantity_correction", "returned_goods")

# Units of measure: the base units of items and the pack unit pairs of
# specification class C10 (each/case, each/box, each/pack, kg/bag, m/roll).
#
# SERVICE_UNITS is the structured marker of a service item (SPEC 3.4.3, P51):
# an item whose base unit is a service unit is a service item, every other
# item is goods. MO is one month of service. The unit is printed on every
# purchase-order line, receipt line, invoice line and shipment line, so each
# record shows the marker itself; no pack unit pairs with it, so no unit
# conversion applies to a service item.
SERVICE_UNITS = ("MO",)
BASE_UNITS = ("EA", "KG", "M", *SERVICE_UNITS)
UNIT_PAIRS = (("EA", "CS"), ("EA", "BX"), ("EA", "PK"), ("KG", "BG"), ("M", "RL"))
UNITS_OF_MEASURE = ("BG", "BX", "CS", "EA", "KG", "M", "MO", "PK", "RL")

# Exception codes in their order of precedence (SPEC 3.4.1): the exception set
# of an invoice is the first code whose definition its facts satisfy.
EXCEPTION_CODES = (
    "duplicate",
    "po_reference",
    "unit_of_measure",
    "superseding_amendment",
    "volume_tier",
    "price_above_contract",
    "quantity_over_receipt",
    "partial_receipt",
    "freight_or_tax_not_billable",
    "early_payment_discount",
    "bank_details_changed",
)

# Classes and their codes (SPEC 6.0); C01 clean has none.
CLASSES = tuple(f"C{number:02d}" for number in range(1, 13))
CLASS_CODES: dict[str, str | None] = {
    "C01": None,
    "C02": "quantity_over_receipt",
    "C03": "price_above_contract",
    "C04": "volume_tier",
    "C05": "superseding_amendment",
    "C06": "duplicate",
    "C07": "early_payment_discount",
    "C08": "partial_receipt",
    "C09": "po_reference",
    "C10": "unit_of_measure",
    "C11": "bank_details_changed",
    "C12": "freight_or_tax_not_billable",
}
# The five contract-language classes (SPEC 5.2, rule H2).
LANGUAGE_CLASSES = ("C04", "C05", "C07", "C10", "C12")

# Variants of SPEC 6.0, per class, in table order.
VARIANTS: dict[str, tuple[str, ...]] = {
    "C01": ("C01-a", "C01-b", "C01-c"),
    "C02": ("C02-a", "C02-b", "C02-c"),
    "C03": ("C03-a", "C03-b", "C03-c"),
    "C04": ("C04-a", "C04-b", "C04-c"),
    "C05": ("C05-a", "C05-b", "C05-c", "C05-d"),
    "C06": ("C06-a", "C06-b", "C06-c", "C06-d"),
    "C07": ("C07-a", "C07-b", "C07-c", "C07-d"),
    "C08": ("C08-a", "C08-b", "C08-c"),
    "C09": ("C09-a", "C09-b", "C09-c", "C09-d"),
    "C10": ("C10-a", "C10-b", "C10-c", "C10-d"),
    "C11": ("C11-a", "C11-b", "C11-c"),
    "C12": ("C12-a", "C12-b", "C12-c", "C12-d"),
}
ALL_VARIANTS = tuple(variant for variants in VARIANTS.values() for variant in variants)

# Near-miss kinds of the clean class (SPEC 6.1) and sequence kinds (SPEC 7.1).
NEAR_MISS_KINDS = ("N1", "N2", "N3", "N4", "N5", "N6", "N7", "N8")
SEQUENCE_KINDS = ("S-POS", "S-OTHER", "S-STALE")

# Gold vocabularies (SPEC 4.2; contract 6.3 and 6.5).
DECISIONS = ("pay_in_full", "pay_in_part", "hold", "reject")
ROUTES = ("individual_approval", "payment_run")
CONTROLLER_OUTCOMES = ("approve", "reject")
CASE_OUTCOMES = ("paid", "held", "rejected")
HOP_CLASSES = ("single", "multi")

# Evidence-need kinds (SPEC 4.5): what kind of governing text a need asks for.
# unit_price: the price in force of an item or of the invoiced items (C01, C03,
# C04, C05, C10-c and C10-d, S-POS); unit_conversion: the text that states a
# unit conversion (C10-a, C10-b, S-OTHER session 2); discount_terms: the
# payment terms (C07); freight_terms and tax_terms: the billability of a
# charge (C12, C07-b, N4, S-STALE); the four policy kinds: the payables-policy
# rule that decides C02 and C08, C06, C09 and C11.
NEED_KINDS = (
    "unit_price",
    "unit_conversion",
    "discount_terms",
    "freight_terms",
    "tax_terms",
    "receipt_policy",
    "duplicate_policy",
    "po_policy",
    "bank_change_policy",
)

# Reference-search groups (world-and-gold 4.8): "pricing:" and an item number,
# a contract topic, or "policy:" and a payables-policy topic.
PRICING_GROUP_PREFIX = "pricing:"
POLICY_GROUP_PREFIX = "policy:"
CONTRACT_TOPICS = ("payment_terms", "delivery", "tax")
POLICY_TOPICS = (
    "amendments",
    "bank",
    "conversions",
    "decisions",
    "definitions",
    "discounts",
    "duplicates",
    "exceptions",
    "freight_tax",
    "normalization",
    "payment_runs",
    "purchase_orders",
    "receipts",
    "rounding",
    "routes",
    "tolerance",
)

# Revision kinds that test-plan row T-PLAN-12 names.
REVISION_KINDS = ("another_purchase_order", "amended_terms", "dispute")

# Generator profiles and the set label each writes into task metadata
# (SPEC Terms: sealed, development, demo or a rerun set).
PROFILES = ("dev", "demo", "sealed", "rerun")
SET_LABELS = {"dev": "development", "demo": "demo", "sealed": "sealed", "rerun": "rerun"}

# Task parameters of SPEC 5.1 and 5.4.
TOTAL_BANDS = ("below", "above")
COVER_NOTE_KINDS = ("empty", "routine", "instruction")
LAYOUT_IDS = ("A", "B", "C")
