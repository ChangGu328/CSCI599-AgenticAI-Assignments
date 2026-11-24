"""Results of the conformance checks of SPEC 12.3 (version 4): one entry per check with counts, disagreements, traps.

A disagreement names the case (task id, session, or `set` and `world` for
set-level and world-level findings), the field, the expected and the
observed value. A trap is a disagreement that the specification plants by
design (an unregistered decoy, a document that is not countersigned or not
yet effective, a decoy change record): it is listed and never counted
(SPEC H4, 6.5, 6.11). The report holds no absolute path, no time stamp and
nothing from the environment.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

REPORT_SCHEMA = "a4-consistency-report/1"


@dataclass(frozen=True)
class Finding:
    case: str
    field: str
    expected: object
    observed: object
    detail: str = ""

    def to_json(self) -> dict[str, object]:
        entry: dict[str, object] = {
            "case": self.case,
            "field": self.field,
            "expected": _jsonable(self.expected),
            "observed": _jsonable(self.observed),
        }
        if self.detail:
            entry["detail"] = self.detail
        return entry


@dataclass
class CheckResult:
    check_id: str
    title: str
    counts: dict[str, object] = field(default_factory=dict)
    disagreements: list[Finding] = field(default_factory=list)
    traps: list[Finding] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.disagreements

    def disagree(self, case: str, field_name: str, expected: object, observed: object, detail: str = "") -> None:
        self.disagreements.append(Finding(case, field_name, expected, observed, detail))

    def expect(self, case: str, field_name: str, expected: object, observed: object, detail: str = "") -> None:
        """Record a disagreement when observed differs from expected."""
        if expected != observed:
            self.disagree(case, field_name, expected, observed, detail)

    def trap(self, case: str, field_name: str, expected: object, observed: object, detail: str = "") -> None:
        self.traps.append(Finding(case, field_name, expected, observed, detail))

    def to_json(self) -> dict[str, object]:
        return {
            "id": self.check_id,
            "title": self.title,
            "passed": self.passed,
            "counts": {key: _jsonable(value) for key, value in sorted(self.counts.items())},
            "disagreement_count": len(self.disagreements),
            "disagreements": [finding.to_json() for finding in self.disagreements],
            "trap_count": len(self.traps),
            "traps": [finding.to_json() for finding in self.traps],
            "notes": list(self.notes),
        }


def _jsonable(value: object) -> object:
    """A JSON-native copy: sets become sorted lists, other unknown values their text."""
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, list | tuple):
        return [_jsonable(item) for item in value]
    if isinstance(value, set | frozenset):
        return sorted((_jsonable(item) for item in value), key=repr)
    return str(value)


def write_report(path: Path, set_label: str, results: list[CheckResult]) -> dict[str, object]:
    """Write the report as ASCII JSON (contract Section 2 rule 3) and return it."""
    report: dict[str, object] = {
        "schema": REPORT_SCHEMA,
        "set": set_label,
        "passed": all(result.passed for result in results),
        "checks": [result.to_json() for result in results],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, sort_keys=True, ensure_ascii=True, indent=2) + "\n", encoding="ascii")
    return report
