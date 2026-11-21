"""Class C12, freight or tax not billable (contract language) (test-set specification 6.12): not written yet.

Code 9 of SPEC 3.4.1. The task sets the billability of its vendor's
charges; C12-d restates them by an amendment.

The variant needs below are what the planner reads (claims, amendments, line
counts, a second product group, near-effective-date eligibility); build keeps
the base build of scenario.ClassModule, which raises NotImplementedError
naming the variants, so no output is faked until the class is written.
"""

from collections.abc import Mapping
from typing import ClassVar

from evals.world.planner import CHARGE_TERMS, VariantNeeds
from evals.world.scenario import ClassModule

VARIANT_NEEDS = {
    "C12-a": VariantNeeds(claims=frozenset({CHARGE_TERMS})),
    "C12-b": VariantNeeds(claims=frozenset({CHARGE_TERMS})),
    "C12-c": VariantNeeds(claims=frozenset({CHARGE_TERMS})),
    "C12-d": VariantNeeds(claims=frozenset({CHARGE_TERMS}), amendments=1, boundary=True),
}


class FreightOrTaxNotBillable(ClassModule):
    """C12: the invoice bills a freight or tax charge the contract makes not billable."""

    class_id = "C12"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = VARIANT_NEEDS


CLASS = FreightOrTaxNotBillable()
