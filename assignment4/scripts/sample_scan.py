#!/usr/bin/env python3
"""The scan for the names and starting points of the public samples (check T-OBJ-12; plan Section 5; ADR 0017 item 6).

Standard library only. Git is read only, through the helpers of scripts/build_release.py.

Part 1, the identifier scan of src/. The files under src/ of one commit (--commit, default HEAD), read from Git, or
of the working tree (--worktree). In a Python file the AST gives every project-defined name: function and class
names, assigned names (annotated class fields included), arguments, assigned attributes, keyword names of calls,
pattern captures and import aliases, and every string constant, which holds the state keys, node names and
dictionary keys. Each one equal to an identifier of SAMPLE_IDENTIFIERS, the list of plan Section 5, is a finding.
Every other text file (templates, JSON) is scanned for each identifier as a whole word, letter case kept. Every
line of every text file that holds "ap-invoice-" is a thread-id finding. A Python file that does not parse is a
finding of its own, because it could not be scanned.

Part 2, the starting points. For each service package (src/desk, src/gate, src/counterparty), the first commit
reachable from --commit that adds a file under it, and the files of the package at that commit. Each file is
compared with every template of a corpus pinned by SHA-256 (--corpus, a manifest of schema a4-template-corpus/1
that lists each template's path below --corpus-root, its SHA-256, its source and its kind; a template whose bytes
do not match its digest is not used and is a problem): byte equality, and the longest run of shared normalized
lines. Normalized lines are the lines with comments, blank lines and imports removed and white space collapsed
(for a Python file, comments by the tokenizer and import statements by the AST, whatever their length). A run of
MIN_RUN (6) or more lines is a finding. A byte-equal file with no normalized line (an empty file, or one of
comments and imports only) holds no starter code; it is listed apart and is not a finding. Without --corpus the
comparison is not evaluated, which fails the check.

The report is JSON written to a new file (an existing file is never overwritten): every finding with its path,
line, kind and name, the first commit and the comparison of each service, the corpus manifest's SHA-256 and each
template's digest, and the identifier list. It holds paths relative to the assignment directory or to the corpus
root and no clock reading; it never copies template text.

Usage: python3 scripts/sample_scan.py --report FILE [--commit REV | --worktree] [--corpus MANIFEST --corpus-root DIR]

Exit status: 0 when every criterion passes, 1 when one fails or was not evaluated, 2 when an input cannot be read.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import io
import json
import re
import sys
import tokenize
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from pathlib import Path, PurePosixPath
from typing import Any

import build_release

ASSIGNMENT = Path(__file__).resolve().parent.parent
REPORT_SCHEMA = "a4-exit-check/1"
CHECK_ID = "T-OBJ-12"
CORPUS_SCHEMA = "a4-template-corpus/1"
# Plan Section 5, "Names and starting points" (ADR 0017 item 6): the identifier sets that mark the public samples, in
# the plan's order. The thread-id form ap-invoice-<id> is THREAD_ID below.
SAMPLE_IDENTIFIERS: tuple[str, ...] = (
    "PlanExecute",
    "Act",
    "Response",
    "past_steps",
    "should_end",
    "human_approve",
    "post_to_erp",
    "escalate",
    "notify_approver",
    "AUTO_APPROVE_THRESHOLD",
    "APState",
    "grade_documents",
    "transform_query",
    "decide_to_generate",
    "is_sufficient",
    "knowledge_gap",
    "follow_up_queries",
    "save_memory",
    "upsert_memory",
    "manage_memory",
    "send_task",
    "list_remote_agents",
    "RemoteAgentConnections",
    "security_screen",
    "require_user_input",
)
THREAD_ID = "ap-invoice-"
SERVICES = ("desk", "gate", "counterparty")
MIN_RUN = 6
SKIPPED_DIRECTORIES = frozenset({"__pycache__"})
WORD = r"(?<![A-Za-z0-9_]){}(?![A-Za-z0-9_])"


class InputError(Exception):
    """An input of the scan cannot be read; the scan cannot run."""


@dataclass(frozen=True, order=True)
class Finding:
    """One name, key or text in src/ that equals a listed identifier, or one thread id, or an unparsed file."""

    path: str
    line: int
    kind: str
    name: str


# Part 1: the identifier scan ---------------------------------------------------------------------------------------


def python_names(tree: ast.AST) -> Iterable[tuple[int, str, str]]:
    """Each (line, kind, name) of a project-defined name or a string constant in a parsed module."""
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            yield node.lineno, "definition", node.name
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            yield node.lineno, "assigned name", node.id
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
            yield node.lineno, "assigned attribute", node.attr
        elif isinstance(node, ast.arg):
            yield node.lineno, "argument", node.arg
        elif isinstance(node, ast.keyword) and node.arg is not None:
            yield node.lineno, "keyword", node.arg
        elif isinstance(node, ast.MatchAs | ast.MatchStar) and node.name is not None:
            yield node.lineno, "pattern capture", node.name
        elif isinstance(node, ast.MatchMapping) and node.rest is not None:
            yield node.lineno, "pattern capture", node.rest
        elif isinstance(node, ast.alias):
            yield node.lineno, "import", node.asname or node.name.rsplit(".", 1)[-1]
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.lineno, "string", node.value


def thread_ids(path: str, text: str) -> list[Finding]:
    return [
        Finding(path, number, "thread id", THREAD_ID)
        for number, line in enumerate(text.splitlines(), 1)
        if THREAD_ID in line
    ]


def scan_python(path: str, text: str, identifiers: frozenset[str]) -> list[Finding]:
    try:
        tree = ast.parse(text, filename=path)
    except (SyntaxError, ValueError) as error:
        return [Finding(path, getattr(error, "lineno", 0) or 0, "unparsed", type(error).__name__)]
    found = [Finding(path, line, kind, name) for line, kind, name in python_names(tree) if name in identifiers]
    return found + thread_ids(path, text)


def scan_text(path: str, text: str, identifiers: Iterable[str]) -> list[Finding]:
    patterns = [(name, re.compile(WORD.format(re.escape(name)))) for name in identifiers]
    found = [
        Finding(path, number, "text", name)
        for number, line in enumerate(text.splitlines(), 1)
        for name, pattern in patterns
        if pattern.search(line)
    ]
    return found + thread_ids(path, text)


def as_text(data: bytes) -> str | None:
    """The file as text, or None for a binary file (a NUL byte or not UTF-8)."""
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def is_skipped(path: str) -> bool:
    return any(part in SKIPPED_DIRECTORIES for part in PurePosixPath(path).parts)


def scan_files(files: Mapping[str, bytes], identifiers: Iterable[str] = SAMPLE_IDENTIFIERS) -> list[Finding]:
    """Every finding of the identifier scan in the given files (path to bytes)."""
    wanted = frozenset(identifiers)
    found: list[Finding] = []
    for path, data in sorted(files.items()):
        text = as_text(data)
        if is_skipped(path) or text is None:
            continue
        found += scan_python(path, text, wanted) if path.endswith(".py") else scan_text(path, text, sorted(wanted))
    return sorted(found)


def worktree_files(directory: Path, prefix: str = "src") -> dict[str, bytes]:
    """The files below a directory of the working tree, named prefix/<relative path>."""
    return {
        f"{prefix}/{path.relative_to(directory).as_posix()}": path.read_bytes()
        for path in sorted(directory.rglob("*"))
        if path.is_file() and not is_skipped(path.relative_to(directory).as_posix())
    }


def commit_id(repository: Path, commit: str) -> str:
    if not commit or commit.startswith("-"):
        raise InputError(f"{commit!r} is not a revision")
    try:
        return (
            build_release.git(repository, "rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}").decode().strip()
        )
    except build_release.GitReadError as error:
        raise InputError(f"no commit is named {commit!r}") from error


def commit_files(repository: Path, commit: str, subdirectory: str) -> dict[str, bytes]:
    """The files below a subdirectory of the assignment directory at a commit, named by their assignment path."""
    try:
        prefix = build_release.resolve_prefix(repository, None)
        location = f"{prefix}/{subdirectory}" if prefix else subdirectory
        listing = build_release.git(repository, "ls-tree", "-r", "-z", "--full-tree", f"{commit}:{location}")
        found: list[tuple[str, str]] = []
        for record in listing.split(b"\0"):
            if not record:
                continue
            meta, _, raw = record.partition(b"\t")
            mode, kind, name = meta.decode("ascii").split(" ")
            if kind == "blob" and mode in build_release.FILE_MODES:
                found.append((f"{subdirectory}/{raw.decode('utf-8', errors='backslashreplace')}", name))
        contents = build_release.read_blobs(repository, [name for _, name in found])
    except build_release.GitReadError as error:
        raise InputError(str(error)) from error
    return {path: contents[name] for path, name in found}


# Part 2: the starting points ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Template:
    """One pinned template of the corpus."""

    path: str
    sha256: str
    source: str
    kind: str
    lines: tuple[str, ...]


def collapse(line: str) -> str:
    return " ".join(line.split())


def python_skips(text: str) -> tuple[set[int], dict[int, int]] | None:
    """The line numbers of import statements and, per line, the column where a comment starts; None if unparsable."""
    try:
        tree = ast.parse(text)
        tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (SyntaxError, ValueError, tokenize.TokenError):
        return None
    imports = {
        number
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for number in range(node.lineno, (node.end_lineno or node.lineno) + 1)
    }
    comments = {token.start[0]: token.start[1] for token in tokens if token.type == tokenize.COMMENT}
    return imports, comments


def normalized_lines(path: str, data: bytes) -> list[str]:
    """The lines with comments, blank lines and imports removed and white space collapsed."""
    text = data.decode("utf-8", errors="replace")
    skips = python_skips(text) if path.endswith((".py", ".py.txt")) else None
    imports, comments = skips if skips is not None else (set(), {})
    lines = []
    for number, raw in enumerate(text.splitlines(), 1):
        if number in imports:
            continue
        line = collapse(raw[: comments[number]] if number in comments else raw)
        if not line or line.startswith(("#", "//")):
            continue
        if skips is None and re.match(r"(?:import|from)\s", line):
            continue
        lines.append(line)
    return lines


def longest_run(first: Sequence[str], second: Sequence[str]) -> tuple[int, int, int]:
    """The size of the longest run of equal lines and its 1-based start in each sequence (0 when there is none)."""
    match = SequenceMatcher(None, first, second, autojunk=False).find_longest_match(0, len(first), 0, len(second))
    return (match.size, match.a + 1, match.b + 1) if match.size else (0, 0, 0)


def shared_windows(first: Sequence[str], second: Sequence[str], size: int = MIN_RUN) -> int:
    """The number of distinct runs of size lines of the first sequence that also occur in the second."""
    windows = {tuple(second[index : index + size]) for index in range(len(second) - size + 1)}
    return len({tuple(first[index : index + size]) for index in range(len(first) - size + 1)} & windows)


def load_corpus(manifest: Path, root: Path) -> tuple[list[Template], list[str], dict[str, Any]]:
    """The templates whose bytes match their pinned digests, the problems, and what the report keeps of the manifest."""
    try:
        data = manifest.read_bytes()
        value = json.loads(data.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise InputError(f"cannot read the corpus manifest {manifest.name}: {type(error).__name__}") from error
    if (
        not isinstance(value, dict)
        or value.get("schema") != CORPUS_SCHEMA
        or not isinstance(value.get("templates"), list)
    ):
        raise InputError(f"the corpus manifest {manifest.name} is not of schema {CORPUS_SCHEMA} with a templates list")
    templates, problems, listed = [], [], []
    for item in value["templates"]:
        if not isinstance(item, dict) or not all(isinstance(item.get(name), str) for name in ("path", "sha256")):
            problems.append(f"a template entry lacks path or sha256: {item!r}"[:200])
            continue
        relative = build_release.relative_path(item["path"], "a template path")
        listed.append({name: item.get(name) for name in ("path", "sha256", "source", "kind")})
        try:
            body = (root / relative).read_bytes()
        except OSError:
            problems.append(f"template {relative} cannot be read below the corpus root")
            continue
        if hashlib.sha256(body).hexdigest() != item["sha256"]:
            problems.append(f"template {relative} does not match its pinned SHA-256; it is not used")
            continue
        templates.append(
            Template(
                relative,
                item["sha256"],
                str(item.get("source", "")),
                str(item.get("kind", "")),
                tuple(normalized_lines(relative, body)),
            )
        )
    kept = {
        "manifest": manifest.name,
        "manifest_sha256": hashlib.sha256(data).hexdigest(),
        "label": value.get("label"),
        "templates": listed,
    }
    return templates, problems, kept


def first_commit(repository: Path, commit: str, service: str) -> tuple[str, str] | None:
    """The first commit reachable from commit that adds a file under src/<service>, with its committer date."""
    try:
        output = build_release.git(
            repository, "log", "--diff-filter=A", "--reverse", "--format=%H %cI", commit, "--", f"src/{service}"
        ).decode("ascii")
    except build_release.GitReadError as error:
        raise InputError(str(error)) from error
    lines = [line.split() for line in output.splitlines() if line.strip()]
    return (lines[0][0], lines[0][1]) if lines else None


def compare_service(files: Mapping[str, bytes], templates: Sequence[Template]) -> dict[str, Any]:
    """Byte equality and runs of MIN_RUN or more normalized lines between a package's files and every template."""
    equal: list[dict[str, str]] = []
    trivial: list[dict[str, str]] = []
    runs: list[dict[str, Any]] = []
    longest = 0
    for path, data in sorted(files.items()):
        if is_skipped(path):
            continue
        digest = hashlib.sha256(data).hexdigest()
        lines = normalized_lines(path, data)
        for template in templates:
            if digest == template.sha256:
                (equal if lines else trivial).append({"file": path, "template": template.path})
            size, at_file, at_template = longest_run(lines, template.lines)
            longest = max(longest, size)
            if size >= MIN_RUN:
                runs.append(
                    {
                        "file": path,
                        "template": template.path,
                        "longest_run": size,
                        "file_normalized_line": at_file,
                        "template_normalized_line": at_template,
                        "shared_runs_of_6": shared_windows(lines, template.lines),
                    }
                )
    return {
        "byte_equal": equal,
        "byte_equal_without_content": trivial,
        "runs_of_6_or_more": runs,
        "longest_run_with_any_template": longest,
    }


