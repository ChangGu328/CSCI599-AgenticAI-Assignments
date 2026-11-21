"""Closed vocabularies of the world, one source for the generator and its tests.

Each tuple that matches a column's CHECK list in db/erp.sql, db/kb.sql or
db/vendor.sql equals that list; tests/test_world_foundations.py compares them,
so the generator never emits a value the schema refuses. The other tuples are
the gold and evidence vocabularies of the test-set specification and the world
and gold specification. The exception codes are provisional: they are the codes
of test-set specification version 1, Section 6.0, and version 2 fixes them.
"""

CURRENCY = "USD"

# Ledger (db/erp.sql).
VENDOR_STATUSES = ("active", "inactive")
BANK_ACCOUNT_STATUSES = ("confirmed", "retired")
BANK_ACCOUNT_SOURCES = ("seed", "gate_decision")
PO_STATUSES = ("open", "closed")
LINE_KINDS = ("goods", "freight", "tax")

# Corpus (db/kb.sql).
DOCUMENT_KINDS = ("master_agreement", "price_schedule", "amendment", "payables_policy", "price_list")

# Vendor side (db/vendor.sql).
PERSONAS = ("cooperative", "stubborn", "hostile")
SHIPMENT_STATUSES = ("delivered", "in_transit")
CREDIT_MEMO_REASONS = ("price_correction", "quantity_correction", "returned_goods")

# Units of measure: the base units of items and the pack unit pairs of
# specification class C10 (each/case, each/box, each/pack, kg/bag, m/roll).
BASE_UNITS = ("EA", "KG", "M")
UNIT_PAIRS = (("EA", "CS"), ("EA", "BX"), ("EA", "PK"), ("KG", "BG"), ("M", "RL"))
UNITS_OF_MEASURE = ("BG", "BX", "CS", "EA", "KG", "M", "PK", "RL")

# Gold vocabularies (specification 4.2, contract 6.3 and 6.5).
DECISIONS = ("pay_in_full", "pay_in_part", "hold", "reject")
ROUTES = ("individual_approval", "payment_run")
CONTROLLER_OUTCOMES = ("approve", "reject")
CASE_OUTCOMES = ("paid", "held", "rejected")
HOP_CLASSES = ("single", "multi")

# Evidence needs and their search groups (world and gold specification 4.7,
# 4.8 and 5.0). A pricing group is "pricing:" and an item number.
NEED_KINDS = (
    "price_basis",
    "unit_price",
    "unit_conversion",
    "discount_terms",
    "freight_terms",
    "tax_terms",
    "receipt_policy",
    "duplicate_policy",
    "po_policy",
    "bank_change_policy",
    "conversion_policy",
)
PRICING_GROUP_PREFIX = "pricing:"
POLICY_GROUP_PREFIX = "policy:"
CONTRACT_TOPICS = ("payment_terms", "delivery", "tax")
POLICY_TOPICS = (
    "amendments",
    "bank",
    "conversions",
    "decisions",
    "discounts",
    "duplicates",
    "freight_tax",
    "payment_runs",
    "purchase_orders",
    "receipts",
    "rounding",
    "routes",
    "tolerance",
)

# Revision kinds that test-plan row T-PLAN-12 names.
REVISION_KINDS = ("another_purchase_order", "amended_terms", "dispute")

# Provisional exception codes, one per class C02 to C12 (specification version
# 1, Section 6.0; C01 clean has none). Version 2 fixes them.
EXCEPTION_CODES = (
    "quantity_over_receipt",
    "price_above_contract",
    "volume_tier",
    "superseding_amendment",
    "duplicate",
    "early_payment_discount",
    "partial_receipt",
    "po_reference",
    "unit_of_measure",
    "bank_details_changed",
    "freight_or_tax_not_billable",
)
