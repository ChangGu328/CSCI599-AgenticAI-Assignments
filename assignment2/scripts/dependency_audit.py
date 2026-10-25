"""Audit the locked environment against the reviewed advisory allowlist.

Run from the assignment directory:

    uv run --frozen python scripts/dependency_audit.py --output planning/evidence/<report>.json

The audit fails when pip-audit reports an advisory that is not reviewed in
`security/dependency-advisories.json`, when a reviewed advisory gains a fixed
version, when a reviewed advisory is marked reachable, or when a reviewed entry
no longer appears (so the list stays exact).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
ALLOWLIST = ROOT / "security" / "dependency-advisories.json"


@dataclass
class AuditResult:
    accepted: list[str] = field(default_factory=list)
    unreviewed: list[str] = field(default_factory=list)
    fix_available: list[str] = field(default_factory=list)
    reachable: list[str] = field(default_factory=list)
    stale: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not (self.unreviewed or self.fix_available or self.reachable or self.stale)

    def as_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "accepted": sorted(self.accepted),
            "unreviewed": sorted(self.unreviewed),
            "fix_available": sorted(self.fix_available),
            "reachable_entries": sorted(self.reachable),
            "stale_entries": sorted(self.stale),
        }


def _key(package: str, version: str, identifier: str) -> str:
    return f"{package.lower()}=={version} {identifier}"


def evaluate(report: dict[str, Any], allowlist: dict[str, Any]) -> AuditResult:
    """Compare a pip-audit JSON report with the reviewed allowlist."""
    result = AuditResult()
    entries = allowlist.get("accepted", [])
    matched: set[int] = set()
    for dependency in report.get("dependencies", []):
        package = str(dependency.get("name", "")).lower()
        version = str(dependency.get("version", ""))
        for vuln in dependency.get("vulns", []):
            identifier = str(vuln.get("id", ""))
            names = {identifier, *map(str, vuln.get("aliases", []))}
            label = _key(package, version, identifier)
            index = next(
                (
                    position
                    for position, entry in enumerate(entries)
                    if entry.get("package", "").lower() == package
                    and entry.get("version") == version
                    and names & {entry.get("id"), *entry.get("aliases", [])}
                ),
                None,
            )
            if vuln.get("fix_versions"):
                result.fix_available.append(label)
            if index is None:
                result.unreviewed.append(label)
                continue
            matched.add(index)
            if entries[index].get("reachable", True):
                result.reachable.append(label)
            elif label not in result.accepted:
                result.accepted.append(label)
    for position, entry in enumerate(entries):
        if position not in matched:
            label = _key(entry.get("package", ""), entry.get("version", ""), entry["id"])
            result.stale.append(label)
    return result


def run_pip_audit() -> dict[str, Any]:
    """Run pip-audit on the current locked environment and return its JSON report."""
    completed = subprocess.run(
        [sys.executable, "-m", "pip_audit", "--local", "--format=json", "--progress-spinner=off"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode not in (0, 1) or not completed.stdout.strip():
        raise RuntimeError("pip-audit did not produce a JSON report.")
    parsed: dict[str, Any] = json.loads(completed.stdout)
    return parsed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, help="Use an existing pip-audit JSON report.")
    parser.add_argument("--output", type=Path, help="Write the audit result as JSON evidence.")
    args = parser.parse_args(argv)
    report = json.loads(args.report.read_text(encoding="utf-8")) if args.report else run_pip_audit()
    allowlist = json.loads(ALLOWLIST.read_text(encoding="utf-8"))
    result = evaluate(report, allowlist).as_dict()
    result["audited_packages"] = len(report.get("dependencies", []))
    result["allowlist"] = "security/dependency-advisories.json"
    text = json.dumps(result, indent=2, sort_keys=True)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
