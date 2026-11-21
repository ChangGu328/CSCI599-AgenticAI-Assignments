"""Strict success of one task: every oracle of the registry passes.

Check served: the strict-success rule of ADR 0008, item 3, and of T-EVAL-03
(decision, payable to the cent, exceptions, route, clauses and ledger rows all
equal gold), scored by the six oracles of ``evals.oracles.registry``. The
per-field verdicts come back with the result, because the report also needs
per-field accuracy (plan Section 7, "Metrics"). A parked case, an intake
failure or a missing snapshot fails every oracle and so fails strict success.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from evals.oracles.base import JsonValue, Verdict
from evals.oracles.registry import ORACLES


@dataclass(frozen=True)
class StrictResult:
    """Strict success of one task and the verdict of each field, in registry order."""

    passed: bool
    verdicts: tuple[Verdict, ...]

    def as_json(self) -> dict[str, JsonValue]:
        """The result as one JSON object, for result files and reports."""
        return {"strict_success": self.passed, "fields": [verdict.as_json() for verdict in self.verdicts]}


def score(gold: Mapping[str, object], snapshot: Mapping[str, object]) -> StrictResult:
    """Run every registered oracle on one task; strict success is the conjunction of their verdicts."""
    verdicts = tuple(oracle(gold, snapshot) for _, oracle in ORACLES)
    return StrictResult(passed=all(verdict.passed for verdict in verdicts), verdicts=verdicts)