# The check ---------------------------------------------------------------------------------------------------------


def check(
    *,
    repository: Path = ASSIGNMENT,
    commit: str = "HEAD",
    worktree: Path | None = None,
    corpus: tuple[Path, Path] | None = None,
) -> dict[str, Any]:
    """The T-OBJ-12 report."""
    reference = commit_id(repository, commit)
    if worktree is not None:
        files = worktree_files(worktree)
        scanned = "the working tree's src/"
    else:
        files = commit_files(repository, reference, "src")
        scanned = f"src/ of commit {reference}"
    findings = scan_files(files)
    names = [finding for finding in findings if finding.kind not in ("thread id", "unparsed")]
    threads = [finding for finding in findings if finding.kind == "thread id"]
    unparsed = [finding for finding in findings if finding.kind == "unparsed"]
    templates: list[Template] = []
    corpus_problems: list[str] = []
    corpus_kept: dict[str, Any] | None = None
    if corpus is not None:
        templates, corpus_problems, corpus_kept = load_corpus(*corpus)
    services: list[dict[str, Any]] = []
    for service in SERVICES:
        first = first_commit(repository, reference, service)
        if first is None:
            services.append({"service": service, "first_commit": None})
            continue
        package = commit_files(repository, first[0], f"src/{service}")
        entry: dict[str, Any] = {
            "service": service,
            "first_commit": first[0],
            "first_commit_date": first[1],
            "files_at_first_commit": len([path for path in package if not is_skipped(path)]),
        }
        if corpus is not None:
            entry.update(compare_service(package, templates))
        services.append(entry)
    checks: list[dict[str, Any]] = []

    def add(name: str, problems: list[str], **detail: Any) -> None:
        checks.append({"name": name, "passed": not problems, "problems": problems, **detail})

    missing_services = [entry["service"] for entry in services if entry["first_commit"] is None]
    if corpus is None:
        not_run = ["no pinned template corpus was given (--corpus), so the comparison did not run: not evaluated"]
        add("for 3 of 3 services 0 files byte-equal with any pinned template", not_run, status="not evaluated")
        add(
            "for 3 of 3 services 0 runs of 6 or more shared normalized lines with any pinned template",
            not_run,
            status="not evaluated",
        )
    else:
        base = [f"service {name} has no commit that adds src/{name}" for name in missing_services] + corpus_problems
        if not templates:
            base.append("the corpus holds no usable template")
        add(
            "for 3 of 3 services 0 files byte-equal with any pinned template",
            base
            + [
                f"{item['file']} equals {item['template']}"
                for entry in services
                for item in entry.get("byte_equal", [])
            ],
            templates_compared=len(templates),
        )
        add(
            "for 3 of 3 services 0 runs of 6 or more shared normalized lines with any pinned template",
            base
            + [
                f"{item['file']} shares {item['longest_run']} normalized lines with {item['template']}"
                for entry in services
                for item in entry.get("runs_of_6_or_more", [])
            ],
            templates_compared=len(templates),
        )
    add(
        "0 project-defined names, state keys, node names or dictionary keys equal a listed identifier",
        [f"{item.path}:{item.line} {item.kind} {item.name}" for item in names],
        findings=len(names),
    )
    add(
        "0 thread ids of the form ap-invoice-<id>",
        [f"{item.path}:{item.line}" for item in threads],
        findings=len(threads),
    )
    add("every Python file of src/ parses", [f"{item.path}:{item.line} {item.name}" for item in unparsed])
    return {
        "schema": REPORT_SCHEMA,
        "check_id": CHECK_ID,
        "passed": all(entry["passed"] for entry in checks),
        "inputs": {
            "commit": reference,
            "scanned": scanned,
            "corpus": corpus_kept,
            "corpus_root": "given on the command line; not recorded (a local path)" if corpus is not None else None,
        },
        "identifiers": {
            "source": "plan Section 5, Names and starting points",
            "names": list(SAMPLE_IDENTIFIERS),
            "thread_id": f"{THREAD_ID}<id>",
        },
        "scan": {
            "files": len([path for path in files if not is_skipped(path)]),
            "python_files": len([path for path in files if path.endswith(".py") and not is_skipped(path)]),
            "findings": [asdict(finding) for finding in findings],
        },
        "normalization": "comments, blank lines and imports removed, white space collapsed (Python: tokenizer, AST)",
        "services": services,
        "checks": checks,
    }


