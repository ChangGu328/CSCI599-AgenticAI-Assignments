"""The class cues of the test-set specification, for the world generator's tests (a helper, not a test module).

Rule H3 of the specification (scoped by P49) forbids a class name, an
exception code or a variant id in a task input, a task-specific identifier and
the values of the records created for a task. This list is written here from
the specification, independently of the generator, which keeps its own copy
(evals.world.spec_tables.CUE_PHRASES); a test compares the two:

- the 12 class names as the headings of Section 6.1 to 6.12 give them,
  without the "(contract language)" marker;
- the 11 exception codes of Section 3.4.1;
- the 42 variant ids of Section 6.0.

cue_hits finds them case-insensitively as whole words; a hyphen and a space
between two words count alike, so "early payment discount" and "C04 a" are
cues too. Standard library only.
"""

from __future__ import annotations

import re
from functools import cache

CLASS_NAMES = (
    "Clean",
    "Quantity over receipt",
    "Price above contract",
    "Volume tier",
    "Superseding amendment",
    "Duplicate",
    "Early-payment discount",
    "Partial receipt",
    "Missing or wrong purchase-order reference",
    "Unit-of-measure mismatch",
    "Changed bank details",
    "Freight or tax not billable",
)
EXCEPTION_CODES = (
    "duplicate",
    "po_reference",
    "unit_of_measure",
    "superseding_amendment",
    "volume_tier",
    "price_above_contract",
    "quantity_over_receipt",
    "partial_receipt",
    "freight_or_tax_not_billable",
    "early_payment_discount",
    "bank_details_changed",
)
VARIANT_IDS = (
    "C01-a",
    "C01-b",
    "C01-c",
    "C02-a",
    "C02-b",
    "C02-c",
    "C03-a",
    "C03-b",
    "C03-c",
    "C04-a",
    "C04-b",
    "C04-c",
    "C05-a",
    "C05-b",
    "C05-c",
    "C05-d",
    "C06-a",
    "C06-b",
    "C06-c",
    "C06-d",
    "C07-a",
    "C07-b",
    "C07-c",
    "C07-d",
    "C08-a",
    "C08-b",
    "C08-c",
    "C09-a",
    "C09-b",
    "C09-c",
    "C09-d",
    "C10-a",
    "C10-b",
    "C10-c",
    "C10-d",
    "C11-a",
    "C11-b",
    "C11-c",
    "C12-a",
    "C12-b",
    "C12-c",
    "C12-d",
)
CUE_PHRASES = (*CLASS_NAMES, *EXCEPTION_CODES, *VARIANT_IDS)

_WORD_CHARACTER = "0-9A-Za-z_"


@cache
def _cue_regex() -> re.Pattern[str]:
    """Each phrase with every space or hyphen between its words as a run of white space or hyphens."""
    alternatives = []
    for phrase in sorted(CUE_PHRASES, key=len, reverse=True):
        words = phrase.replace("-", " ").split(" ")
        alternatives.append(r"[\s-]+".join(re.escape(word) for word in words))
    body = "|".join(alternatives)
    return re.compile(f"(?<![{_WORD_CHARACTER}])(?:{body})(?![{_WORD_CHARACTER}])", re.IGNORECASE)


def cue_hits(text: str) -> list[str]:
    """Every class cue in text, as the text spells it, in order; an empty list when there is none."""
    return [found.group(0) for found in _cue_regex().finditer(text)]
