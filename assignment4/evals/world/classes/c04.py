"""Class C04, volume tier (contract language) (test-set specification 6.4): not written yet.

Code 5 of SPEC 3.4.1. The task's vendor gets a tier table that the task
places (agreement for single-hop, schedule for multi-hop, as the plan's hop
class says), and a second product group for the vendor's other tasks.

The variant needs below are what the planner reads (claims, amendments, line
counts, a second product group, near-effective-date eligibility); build keeps
the base build of scenario.ClassModule, which raises NotImplementedError
naming the variants, so no output is faked until the class is written.
"""

from collections.abc import Mapping
from typing import ClassVar

from evals.world.planner import TIER_TABLE, VariantNeeds
from evals.world.scenario import ClassModule

VARIANT_NEEDS = {
    variant: VariantNeeds(claims=frozenset({TIER_TABLE}), second_group=True) for variant in ("C04-a", "C04-b", "C04-c")
}


class VolumeTier(ClassModule):
    """C04: a line bills a tier price below the counted quantity's tier."""

    class_id = "C04"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = VARIANT_NEEDS


CLASS = VolumeTier()
