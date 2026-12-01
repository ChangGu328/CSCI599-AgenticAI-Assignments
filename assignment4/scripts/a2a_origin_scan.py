#!/usr/bin/env python3
"""The sample scan at the M7 exit (check T-OBJ-16): the T-OBJ-12 scan of src/ and the first commit of the A2A server.

    python3 scripts/a2a_origin_scan.py --report FILE --corpus MANIFEST --corpus-root DIR \
        [--corpus MANIFEST --corpus-root DIR ...] [--commit REV]

scripts/sample_scan.py compares the first commit of each service, which for counterparty is the skeleton of M3 and
holds no A2A code. This script reads the rest of what T-OBJ-16 asks:

- the identifier scan of sample_scan over src/ at the commit (default HEAD): every listed sample identifier, and the
  thread-id form ap-invoice-<id>; and, stated apart, that the three A2A identifiers the check names are in the list;
- the A2A server's modules: every file of src/counterparty whose syntax imports the A2A SDK, and every other file of
  the package that the first commit of one of these modules added. Each is compared, at the commit that added it
  and at the exit commit, with every template of the corpora: byte equality and runs of 6 or more normalized lines.

The report is JSON written to a new file; it holds digests and counts, never template text. Standard library only.
Exit status 0 when the check passes, 1 when it does not, 2 when an input cannot be read.
"""

from __future__ import annotations

import argparse
import ast
import sys
from collections.abc import Mapping
from dataclasses import asdict
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
import sample_scan  # noqa: E402

import build_release  # noqa: E402

ASSIGNMENT = SCRIPTS.parent
PACKAGE = "src/counterparty"
NAMED = ("send_task", "list_remote_agents", "RemoteAgentConnections")


def imports_sdk(data: bytes) -> bool:
    for node in ast.walk(ast.parse(data.decode("utf-8"))):
        names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else []
        if isinstance(node, ast.ImportFrom) and not node.level:
            names.append(node.module or "")
        if any(name.split(".")[0] == "a2a" for name in names):
            return True
    return False


def added_in(path: str, commit: str) -> tuple[str, str]:
    """The first commit reachable from commit that added the path, with its committer date."""
    output = build_release.git(
        ASSIGNMENT, "log", "--diff-filter=A", "--reverse", "--format=%H %cI", commit, "--", path
    ).decode("ascii")
    first = output.splitlines()[0].split()
    return first[0], first[1]


def server_modules(files: Mapping[str, bytes], commit: str) -> dict[str, tuple[str, str]]:
    """The A2A server's modules and the commit that added each."""
    users = [path for path, data in files.items() if path.endswith(".py") and imports_sdk(data)]
    firsts = {path: added_in(path, commit) for path in files if path.endswith(".py")}
    commits = {firsts[path][0] for path in users}
    return {path: first for path, first in sorted(firsts.items()) if path in users or first[0] in commits}


def check(commit: str, corpora: list[tuple[Path, Path]]) -> dict[str, Any]:
    reference = sample_scan.commit_id(ASSIGNMENT, commit)
    findings = sample_scan.scan_files(sample_scan.commit_files(ASSIGNMENT, reference, "src"))
    templates: list[sample_scan.Template] = []
    problems: list[str] = []
    kept: list[dict[str, Any]] = []
    for manifest, root in corpora:
        found, wrong, what = sample_scan.load_corpus(manifest, root)
        templates += found
        problems += wrong
        kept.append(what)
    package = sample_scan.commit_files(ASSIGNMENT, reference, PACKAGE)
    modules: list[dict[str, Any]] = []
    for path, (first, date) in server_modules(package, reference).items():
        original = sample_scan.commit_files(ASSIGNMENT, first, PACKAGE)[path]
        modules.append(
            {
                "module": path,
                "imports_a2a_sdk": imports_sdk(package[path]),
                "first_commit": first,
                "first_commit_date": date,
                "at_first_commit": sample_scan.compare_service({path: original}, templates),
                "at_exit_commit": sample_scan.compare_service({path: package[path]}, templates),
            }
        )
    sides = [module[side] for module in modules for side in ("at_first_commit", "at_exit_commit")]
    names = [finding for finding in findings if finding.kind not in ("thread id", "unparsed")]
    threads = [finding for finding in findings if finding.kind == "thread id"]
    listed = set(sample_scan.SAMPLE_IDENTIFIERS)
    starters = [t for t in templates if "a2a" in (t.source + t.path).lower()]
    checks = [
        {
            "name": "0 listed identifiers defined in src/ (send_task, list_remote_agents and RemoteAgentConnections"
            " among the listed)",
            "pass": not names and set(NAMED) <= listed,
            "findings": [asdict(finding) for finding in names],
        },
        {"name": "0 ap-invoice-<id> thread ids", "pass": not threads, "findings": len(threads)},
        {
            "name": "every Python file of src/ parses",
            "pass": not any(finding.kind == "unparsed" for finding in findings),
        },
        {
            "name": "the A2A server modules share 0 byte-equal files with a pinned template",
            "pass": bool(modules) and not problems and not any(side["byte_equal"] for side in sides),
        },
        {
            "name": "the A2A server modules share 0 runs of 6 or more normalized lines with a pinned template",
            "pass": bool(modules) and not problems and not any(side["runs_of_6_or_more"] for side in sides),
            "longest_run": max((side["longest_run_with_any_template"] for side in sides), default=None),
        },
        {
            "name": "the corpora hold the test kit server and A2A sample starters",
            "pass": any("a2a-tck" in t.path for t in starters) and any("a2a-samples" in t.path for t in starters),
            "a2a_templates": len(starters),
            "templates": len(templates),
        },
    ]
    return {
        "schema": sample_scan.REPORT_SCHEMA,
        "check_id": "T-OBJ-16",
        "passed": all(entry["pass"] for entry in checks),
        "commit": reference,
        "corpora": kept,
        "corpus_problems": problems,
        "modules": modules,
        "criteria": checks,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--commit", default="HEAD")
    parser.add_argument("--corpus", type=Path, action="append", required=True)
    parser.add_argument("--corpus-root", type=Path, action="append", required=True)
    arguments = parser.parse_args(argv)
    if len(arguments.corpus) != len(arguments.corpus_root):
        print("give one --corpus-root per --corpus", file=sys.stderr)
        return 2
    try:
        report = check(arguments.commit, list(zip(arguments.corpus, arguments.corpus_root, strict=True)))
    except (sample_scan.InputError, build_release.GitReadError, OSError) as error:
        print(f"cannot read an input: {error}", file=sys.stderr)
        return 2
    sample_scan.write_new(arguments.report, sample_scan.json_bytes(report))
    for entry in report["criteria"]:
        print(f"{'PASS' if entry['pass'] else 'FAIL'}  {entry['name']}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
