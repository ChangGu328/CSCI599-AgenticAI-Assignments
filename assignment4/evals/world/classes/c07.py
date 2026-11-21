"""Class C07, early-payment discount (contract language) (test-set specification 6.7): not written yet.

Code 10 of SPEC 3.4.1. The task sets its vendor's payment terms; C07-b
also sets the billability of its charge and C07-d adds an amendment.

The variant needs below are what the planner reads (claims, amendments, line
counts, a second product group, near-effective-date eligibility); build keeps
the base build of scenario.ClassModule, which raises NotImplementedError
naming the variants, so no output is faked until the class is written.
"""

from collections.abc import Mapping
from typing import ClassVar

from evals.world.planner import CHARGE_TERMS, PAYMENT_TERMS, VariantNeeds
from evals.world.scenario import ClassModule

VARIANT_NEEDS = {
    "C07-a": VariantNeeds(claims=frozenset({PAYMENT_TERMS})),
    "C07-b": VariantNeeds(claims=frozenset({PAYMENT_TERMS, CHARGE_TERMS})),
    "C07-c": VariantNeeds(claims=frozenset({PAYMENT_TERMS})),
    "C07-d": VariantNeeds(claims=frozenset({PAYMENT_TERMS}), amendments=1, boundary=True),
}


class EarlyPaymentDiscount(ClassModule):
    """C07: the discount window is open on the scheduled payment-run date."""

    class_id = "C07"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = VARIANT_NEEDS


CLASS = EarlyPaymentDiscount()
