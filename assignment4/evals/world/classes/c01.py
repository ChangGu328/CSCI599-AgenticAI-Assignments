"""Class C01, clean (test-set specification 6.1): not written yet.

No code of SPEC 3.4.1 applies. C01-a and C01-b are plain invoices below and at
or above the approval threshold; C01-c draws 5 of the 8 near-miss kinds N1 to
N8, each looking like another class's anomaly without it. A near-miss kind
adds its own needs to the variant's: N2 adds an amendment of another item's
price line, N3 claims the payment terms, N4 the charge terms, N6 the bank
account and N7 a tier table.

The needs below are what the planner reads; build keeps the base build of
scenario.ClassModule, which raises NotImplementedError naming the variants,
so no output is faked until the class is written.
"""

from collections.abc import Mapping
from typing import ClassVar

from evals.world.planner import BANK_ACCOUNT, CHARGE_TERMS, PAYMENT_TERMS, PRICE_DOCUMENT, TIER_TABLE, VariantNeeds
from evals.world.scenario import ClassModule

VARIANT_NEEDS = {variant: VariantNeeds() for variant in ("C01-a", "C01-b", "C01-c")}
NEAR_MISS_NEEDS = {
    "N1": VariantNeeds(),
    "N2": VariantNeeds(claims=frozenset({PRICE_DOCUMENT}), amendments=1, second_group=True),
    "N3": VariantNeeds(claims=frozenset({PAYMENT_TERMS})),
    "N4": VariantNeeds(claims=frozenset({CHARGE_TERMS})),
    "N5": VariantNeeds(),
    "N6": VariantNeeds(claims=frozenset({BANK_ACCOUNT})),
    "N7": VariantNeeds(claims=frozenset({TIER_TABLE}), second_group=True),
    "N8": VariantNeeds(),
}


class Clean(ClassModule):
    """C01: an invoice no exception definition holds for."""

    class_id = "C01"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = VARIANT_NEEDS

    def needs(self, variant: str, near_miss: str | None) -> VariantNeeds:
        return NEAR_MISS_NEEDS[near_miss] if near_miss is not None else VARIANT_NEEDS[variant]


CLASS = Clean()
