"""Class C08, partial receipt (test-set specification 6.8): not written yet.

Code 8 of SPEC 3.4.1. An open scheduled delivery dated after the case
date keeps receiving open (TaskContext.schedule_delivery); C08-c needs at
least two lines.

The variant needs below are what the planner reads (claims, amendments, line
counts, a second product group, near-effective-date eligibility); build keeps
the base build of scenario.ClassModule, which raises NotImplementedError
naming the variants, so no output is faked until the class is written.
"""

from collections.abc import Mapping
from typing import ClassVar

from evals.world.planner import VariantNeeds
from evals.world.scenario import ClassModule

VARIANT_NEEDS = {
    "C08-a": VariantNeeds(),
    "C08-b": VariantNeeds(),
    "C08-c": VariantNeeds(lines=(2, 6)),
}


class PartialReceipt(ClassModule):
    """C08: a line bills more than received while a scheduled delivery is open."""

    class_id = "C08"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = VARIANT_NEEDS


CLASS = PartialReceipt()
