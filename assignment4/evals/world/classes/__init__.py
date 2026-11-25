"""The twelve exception classes and the sequence kinds, one module each (test-set specification 6.0, 7.1).

CLASSES maps a class id to its module object (scenario.ScenarioClass);
SEQUENCES is the sequence module (scenario.SequenceClass). needs_of and
sequence_needs_of are the callbacks the planner reads. A module that is not
written yet declares its needs and raises NotImplementedError from its build,
naming its variants; generate --classes limits a development run to the
classes that are written.
"""

from evals.world.classes import c01, c02, c03, c04, c05, c06, c07, c08, c09, c10, c11, c12, sequences
from evals.world.planner import VariantNeeds
from evals.world.scenario import ScenarioClass, SequenceClass

CLASSES: dict[str, ScenarioClass] = {
    module.CLASS.class_id: module.CLASS for module in (c01, c02, c03, c04, c05, c06, c07, c08, c09, c10, c11, c12)
}
SEQUENCES: SequenceClass = sequences.SEQUENCES


def needs_of(class_id: str, variant: str, near_miss: str | None) -> VariantNeeds:
    """What a variant (and, in C01-c, its near-miss kind) needs from its vendor."""
    return CLASSES[class_id].needs(variant, near_miss)


def sequence_needs_of(kind: str, role: int) -> VariantNeeds:
    """What a sequence kind needs from its vendor of a role (0, or 1 for vendor B of S-OTHER)."""
    return SEQUENCES.needs(kind, role)
