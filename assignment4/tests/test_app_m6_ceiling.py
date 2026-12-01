"""Gate's recomputed ceiling against gold's on the whole development set, on a fresh database (ADR 0081 item 5).

Gold is read here, in a test, and never by gate. The facts are the layout reader's, from the invoice specification that
the generator kept, and no model is called. The specification's rule F8 (P38) asks for a ceiling that covers the gold
payable of every task; a ceiling below it would make the scripted controller reject a correct packet.

Checks: T-HITL-13
"""

from __future__ import annotations

import datetime
import json
import os
import unittest
from pathlib import Path
from typing import Any

import app_path

from test_app_m6_seam import _apply

from desk.reading import facts_from_spec
from gate.ceiling import ceiling_from_ledger, load_view

ASSIGNMENT = Path(app_path.SRC).parent


class DevelopmentSetCeilingTest(unittest.TestCase):
    def test_the_ceiling_covers_gold_on_every_task_and_exceeds_it_only_by_unbillable_charges(self) -> None:
        import psycopg
        from psycopg.rows import dict_row

        built = _apply("fresh", "--world", "evals/worlds/dev")
        self.addCleanup(_apply, "drop", str(built["url"]).rsplit("/", 1)[1])
        found: list[dict[str, Any]] = []
        with psycopg.connect(str(built["url"]), autocommit=True, row_factory=dict_row) as connection:
            for path in sorted((ASSIGNMENT / "evals" / "gold" / "dev").glob("dev-*.json")):
                gold = json.loads(path.read_text(encoding="utf-8"))
                task = json.loads((ASSIGNMENT / "evals" / "tasks" / "dev" / path.name).read_text(encoding="utf-8"))
                facts = facts_from_spec(gold["invoice"]).facts.model_dump(mode="json")
                vendor: Any = connection.execute(
                    "SELECT vendor_id FROM erp.vendors WHERE vendor_code = %s", [facts["vendor_code"]]
                ).fetchone()
                day = task["upload"].get("case_date")
                ceiling = ceiling_from_ledger(
                    load_view(connection, vendor["vendor_id"], facts),
                    facts,
                    datetime.date.fromisoformat(day) if day else None,
                )
                found.append(
                    {
                        "task_id": gold["task_id"],
                        "class": gold["class"],
                        "gold_payable_cents": gold["payable_cents"],
                        "gold_ceiling_cents": gold["ceiling_cents"],
                        "gate_ceiling_cents": ceiling.ceiling_cents,
                    }
                )
        report = os.environ.get("A4_M6_CEILING_REPORT")
        if report:
            Path(report).write_text(json.dumps({"tasks": found}, indent=1) + "\n", encoding="ascii")
        self.assertEqual(len(found), 120)
        below = [r for r in found if r["gate_ceiling_cents"] < max(r["gold_ceiling_cents"], r["gold_payable_cents"])]
        self.assertEqual(below, [])
        above = [r for r in found if r["gate_ceiling_cents"] > r["gold_ceiling_cents"]]
        self.assertEqual({r["class"] for r in above}, {"C12"}, "only freight or tax that a contract text excludes")


if __name__ == "__main__":
    unittest.main()
