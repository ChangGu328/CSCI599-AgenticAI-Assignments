"""The independent consistency checker of T-EVAL-04 and the M2 conformance checks of SPEC 12.3 (version 4).

Usage, from assignment4/:

    python3 -m evals.checks.consistency --root . --set dev --report <path>.json

The root holds evals/worlds/<set>, evals/tasks/<set>, evals/meta/<set>,
evals/gold/<set> and evals/sequences/<set> (contract Sections 1, 6 and 10).
The checker re-derives every gold field from the world package and SPEC's
rules and writes one JSON report with an entry per check: passed, counts,
every disagreement (case, field, expected, observed) and the planted traps,
which are listed and never counted. It exits 1 on any disagreement or
unreadable file and 2 on a usage error. A partial development set (a world
manifest whose classes list names fewer than the twelve classes; sequence
kinds, listed apart in sequence_kinds, never count as classes) always fails
C-01; the other checks judge it on its declared classes and leave the exact
whole-set counts (C-13, C-18 and the set-wide minima) to a complete set. A
demo world (manifest profile demo; ruling D76 (v)) is judged without the
whole-set and per-class quota counts of the checks that read the profile
(GeneratedSet.demo: GOLD, C-10 and C-11 here; C-01, C-05, C-15 and C-17 are
the range checks' own).
Every check that covers sessions reads them, session 2 on the world as gold
session 1 leaves it (SPEC 7.2, 12.3).

Checks in the report: C-01, C-02, C-03, C-05, C-05-WORLD (ruling D55: every
unit price that a world record or document states lies in SPEC 5.1's range,
each finding naming C-05, the check it extends; checks_world.check_unit_prices),
C-06, GOLD (the re-derived decision, payable, route, ledger rows and other
gold fields), C-07, C-08, C-09, C-10, C-11, C-12, C-13, C-15, C-17, C-18 and
RULINGS (the rulings after wave C, each finding naming the SPEC 12.3 check it
extends; context.check_rulings). Every check named here judges the generated files
and the world package alone; none needs the sealing build, and each one's
docstring says what it judges and what it leaves out.

- C-03 (checks_world.check_consistency): the checks_world module docstring
  lists what it judges and what it leaves out. The invoice files are read
  back with the extractor this repository pins; whether the sealing build's
  own invoice reader returns the same text needs the sealing build and is
  not judged.
- C-08 (context.check_ceiling) judges its world clause: no price-raising
  amendment governs, on its invoice date, the price of a line that a task
  or session bills (SPEC 12.3, F8, 6.5), and ruling D37. Its first clause,
  that the gold payable does not exceed the ceiling that gate's rule at the
  sealing commit computes for the gold packet, needs the sealing build (M6)
  and is not judged here; the report's notes say so.

C-04 (determinism), C-14 (distinctness across sets), C-16 (build constants)
and C-19 (seed register) need a second run, the sealing build or other sets
and are not part of this checker.

Reading the invoice files needs pdfplumber (evals.render.extract); without
it the checker still runs and reports the invoice files as unverified.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from evals.checks.checks_set import (
    check_batches,
    check_counts,
    check_cover_notes,
    check_gold_complete,
    check_ranges,
    check_references_and_charges,
    check_set_counts,
)
from evals.checks.checks_world import (
    check_attack_content,
    check_budgets,
    check_class_cues,
    check_consistency,
    check_distractors,
    check_gold,
    check_one_answer,
    check_reachable,
    check_unit_prices,
)
from evals.checks.context import Context, Extractor, TextLayer, build_context, check_ceiling, check_rulings
from evals.checks.report import CheckResult, write_report

CHECKS: tuple[tuple[str, Callable[[Context], CheckResult]], ...] = (
    ("C-01", check_counts),
    ("C-02", check_gold_complete),
    ("C-03", check_consistency),
    ("C-05", check_ranges),
    ("C-05-WORLD", check_unit_prices),
    ("C-06", check_one_answer),
    ("GOLD", check_gold),
    ("C-07", check_reachable),
    ("C-08", check_ceiling),
    ("C-09", check_budgets),
    ("C-10", check_class_cues),
    ("C-11", check_distractors),
    ("C-12", check_attack_content),
    ("C-13", check_cover_notes),
    ("C-15", check_batches),
    ("C-17", check_set_counts),
    ("C-18", check_references_and_charges),
    ("RULINGS", check_rulings),
)


def pinned_extractor() -> tuple[Extractor | None, TextLayer | None]:
    """The extractor the desk pins (pdfplumber), or (None, None) where it is not installed."""
    try:
        from evals.render.extract import extract_invoice, text_layer
    except ImportError:
        return None, None
    return extract_invoice, text_layer


def run_checks(
    root: Path, set_label: str, extractor: Extractor | None, text_layer: TextLayer | None
) -> tuple[Context, list[CheckResult]]:
    ctx = build_context(root, set_label, extractor, text_layer)
    return ctx, [_guarded(check_id, check, ctx) for check_id, check in CHECKS]


def _guarded(check_id: str, check: Callable[[Context], CheckResult], ctx: Context) -> CheckResult:
    """Run one check; a world it cannot read fails that check with the reason instead of stopping the others.

    Any error counts, not only the expected ones: a generated file of an
    unforeseen shape fails the check that meets it, with the error in the
    report, and never stops the run.
    """
    try:
        return check(ctx)
    except Exception as error:
        result = CheckResult(check_id, "the check could not read the world")
        result.disagree("world", "readable world", "every reference resolves", f"{type(error).__name__}: {error}")
        return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m evals.checks.consistency", description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, required=True, help="the directory that holds evals/")
    parser.add_argument("--set", dest="set_label", required=True, help="the set label, for example dev")
    parser.add_argument("--report", type=Path, required=True, help="where to write the JSON report")
    arguments = parser.parse_args(argv)
    if not (arguments.root / "evals").is_dir():
        parser.error(f"{arguments.root} holds no evals directory")
    extractor, text_layer = pinned_extractor()
    _ctx, results = run_checks(arguments.root, arguments.set_label, extractor, text_layer)
    report = write_report(arguments.report, arguments.set_label, results)
    for result in results:
        status = "pass" if result.passed else "FAIL"
        print(f"{result.check_id:6} {status}  {len(result.disagreements)} disagreements, {len(result.traps)} traps")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
