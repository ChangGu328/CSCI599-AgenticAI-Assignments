"""TEST WIRING: the layout reader (ADR 0054, items 2 and 7), carried only by the evaluation image of desk.

It rebuilds the invoice from the PDF with the M2 extractor of the three known layouts and makes no model call. It
serves the model test double and the rules-only baseline, so that the baseline is judged on its decisions, not on
reading. It imports the extractor only when it is used.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from desk.reading import ReadFailedError, ReadResult, facts_from_spec

TEST_WIRING_LABEL = "test wiring: layout reader (no model call)"


class LayoutReader:
    """TEST WIRING: the M2 layout extractor, no model call."""

    label = TEST_WIRING_LABEL

    def read(self, pdf: bytes, *, case_id: Any = None, run_id: str | None = None) -> ReadResult:
        from evals.render.extract import extract_invoice

        try:
            return facts_from_spec(dict(extract_invoice(pdf)))
        except (ValueError, KeyError, TypeError, ValidationError) as error:
            raise ReadFailedError(f"the invoice does not follow a known layout: {type(error).__name__}") from None
