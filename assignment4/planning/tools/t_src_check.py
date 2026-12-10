#!/usr/bin/env python3
"""Checks T-SRC-01 and T-SRC-04 on a built source archive (ADR 0212, ADR 0016, ADR 0034).

This file lives under planning/, which the archive leaves out, so it changes no archived path after the freeze
(ADR 0212 item 2). Standard library and scripts/build_release.py only; reads Git objects, never the work tree.

T-SRC-01: the archive's MANIFEST.json and entries equal the files of the release commit under the assignment
directory minus the excluded paths (0 missing, 0 extra, 0 digest mismatches; README.md, PROCESS_LOG.md, uv.lock,
src/, evals/, db/, deploy/ and docs/ present); outside the excluded paths only README.md, PROCESS_LOG.md and docs/
differ between the freeze commit (b55335c0, the revision of the M11 freeze event) and the release commit; and
nothing under src/, db/, deploy/, pyproject.toml or uv.lock differs from the build under test (b0b9a26d).

T-SRC-04: two builds of the release commit are byte-identical, and equal to the archive given.

Usage: python3 planning/tools/t_src_check.py --archive <zip> --out <new json> [--release HEAD]
Exit 0 when every criterion passes, 1 when one fails, 2 on unreadable input or an existing output file.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path

ASSIGNMENT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ASSIGNMENT / "scripts"))

import build_release  # noqa: E402

FREEZE_COMMIT = "b55335c02cff8a74072e8b34239561ce38a1dfb1"
BUILD_UNDER_TEST = "b0b9a26de17e179f138bdb1021228868fdedcca1"
REQUIRED = ("README.md", "PROCESS_LOG.md", "uv.lock", "src/", "evals/", "db/", "deploy/", "docs/")
DELIVERABLE_DELTA = ("README.md", "PROCESS_LOG.md", "docs/")
CODE_UNDER_TEST = ("src", "db", "deploy", "pyproject.toml", "uv.lock")


def changed(old: str, new: str, *paths: str) -> list[str]:
    output = subprocess.run(
        ["git", "-C", str(ASSIGNMENT), "diff", "--name-only", "--relative", old, new, "--", *paths],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return sorted(line for line in output.splitlines() if line)


def criterion(name: str, problems: list[str], observed: object) -> dict[str, object]:
    return {"name": name, "passed": not problems, "problems": problems, "observed": observed}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--release", default="HEAD")
    arguments = parser.parse_args(argv)
    if arguments.out.exists():
        print(f"error: {arguments.out} exists", file=sys.stderr)
        return 2
    try:
        archive_bytes = arguments.archive.read_bytes()
        with zipfile.ZipFile(arguments.archive) as archive:
            entries = {info.filename: archive.read(info) for info in archive.infolist()}
        manifest = json.loads(entries.pop(build_release.MANIFEST_NAME).decode("ascii"))
        snapshot = build_release.read_commit(ASSIGNMENT, arguments.release)
    except (OSError, KeyError, ValueError, zipfile.BadZipFile, build_release.GitReadError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    expected = {e.path: e.data for e in snapshot.entries if not build_release.is_excluded(e.path)}
    listed = {item["path"]: item["sha256"] for item in manifest["files"]}
    missing = sorted(set(expected) - set(entries))
    extra = sorted(set(entries) - set(expected))
    mismatched = sorted(
        path
        for path in set(expected) & set(entries)
        if entries[path] != expected[path] or listed.get(path) != hashlib.sha256(expected[path]).hexdigest()
    )
    unlisted = sorted(set(entries) ^ set(listed))
    absent = [r for r in REQUIRED if not any(p == r or (r.endswith("/") and p.startswith(r)) for p in entries)]
    manifest_problems = [f"missing {p}" for p in missing] + [f"extra {p}" for p in extra]
    manifest_problems += [f"digest differs {p}" for p in mismatched] + [f"manifest disagrees {p}" for p in unlisted]
    manifest_problems += [f"required path absent {p}" for p in absent]
    if manifest.get("commit") != snapshot.commit:
        manifest_problems.append(f"manifest commit {manifest.get('commit')} is not the release {snapshot.commit}")

    delta = [p for p in changed(FREEZE_COMMIT, snapshot.commit) if not build_release.is_excluded(p)]
    outside = [p for p in delta if not any(p == d or (d.endswith("/") and p.startswith(d)) for d in DELIVERABLE_DELTA)]
    code = changed(BUILD_UNDER_TEST, snapshot.commit, *CODE_UNDER_TEST)

    first = build_release.build(ASSIGNMENT, commit=snapshot.commit)
    second = build_release.build(ASSIGNMENT, commit=snapshot.commit)
    given = hashlib.sha256(archive_bytes).hexdigest()
    reproducible = []
    if first.archive != second.archive:
        reproducible.append("two builds differ")
    if first.sha256 != given:
        reproducible.append(f"the archive given ({given}) is not the build of the release commit ({first.sha256})")

    criteria = [
        criterion(
            "T-SRC-01 manifest equals the release commit minus the excluded paths",
            manifest_problems,
            {"files": len(entries), "missing": len(missing), "extra": len(extra), "mismatched": len(mismatched)},
        ),
        criterion(
            "T-SRC-01 outside the excluded paths only README.md, PROCESS_LOG.md and docs/ differ from the freeze",
            [f"differs from the freeze commit: {p}" for p in outside],
            {"freeze_commit": FREEZE_COMMIT, "changed_deliverable_paths": len(delta) - len(outside)},
        ),
        criterion(
            "ADR 0212 item 1: src/, db/, deploy/, pyproject.toml and uv.lock equal the build under test",
            [f"differs from the build under test: {p}" for p in code],
            {"build_under_test": BUILD_UNDER_TEST},
        ),
        criterion("T-SRC-04 two builds are byte-identical and equal the archive", reproducible, {"sha256": given}),
    ]
    report = {
        "schema": "a4-t-src-check/1",
        "release_commit": snapshot.commit,
        "archive": {"name": arguments.archive.name, "sha256": given, "size": len(archive_bytes)},
        "criteria": criteria,
        "passed": all(c["passed"] for c in criteria),
    }
    with arguments.out.open("x", encoding="ascii") as handle:
        handle.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
    for c in criteria:
        print(("PASS  " if c["passed"] else "FAIL  ") + str(c["name"]))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
