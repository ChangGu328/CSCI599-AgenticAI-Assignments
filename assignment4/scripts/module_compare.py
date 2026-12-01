#!/usr/bin/env python3
"""The comparison of a feature branch's modules with the samples and tutorials of the design-gate record.

Checks T-OBJ-05 (M4), T-OBJ-06 (M5), T-OBJ-07 (M6), T-OBJ-08 (M7) and T-OBJ-09 (M8), with the identifier scan of
T-OBJ-13 to T-OBJ-16 stored beside it (ADR 0081). Standard library only; Git is read through the helpers of
scripts/build_release.py and the normalization and corpus loading of scripts/sample_scan.py, so the comparison
counts lines exactly as the T-OBJ-12 scan of M3 did.

Modules. Every file added or changed between the merge base of --base and --head (default HEAD) under the given
prefixes (default src/, deploy/, evals/, db/, scripts/ and tests/), restricted to code and templates (.py, .html,
.sql) and JSON under src/, read from Git at --head. The commits that touched each module carry its attribution:
a Claude co-author or an explicit AI-Tool trailer marks model-written work. Generated fixed schemas are listed
as generated files, not as model-authored source.

Samples. One or more corpus manifests of schema a4-template-corpus/1 (--corpus MANIFEST --corpus-root DIR,
repeatable in pairs): each template file is read below its root and used only when its bytes match the pinned
SHA-256, as sample_scan.load_corpus does. A manifest may list tutorial code cells or code snippets taken from a web
page as text files; they are compared like any other template.

Comparison. Per module and template: the longest run of shared normalized lines (comments, blank lines and imports
removed, white space collapsed) and the share of the module's normalized lines that lie in shared runs of MIN_RUN
(6) or more lines. A run of 6 or more lines passes only when the module carries an attribution comment naming that
template's source URL (the "Adapted from <URL>" line of the instructions); a module with 50 percent or more of its
lines in such runs with one template fails in any case.

Identifier scan. sample_scan.scan_files over src/ at --head, the plan Section 5 identifiers and the thread-id form.
With --worktree-preview, compare the actual pending bytes too, including every module/sample pair. The report has
schema a4-originality-preview/1 and never passes an exit check. Pending authorship remains unknown until commit.

The report is JSON written to a new file (never overwritten): schema a4-exit-check/1, the check id, the range, every
module with its comparisons, the corpora (manifest digests, template digests), the identifier findings and the
criteria. It holds paths relative to the assignment directory or the corpus root and never copies template text.

Usage:
    python3 scripts/module_compare.py --check T-OBJ-07 --base origin/main --report FILE \
        --corpus MANIFEST --corpus-root DIR [--corpus MANIFEST --corpus-root DIR ...] [--head REV] [--prefix P ...]

Exit status: 0 when every criterion passes, 1 when one fails or was not evaluated, 2 when an input cannot be read.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

# -I omits the script directory. Import only our own trusted helpers, never from a sample directory.
SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
import sample_scan  # noqa: E402

ASSIGNMENT = Path(__file__).resolve().parent.parent
REPORT_SCHEMA = "a4-exit-check/1"
DEFAULT_PREFIXES = ("src/", "deploy/", "evals/", "db/", "scripts/", "tests/")
CODE_SUFFIXES = (".py", ".html", ".sql")
GENERATED_SCHEMAS = frozenset(
    {
        "src/desk/schemas/case_state.schema.json",
        "src/desk/schemas/fixed.json",
        "src/servicekit/schemas/trace_event.schema.json",
    }
)
MIN_RUN = sample_scan.MIN_RUN
SHARE_LIMIT = 0.5
MODEL_TRAILER = re.compile(r"^(?:Co-Authored-By:[ \t]+Claude\b|AI-Tool:[ \t]+\S)", re.MULTILINE | re.IGNORECASE)
ATTRIBUTION = re.compile(rf"^\s*(?:\#|//|--|/\*+|<!--)\s+Adapted from (https?://\S+) {chr(0x2014)} \S", re.MULTILINE)


def git(*arguments: str) -> str:
    done = subprocess.run(["git", "-C", str(ASSIGNMENT), *arguments], capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise sample_scan.InputError(f"git {' '.join(arguments[:3])} failed: {done.stderr.strip()[:200]}")
    return done.stdout


def in_scope(path: str, prefixes: Sequence[str]) -> bool:
    return path.startswith(tuple(prefixes)) and (
        path.endswith(CODE_SUFFIXES) or (path.startswith("src/") and path.endswith(".json"))
    )


def pending_modules(head: str, prefixes: Sequence[str]) -> set[str]:
    names = git("diff", "--name-only", "-z", head, "--", ".") + git(
        "ls-files", "--others", "--exclude-standard", "-z", "--", "."
    )
    return {
        path for name in names.split("\0") if name and in_scope(path := name.removeprefix("assignment4/"), prefixes)
    }


def working_file(relative: str) -> bytes | None:
    candidate = ASSIGNMENT / relative
    if candidate.is_symlink() or not candidate.resolve().is_relative_to(ASSIGNMENT):
        raise sample_scan.InputError("a workspace path is a link or is outside the assignment")
    return candidate.read_bytes() if candidate.is_file() else None


def changed_modules(base: str, head: str, prefixes: Sequence[str]) -> dict[str, list[dict[str, Any]]]:
    """Every code file of the assignment added or changed in base...head, with the commits that touched it."""
    merge_base = git("merge-base", base, head).strip()
    modules: dict[str, list[dict[str, Any]]] = {}
    for commit in git("rev-list", "--reverse", f"{merge_base}..{head}").split():
        trailers = git("show", "-s", "--format=%(trailers:only,unfold)", commit)
        names = git("show", "-z", "--name-only", "--diff-filter=AMR", "--format=", commit, "--", ".").split("\0")
        for name in names:
            relative = name.removeprefix("assignment4/")
            if not in_scope(relative, prefixes):
                continue
            modules.setdefault(relative, []).append(
                {
                    "commit": commit,
                    "model_written": relative not in GENERATED_SCHEMAS and bool(MODEL_TRAILER.search(trailers)),
                }
            )
    return modules


def file_at(head: str, relative: str) -> bytes | None:
    done = subprocess.run(
        ["git", "-C", str(ASSIGNMENT), "show", f"{head}:assignment4/{relative}"], capture_output=True, check=False
    )
    return done.stdout if done.returncode == 0 else None


def compare(
    relative: str, data: bytes, templates: Sequence[sample_scan.Template]
) -> tuple[list[dict[str, Any]], list[str]]:
    lines = sample_scan.normalized_lines(relative, data)
    text = data.decode("utf-8", errors="replace")
    attributed = set(ATTRIBUTION.findall(text))
    rows, failures = [], []
    for template in templates:
        size, _, _ = sample_scan.longest_run(lines, template.lines)
        shared = covered_share(lines, template.lines)
        row = {"template": template.path, "longest_run": size, "share_in_runs": round(shared, 4)}
        rows.append(row)
        source_urls = set(re.findall(r"https?://[^\s<>]+", template.source))
        if size >= MIN_RUN and not attributed.intersection(source_urls):
            failures.append(f"{relative} shares {size} normalized lines with {template.path} and names no attribution")
        if shared >= SHARE_LIMIT:
            failures.append(f"{relative} has {shared:.0%} of its lines in runs shared with {template.path}")
    return rows, failures


def covered_share(first: Sequence[str], second: Sequence[str], size: int = MIN_RUN) -> float:
    """The share of the first sequence's lines that lie in a run of size or more lines that also occurs in second."""
    if len(first) < size:
        return 0.0
    windows = {tuple(second[index : index + size]) for index in range(len(second) - size + 1)}
    covered: set[int] = set()
    for index in range(len(first) - size + 1):
        if tuple(first[index : index + size]) in windows:
            covered.update(range(index, index + size))
    return len(covered) / len(first)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 scripts/module_compare.py", description=__doc__.splitlines()[0])
    parser.add_argument("--check", required=True, help="the check id the report settles, such as T-OBJ-07")
    parser.add_argument("--base", required=True, help="the revision the branch started from, such as origin/main")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--head", default="HEAD")
    source.add_argument(
        "--worktree-preview", action="store_true", help="compare current bytes; never an exit-commit pass"
    )
    parser.add_argument("--report", type=Path, required=True, help="the JSON report, a new file")
    parser.add_argument("--corpus", type=Path, action="append", default=[], help="a corpus manifest; repeatable")
    parser.add_argument("--corpus-root", type=Path, action="append", default=[], help="its root; one per --corpus")
    parser.add_argument("--prefix", action="append", help="a path prefix of the modules; repeatable")
    arguments = parser.parse_args(argv)
    if arguments.report.exists():
        print(f"{arguments.report} exists; the report is a new file", file=sys.stderr)
        return 2
    if len(arguments.corpus) != len(arguments.corpus_root):
        print("give one --corpus-root per --corpus", file=sys.stderr)
        return 2
    try:
        head = git("rev-parse", arguments.head).strip()
        prefixes = arguments.prefix or DEFAULT_PREFIXES
        modules = changed_modules(arguments.base, head, prefixes)
        pending = pending_modules(head, prefixes) if arguments.worktree_preview else set()
        templates: list[sample_scan.Template] = []
        corpora, problems = [], []
        for manifest, root in zip(arguments.corpus, arguments.corpus_root, strict=True):
            loaded, issues, kept = sample_scan.load_corpus(manifest, root)
            templates += loaded
            problems += issues
            corpora.append(kept)
        if arguments.check == "T-OBJ-05":
            # Do not certify an arbitrary one-sample corpus or an explicitly narrowed module set as the M4 exit.
            pinned = ASSIGNMENT / "planning/evidence/m4-planning-samples-20261126.json"
            corpus = json.loads(pinned.read_bytes())
            required = {(item["path"], item["sha256"], item["source"]) for item in corpus["templates"]}
            used = {(item.path, item.sha256, item.source) for item in templates}
            if not required or not required.issubset(used):
                problems.append("not every input of the pinned M4 design-gate corpus was compared")
            if set(prefixes) != set(DEFAULT_PREFIXES):
                problems.append("M4 requires all module prefixes, including test modules")
        if arguments.worktree_preview:
            paths = git("ls-files", "--cached", "--others", "--exclude-standard", "-z", "--", "src").split("\0")
            src = {p: data for p in paths if p and (data := working_file(p)) is not None}
        else:
            src = sample_scan.commit_files(ASSIGNMENT, head, "src")
    except (sample_scan.InputError, OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 2
    listed: list[dict[str, Any]] = []
    failures: list[str] = []
    for relative in sorted(modules.keys() | pending):
        try:
            data = working_file(relative) if arguments.worktree_preview else file_at(head, relative)
        except (sample_scan.InputError, OSError) as error:
            print(str(error), file=sys.stderr)
            return 2
        if data is None:  # added and removed again inside the range
            continue
        rows, problems_of_module = compare(relative, data, templates)
        failures += problems_of_module
        listed.append(
            {
                "path": relative,
                "generated": relative in GENERATED_SCHEMAS,
                "sha256": hashlib.sha256(data).hexdigest(),
                "uncommitted": relative in pending,
                "commits": modules.get(relative, []),
                "model_written": None
                if relative in pending and relative not in GENERATED_SCHEMAS
                else any(item["model_written"] for item in modules.get(relative, [])),
                "comparisons": rows,
                "longest_run": max((row["longest_run"] for row in rows), default=0),
                "largest_share_in_runs": max((row["share_in_runs"] for row in rows), default=0.0),
            }
        )
    findings = sample_scan.scan_files(src)
    criteria = [
        {
            "name": "every module added or changed on the branch is listed against every named sample",
            "passed": bool(listed) and bool(templates) and not problems,
            "modules": len(listed),
            "templates": len(templates),
            "problems": problems,
        },
        {
            "name": f"0 modules share an unattributed run of {MIN_RUN} or more normalized lines with a sample",
            "passed": bool(templates) and not [f for f in failures if "names no attribution" in f],
            "problems": [f for f in failures if "names no attribution" in f],
        },
        {
            "name": "0 modules have 50 percent or more of their lines in such runs with one sample",
            "passed": bool(templates) and not [f for f in failures if "of its lines" in f],
            "problems": [f for f in failures if "of its lines" in f],
        },
        {
            "name": (
                "0 project-defined names, state keys, node names or dictionary keys equal a listed identifier;"
                " 0 ap-invoice-<id> thread ids"
            ),
            "passed": not findings,
            "findings": [vars(finding) for finding in findings],
        },
    ]
    clean = all(item["passed"] for item in criteria)
    report = {
        "schema": "a4-originality-preview/1" if arguments.worktree_preview else REPORT_SCHEMA,
        "mode": "working bytes, not an exit commit" if arguments.worktree_preview else "Git commit",
        "comparison_clean": clean,
        "check_id": arguments.check,
        "range": {"base": arguments.base, "merge_base": git("merge-base", arguments.base, head).strip(), "head": head},
        "normalization": "comments, blank lines and imports removed, white space collapsed (scripts/sample_scan.py)",
        "min_run": MIN_RUN,
        "share_limit": SHARE_LIMIT,
        "corpora": corpora,
        "modules": listed,
        "identifiers": list(sample_scan.SAMPLE_IDENTIFIERS),
        "criteria": criteria,
        "passed": clean and not arguments.worktree_preview,
    }
    sample_scan.write_new(arguments.report, sample_scan.json_bytes(report))
    for item in criteria:
        print(f"{'PASS' if item['passed'] else 'FAIL'}  {item['name']}")
    if arguments.worktree_preview:
        print("PREVIEW ONLY: current working bytes, no exit-commit acceptance")
    return 0 if clean else 1


if __name__ == "__main__":
    raise SystemExit(main())
