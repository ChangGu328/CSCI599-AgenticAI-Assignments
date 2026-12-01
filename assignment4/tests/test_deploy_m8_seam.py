"""The comparing parts of the M8 checks (deploy/m8_seam.py) on broken pages and inputs: a check that cannot fail shows
nothing. No service runs here; the checks themselves run in tests/test_app_m8_seam.py and on Compose.

Checks: T-PLAN-15, T-MEM-12
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from typing import Any, ClassVar

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    from deploy import m8_seam
except ImportError as error:  # httpx is a runtime package of the locked environment
    import os

    if os.environ.get("A4_REQUIRE_APP_PACKAGES") == "1":
        raise
    raise unittest.SkipTest(f"the M8 checks need the locked environment ({error})") from error

ONE, TWO = {"case_id": "1", "vendor_id": "v"}, {"case_id": "2", "vendor_id": "v"}


class PlanPageTests(unittest.TestCase):
    EXPORT: ClassVar[Any] = {1: [{"kind": "a", "arguments": "po_number=1"}, {"kind": "b", "arguments": ""}]}
    OTHER: ClassVar[Any] = {1: [{"kind": "a", "arguments": "po_number=2"}, {"kind": "c", "arguments": ""}]}

    def rows(self, right: Any = None) -> list[dict[str, Any]]:
        right = right or self.OTHER[1]
        return [
            {
                "index": index,
                "differs": left["kind"] != right[index]["kind"],
                "a-kind": left["kind"],
                "a-arguments": left["arguments"],
                "b-kind": right[index]["kind"],
                "b-arguments": right[index]["arguments"],
            }
            for index, left in enumerate(self.EXPORT[1])
        ]

    def found(self, shown: Any) -> dict[str, Any]:
        return m8_seam.shown_against_export(shown, [self.EXPORT, self.OTHER], ONE, TWO)

    def test_a_page_equal_to_the_export_has_no_differing_cell(self) -> None:
        found = self.found({1: self.rows()})
        self.assertEqual((found["differing_cells"], found["marked"], found["marks_as_expected"]), (0, 1, True))

    def test_a_reordered_row_an_extra_row_and_an_extra_version_are_seen(self) -> None:
        extra = {"index": 77, "differs": True, "a-kind": "", "a-arguments": "", "b-kind": "", "b-arguments": ""}
        for name, shown in (
            ("reordered", {1: list(reversed(self.rows()))}),
            ("extra row", {1: [*self.rows(), extra]}),
            ("extra version", {1: self.rows(), 2: [extra]}),
            ("missing version", {}),
        ):
            with self.subTest(page=name):
                found = self.found(shown)
                self.assertGreater(found["differing_cells"], 0)


class PrecedentTextTests(unittest.TestCase):
    BODY = "Freight is billable below the limit.\n\nThe supplier prepays carriage on every order it ships."

    def test_part_of_a_clause_in_the_planner_input_is_found_and_ids_are_not(self) -> None:
        clean = {"input": {"user": json.dumps({"recalled_precedents": [{"section_id": "abc"}]}), "system": "plan"}}
        self.assertEqual(m8_seam.precedent_text([clean], [self.BODY]), [])
        typed = {"input": {"user": json.dumps({"exception_code": "freight_or_tax_not_billable"})}}
        feature = "vendor V001; exceptions freight_or_tax_not_billable; families tubing and cable; lines goods"
        self.assertEqual(m8_seam.precedent_text([typed], [feature], ["freight_or_tax_not_billable"]), [])
        example = {"input": {"user": "families tubing and cable; lines goods"}}
        self.assertTrue(m8_seam.precedent_text([example], [feature], ["freight_or_tax_not_billable"]))
        for leaked in (self.BODY, self.BODY[10:60], "the   supplier prepays carriage on every order"):
            for shape in (leaked, json.dumps({"example": leaked})):
                with self.subTest(leaked=leaked[:20]):
                    self.assertTrue(m8_seam.precedent_text([{"input": {"user": shape}}], [self.BODY]))


if __name__ == "__main__":
    unittest.main()
