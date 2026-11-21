"""Class C10, unit-of-measure mismatch (contract language) (test-set specification 6.10): not written yet.

Code 3 of SPEC 3.4.1. The task reserves its item (no ledger conversion,
no trusted fact); C10-b restates a schedule by amendment.

The variant needs below are what the planner reads (claims, amendments, line
counts, a second product group, near-effective-date eligibility); build keeps
the base build of scenario.ClassModule, which raises NotImplementedError
naming the variants, so no output is faked until the class is written.
"""

from collections.abc import Mapping
from typing import ClassVar

from evals.world.planner import PRICE_DOCUMENT, VariantNeeds
from evals.world.scenario import ClassModule

VARIANT_NEEDS = {
    "C10-a": VariantNeeds(),
    "C10-b": VariantNeeds(claims=frozenset({PRICE_DOCUMENT}), amendments=1, second_group=True, boundary=True),
    "C10-c": VariantNeeds(),
    "C10-d": VariantNeeds(),
}


class UnitOfMeasure(ClassModule):
    """C10: a line bills in another unit than its order line."""

    class_id = "C10"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = VARIANT_NEEDS


CLASS = UnitOfMeasure()
