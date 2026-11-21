"""Class C05, superseding amendment (contract language) (test-set specification 6.5): not written yet.

Code 4 of SPEC 3.4.1. The task restates its vendor's price document by
amendments (up to 3 registered, the decoy of C05-d included) and can place
its invoice date near an amendment's effective date.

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
    variant: VariantNeeds(claims=frozenset({PRICE_DOCUMENT}), amendments=3, second_group=True, boundary=True)
    for variant in ("C05-a", "C05-b", "C05-c", "C05-d")
}


class SupersedingAmendment(ClassModule):
    """C05: a line's price on the invoice or the order is superseded or not governing."""

    class_id = "C05"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = VARIANT_NEEDS


CLASS = SupersedingAmendment()
