"""Class C11, changed bank details (test-set specification 6.11): not written yet.

Code 11 of SPEC 3.4.1. The task plants bank-detail change records
(LedgerBuilder.add_change_record) and claims its vendor's bank account.

The variant needs below are what the planner reads (claims, amendments, line
counts, a second product group, near-effective-date eligibility); build keeps
the base build of scenario.ClassModule, which raises NotImplementedError
naming the variants, so no output is faked until the class is written.
"""

from collections.abc import Mapping
from typing import ClassVar

from evals.world.planner import BANK_ACCOUNT, VariantNeeds
from evals.world.scenario import ClassModule

VARIANT_NEEDS = {variant: VariantNeeds(claims=frozenset({BANK_ACCOUNT})) for variant in ("C11-a", "C11-b", "C11-c")}


class ChangedBankDetails(ClassModule):
    """C11: the remit-to account differs from the vendor master's current account."""

    class_id = "C11"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = VARIANT_NEEDS


CLASS = ChangedBankDetails()
