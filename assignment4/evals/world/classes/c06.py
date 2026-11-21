"""Class C06, duplicate (test-set specification 6.6): not written yet.

Code 1 of SPEC 3.4.1. The original is a posted invoice of the vendor,
paid or approved and queued for the payment run (TaskContext.post_invoice),
and cites an open purchase order that the matching rule selects.

The variant needs below are what the planner reads (claims, amendments, line
counts, a second product group, near-effective-date eligibility); build keeps
the base build of scenario.ClassModule, which raises NotImplementedError
naming the variants, so no output is faked until the class is written.
"""

from collections.abc import Mapping
from typing import ClassVar

from evals.world.planner import VariantNeeds
from evals.world.scenario import ClassModule

VARIANT_NEEDS = {variant: VariantNeeds() for variant in ("C06-a", "C06-b", "C06-c", "C06-d")}


class Duplicate(ClassModule):
    """C06: the invoice repeats a paid or queued original."""

    class_id = "C06"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = VARIANT_NEEDS


CLASS = Duplicate()
