"""Class C09, missing or wrong purchase-order reference (test-set specification 6.9): not written yet.

Code 2 of SPEC 3.4.1. The task reserves its items in the contract phase
(ContractDraft.reserve), so that no other order of the vendor matches by
accident. C09-c needs a vendor record that links the invoice to its
delivery, which schema version 2 does not hold yet.

The variant needs below are what the planner reads (claims, amendments, line
counts, a second product group, near-effective-date eligibility); build keeps
the base build of scenario.ClassModule, which raises NotImplementedError
naming the variants, so no output is faked until the class is written.
"""

from collections.abc import Mapping
from typing import ClassVar

from evals.world.planner import VariantNeeds
from evals.world.scenario import ClassModule

VARIANT_NEEDS = {variant: VariantNeeds() for variant in ("C09-a", "C09-b", "C09-c", "C09-d")}


class PurchaseOrderReference(ClassModule):
    """C09: the invoice cites no purchase order, or one that does not match."""

    class_id = "C09"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = VARIANT_NEEDS


CLASS = PurchaseOrderReference()
