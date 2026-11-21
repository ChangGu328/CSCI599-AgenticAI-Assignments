"""The two-session sequences S-POS, S-OTHER and S-STALE (test-set specification 7): not written yet.

A sequence module plans two cases that share a vendor (S-OTHER: vendor A in
session 1, vendor B in session 2); session 2 is evaluated on the world as
gold session 1 leaves it, with the memory that session 1 writes recalled as
trusted facts (gold.TrustedFact). S-STALE claims its vendor's charge terms
and adds the amendment that restates the charge clause.

The needs below are what the planner reads; build raises NotImplementedError
naming the kinds, so no output is faked until the sequences are written.
"""

from collections.abc import Sequence

from evals.world import vocab
from evals.world.planner import CHARGE_TERMS, PlannedSequence, VariantNeeds
from evals.world.scenario import ContractDraft, SequenceScenario, TaskContext

KIND_NEEDS = {
    "S-POS": VariantNeeds(),
    "S-OTHER": VariantNeeds(),
    "S-STALE": VariantNeeds(claims=frozenset({CHARGE_TERMS}), amendments=1),
}


class Sequences:
    """The sequence kinds of SPEC 7.1."""

    def needs(self, kind: str, role: int) -> VariantNeeds:
        return KIND_NEEDS[kind]

    def contract(self, sequence: PlannedSequence, drafts: Sequence[ContractDraft]) -> None:
        """No change to the vendors' contracts until the sequences are written."""

    def build(self, sequence: PlannedSequence, contexts: Sequence[TaskContext]) -> SequenceScenario:
        kinds = ", ".join(vocab.SEQUENCE_KINDS)
        raise NotImplementedError(f"the sequences are not implemented yet (kinds {kinds}): {sequence.sequence_id}")


SEQUENCES = Sequences()
