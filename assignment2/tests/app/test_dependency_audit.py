"""The advisory audit fails closed: unreviewed, fixable, reachable, or stale entries."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from scripts.dependency_audit import ALLOWLIST, evaluate

ENTRY = {
    "id": "PYSEC-0000-1",
    "aliases": ["CVE-0000-1"],
    "package": "example",
    "version": "1.0.0",
    "reachable": False,
}


def report(*vulns: dict[str, Any], version: str = "1.0.0") -> dict[str, Any]:
    return {"dependencies": [{"name": "example", "version": version, "vulns": list(vulns)}]}


def test_reviewed_unfixed_unreachable_advisory_passes() -> None:
    result = evaluate(report({"id": "PYSEC-0000-1", "fix_versions": []}), {"accepted": [ENTRY]})
    assert result.passed
    assert result.accepted == ["example==1.0.0 PYSEC-0000-1"]


def test_alias_match_is_accepted() -> None:
    vuln = {"id": "GHSA-xxxx", "aliases": ["CVE-0000-1"], "fix_versions": []}
    assert evaluate(report(vuln), {"accepted": [ENTRY]}).passed


def test_unreviewed_advisory_fails() -> None:
    result = evaluate(report({"id": "PYSEC-0000-2", "fix_versions": []}), {"accepted": [ENTRY]})
    assert not result.passed
    assert result.unreviewed == ["example==1.0.0 PYSEC-0000-2"]


def test_reviewed_advisory_with_a_fix_fails() -> None:
    vuln = {"id": "PYSEC-0000-1", "fix_versions": ["1.0.1"]}
    result = evaluate(report(vuln), {"accepted": [ENTRY]})
    assert not result.passed
    assert result.fix_available == ["example==1.0.0 PYSEC-0000-1"]


def test_version_change_requires_a_new_review() -> None:
    result = evaluate(
        report({"id": "PYSEC-0000-1", "fix_versions": []}, version="1.0.1"), {"accepted": [ENTRY]}
    )
    assert result.unreviewed and result.stale


def test_reachable_entry_fails() -> None:
    entry = dict(ENTRY, reachable=True)
    result = evaluate(report({"id": "PYSEC-0000-1", "fix_versions": []}), {"accepted": [entry]})
    assert not result.passed and result.reachable


def test_stale_entry_fails() -> None:
    result = evaluate({"dependencies": []}, {"accepted": [ENTRY]})
    assert not result.passed
    assert result.stale == ["example==1.0.0 PYSEC-0000-1"]


def test_committed_allowlist_entries_are_complete_and_unreachable() -> None:
    allowlist = json.loads(Path(ALLOWLIST).read_text(encoding="utf-8"))
    assert allowlist["accepted"]
    for entry in allowlist["accepted"]:
        assert entry["reachable"] is False
        for field in ("id", "aliases", "package", "version", "rationale", "guard"):
            assert entry[field], f"{entry['id']} lacks {field}"
