"""The README map, the short report, the slide skeleton and the storyboard are current (scripts/deliverable_check.py).

Standard library only. The merge gate runs this test, so from the end of M6 a merge that leaves one of the four
stale, or that names a feature in the map before its milestone is complete, fails the gate. The check's evidence at
the M6 exit is the script's report on that commit (ADR 0040, item 5).

Checks: T-GATE-72
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import deliverable_check  # noqa: E402


class DeliverablesCurrentTest(unittest.TestCase):
    def test_the_four_deliverables_are_current(self) -> None:
        found = deliverable_check.check()
        failed = [criterion for criterion in found["criteria"] if not criterion["passed"]]
        self.assertTrue(found["passed"], json.dumps(failed, indent=1))


if __name__ == "__main__":
    unittest.main()