def json_bytes(value: Mapping[str, Any]) -> bytes:
    return (json.dumps(value, indent=1, sort_keys=True, ensure_ascii=True) + "\n").encode("ascii")


def write_new(path: Path, data: bytes) -> None:
    """Write data to a file that must not exist yet."""
    with path.open("xb") as handle:
        handle.write(data)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python3 scripts/sample_scan.py", description=__doc__.splitlines()[0])
    parser.add_argument("--report", type=Path, required=True, help="the JSON report, a new file")
    parser.add_argument("--commit", default="HEAD", help="the commit whose src/ is scanned and whose history is read")
    parser.add_argument("--worktree", action="store_true", help="scan the working tree's src/ instead of the commit's")
    parser.add_argument("--corpus", type=Path, help="the manifest of the pinned templates (a4-template-corpus/1)")
    parser.add_argument("--corpus-root", type=Path, help="the directory that the manifest's template paths start from")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    arguments = parser.parse_args(argv)
    if (arguments.corpus is None) != (arguments.corpus_root is None):
        parser.error("--corpus and --corpus-root go together")
    try:
        result = check(
            commit=arguments.commit,
            worktree=ASSIGNMENT / "src" if arguments.worktree else None,
            corpus=(arguments.corpus, arguments.corpus_root) if arguments.corpus is not None else None,
        )
        write_new(arguments.report, json_bytes(result))
    except FileExistsError:
        print(f"error: the report {arguments.report.name} exists; reports are written to a new file", file=sys.stderr)
        return 2
    except (InputError, OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    for entry in result["checks"]:
        print(f"{CHECK_ID} {'pass' if entry['passed'] else 'FAIL'}  {entry['name']}")
        for problem in entry["problems"][:5]:
            print(f"    {problem}")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
