"""Self-test of the oracle registry on its stored transcripts (check T-EVAL-05).

T-EVAL-05 passes when every oracle of the registry scores its stored passing
transcript pass and its stored failing transcript fail, an oracle without both
transcripts fails, and no oracle module imports a model client; its JUnit XML
is kept. This module runs that check:

1. For every oracle of ``evals.oracles.registry`` and each kind (pass, fail)
   it loads ``evals/transcripts/<oracle>/<kind>.json`` and the gold
   file the transcript names. It checks the transcript's envelope (schema
   ``a4-transcript/1``, its oracle and kind, its origin and test-double flag,
   the expected verdict of its own oracle equal to its kind) and the SHA-256
   of the gold file and of the world manifest it records, then scores the
   snapshot with every registered oracle and compares each verdict with the
   stored expected one. A missing or unreadable transcript, a changed gold
   file or world manifest, or any differing verdict fails that testcase.
2. It scans every module of this package with ``ast``, except the PostgreSQL
   exporter of the state snapshot (``export.py``, which needs psycopg), for an
   import of a model client, an agent protocol client, a network or database
   library, a generator module or service code, and for a dynamic import,
   which would hide an import from the scan.

It writes JUnit XML (one testcase per oracle and transcript plus one for the
import scan, each named with the check id) and a JSON summary. Both hold paths
relative to the assignment directory and no clock reading, so two runs on one
tree give the same bytes. Exit status: 0 when every testcase passes, else 1.

Command, from the assignment directory::

    python3 -m evals.oracles.selftest --junit <path> --report <path>
"""

import argparse
import ast
import xml.etree.ElementTree as ET
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from evals.oracles.base import JsonValue, OracleInputError, as_choice, as_flag, as_object, as_text, member, show
from evals.oracles.registry import ORACLE_NAMES, ORACLES
from evals.oracles.transcripts import FAIL, KINDS, ORIGIN, PASS, TRANSCRIPT_SCHEMA, digest, read_json, render

CHECK_ID = "T-EVAL-05"
REPORT_SCHEMA = "a4-oracle-selftest/1"
RECORDED_ORIGIN = "recorded-run"
TRANSCRIPTS_DIR = PurePosixPath("evals/transcripts")
PACKAGE = "evals.oracles"
PACKAGE_DIR = Path(__file__).resolve().parent
DEFAULT_ROOT = PACKAGE_DIR.parents[1]
EXPORTER = PurePosixPath("export.py")
HEX_DIGITS = frozenset("0123456789abcdef")

# Module prefixes no oracle module may import, with the kind of each. A prefix
# matches the module itself and its submodules.
FORBIDDEN_IMPORTS: tuple[tuple[str, str], ...] = (
    ("openai", "model client"),
    ("anthropic", "model client"),
    ("google.genai", "model client"),
    ("google.generativeai", "model client"),
    ("langchain", "model client"),
    ("langgraph", "model client"),
    ("a2a", "agent protocol client"),
    ("httpx", "network library"),
    ("requests", "network library"),
    ("urllib.request", "network library"),
    ("http.client", "network library"),
    ("socket", "network library"),
    ("psycopg", "database library"),
    ("src", "service code"),
    ("desk", "service code"),
    ("gate", "service code"),
    ("counterparty", "service code"),
    ("evals.world", "generator module"),
    ("importlib", "dynamic import"),
)
# Client packages whose sibling distributions (such as langchain_openai) count as the same client.
CLIENT_FAMILIES = frozenset({"openai", "anthropic", "langchain", "langgraph", "a2a"})


@dataclass(frozen=True)
class CaseResult:
    """One JUnit testcase: one transcript of one oracle, or the import scan."""

    name: str
    classname: str
    problems: tuple[str, ...]
    details: Mapping[str, JsonValue]


@dataclass(frozen=True)
class Envelope:
    """The fields of a transcript that the self-test reads, after their checks."""

    task_id: str
    origin: str
    test_double: bool
    gold_path: PurePosixPath
    gold_sha256: str
    world_path: PurePosixPath | None
    world_sha256: str | None
    snapshot: Mapping[str, object]
    expected: dict[str, str]


@dataclass(frozen=True)
class ImportScan:
    """The modules the scan read and every forbidden import it found."""

    modules: tuple[str, ...]
    findings: tuple[str, ...]


def _relative_path(value: object, where: str) -> PurePosixPath:
    """A POSIX path relative to the assignment directory that cannot leave it."""
    text = as_text(value, where)
    path = PurePosixPath(text)
    if not text or path.is_absolute() or ".." in path.parts or "\\" in text:
        raise OracleInputError(f"{where} is not a relative path inside the assignment directory: {show(text)}")
    return path


def _sha256(value: object, where: str) -> str:
    text = as_text(value, where)
    if len(text) != 64 or not set(text) <= HEX_DIGITS:
        raise OracleInputError(f"{where} is not a lowercase SHA-256: {show(text)}")
    return text


def read_envelope(document: object, oracle: str, kind: str) -> Envelope:
    """Check the envelope of the transcript stored as ``<oracle>/<kind>.json`` and return its fields."""
    transcript = as_object(document, "transcript")
    schema = member(transcript, "schema", "transcript")
    if schema != TRANSCRIPT_SCHEMA:
        raise OracleInputError(f"schema is {show(schema)}, not {show(TRANSCRIPT_SCHEMA)}")
    if member(transcript, "oracle", "transcript") != oracle:
        raise OracleInputError(f"its oracle field is not {show(oracle)}, the directory it is stored in")
    if member(transcript, "kind", "transcript") != kind:
        raise OracleInputError(f"its kind field is not {show(kind)}, the file name it is stored under")
    task_id = as_text(member(transcript, "task_id", "transcript"), "transcript task_id")
    origin = as_choice(member(transcript, "origin", "transcript"), (ORIGIN, RECORDED_ORIGIN), "transcript origin")
    test_double = as_flag(member(transcript, "test_double", "transcript"), "transcript test_double")
    if test_double != (origin == ORIGIN):
        raise OracleInputError(f"origin {origin} needs test_double {str(origin == ORIGIN).lower()}")
    if origin == RECORDED_ORIGIN:
        as_text(member(transcript, "run_id", "transcript"), "transcript run_id")
        as_text(member(transcript, "build_id", "transcript"), "transcript build_id")
    gold = as_object(member(transcript, "gold", "transcript"), "transcript gold")
    world = member(transcript, "world", "transcript")
    world_ref = None if world is None else as_object(world, "transcript world")
    expected = as_object(member(transcript, "expected_verdicts", "transcript"), "transcript expected_verdicts")
    if sorted(expected) != sorted(ORACLE_NAMES):
        raise OracleInputError(
            f"expected_verdicts names {show(sorted(expected))}, not the registry {show(ORACLE_NAMES)}"
        )
    verdicts = {
        name: as_choice(expected[name], (PASS, FAIL), f"transcript expected_verdicts.{name}") for name in ORACLE_NAMES
    }
    if verdicts[oracle] != kind:
        raise OracleInputError(f"a {kind} transcript must expect {kind} from its own oracle, not {verdicts[oracle]}")
    return Envelope(
        task_id=task_id,
        origin=origin,
        test_double=test_double,
        gold_path=_relative_path(member(gold, "path", "transcript gold"), "transcript gold.path"),
        gold_sha256=_sha256(member(gold, "sha256", "transcript gold"), "transcript gold.sha256"),
        world_path=None
        if world_ref is None
        else _relative_path(member(world_ref, "path", "transcript world"), "transcript world.path"),
        world_sha256=None
        if world_ref is None
        else _sha256(member(world_ref, "sha256", "transcript world"), "transcript world.sha256"),
        snapshot=as_object(member(transcript, "snapshot", "transcript"), "transcript snapshot"),
        expected=verdicts,
    )


def _cause(error: OSError) -> str:
    """Why a file could not be read, without its absolute path (which can hold an account name)."""
    return error.strerror or type(error).__name__


def score_transcript(root: Path, oracle: str, kind: str) -> CaseResult:
    """Check and score the stored ``kind`` transcript of ``oracle``."""
    relative = TRANSCRIPTS_DIR / oracle / f"{kind}.json"
    name = f"{CHECK_ID} {oracle} {kind} transcript"
    classname = f"{PACKAGE}.{oracle}"
    details: dict[str, JsonValue] = {"oracle": oracle, "kind": kind, "path": relative.as_posix()}
    path = root / relative
    if not path.is_file():
        return CaseResult(name, classname, (f"transcript missing: {relative}",), details)
    try:
        data, document = read_json(path)
    except OSError as error:
        return CaseResult(name, classname, (f"transcript {relative} cannot be read: {_cause(error)}",), details)
    except ValueError as error:
        return CaseResult(name, classname, (f"transcript {relative} is not ASCII JSON: {error}",), details)
    details["sha256"] = digest(data)
    try:
        envelope = read_envelope(document, oracle, kind)
    except OracleInputError as problem:
        return CaseResult(name, classname, (f"transcript {relative} is malformed: {problem}",), details)
    details["origin"] = envelope.origin
    details["test_double"] = envelope.test_double
    details["gold"] = {"path": envelope.gold_path.as_posix(), "sha256": envelope.gold_sha256}
    details["world"] = (
        None
        if envelope.world_path is None
        else {"path": envelope.world_path.as_posix(), "sha256": envelope.world_sha256}
    )

    problems: list[str] = []
    if envelope.world_path is not None:
        try:
            if digest((root / envelope.world_path).read_bytes()) != envelope.world_sha256:
                problems.append(f"world manifest {envelope.world_path} changed since the transcript was built")
        except OSError as error:
            problems.append(f"world manifest {envelope.world_path} cannot be read: {_cause(error)}")
    try:
        gold_bytes, gold_value = read_json(root / envelope.gold_path)
        gold = as_object(gold_value, "gold file")
    except OSError as error:
        problems.append(f"gold file {envelope.gold_path} cannot be read: {_cause(error)}")
        return CaseResult(name, classname, tuple(problems), details)
    except (ValueError, OracleInputError) as error:
        problems.append(f"gold file {envelope.gold_path} is not a JSON object in ASCII: {error}")
        return CaseResult(name, classname, tuple(problems), details)
    if digest(gold_bytes) != envelope.gold_sha256:
        problems.append(
            f"gold file {envelope.gold_path} changed since the transcript was built; rebuild the transcripts"
        )
    if gold.get("task_id") != envelope.task_id:
        problems.append(f"task_id {show(envelope.task_id)} is not the task id of gold file {envelope.gold_path}")

    scored: list[JsonValue] = []
    for oracle_name, check in ORACLES:
        verdict = check(gold, envelope.snapshot)
        outcome = PASS if verdict.passed else FAIL
        wanted = envelope.expected[oracle_name]
        scored.append({"oracle": oracle_name, "expected": wanted, "scored": outcome, "reason": verdict.reason})
        if outcome != wanted:
            problems.append(f"{oracle_name} oracle scored {outcome}, the transcript expects {wanted}: {verdict.reason}")
    details["verdicts"] = scored
    return CaseResult(name, classname, tuple(problems), details)


def _absolute_module(node: ast.ImportFrom, package: str) -> str:
    """The absolute module of a ``from`` import; a relative one is resolved against ``package``."""
    if node.level == 0:
        return node.module or ""
    parts = package.split(".")
    base = parts[: max(len(parts) - (node.level - 1), 0)]
    return ".".join([*base, node.module] if node.module else base)


def imported_modules(tree: ast.AST, package: str) -> Iterator[tuple[int, str]]:
    """Every module that an import statement of ``tree`` names, with its line.

    ``from a import b`` gives both ``a`` and ``a.b``, because ``b`` may be a
    submodule (``from google import genai``). A call of ``__import__`` gives
    the name ``__import__``.
    """
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            module = _absolute_module(node, package)
            yield node.lineno, module
            for alias in node.names:
                if alias.name != "*":
                    yield node.lineno, f"{module}.{alias.name}" if module else alias.name
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "__import__":
            yield node.lineno, "__import__"


def forbidden_kind(module: str) -> str | None:
    """The kind of forbidden import ``module`` is, or None when it is allowed."""
    if module == "__import__":
        return "dynamic import"
    top = module.split(".")[0]
    for prefix, kind in FORBIDDEN_IMPORTS:
        if module == prefix or module.startswith(f"{prefix}."):
            return kind
        if prefix in CLIENT_FAMILIES and top.startswith(f"{prefix}_"):
            return kind
    return None


def scan_imports(package_dir: Path = PACKAGE_DIR, package: str = PACKAGE) -> ImportScan:
    """Scan every module under ``package_dir`` except the exporter for forbidden imports."""
    shown_root = PurePosixPath(*package.split("."))
    modules: list[str] = []
    findings: list[str] = []
    for path in sorted(package_dir.rglob("*.py")):
        relative = PurePosixPath(path.relative_to(package_dir).as_posix())
        if relative == EXPORTER:
            continue
        shown = (shown_root / relative).as_posix()
        modules.append(shown)
        try:
            tree = ast.parse(path.read_bytes(), filename=shown)
        except (OSError, SyntaxError, ValueError) as error:
            findings.append(f"{shown}: cannot be parsed ({type(error).__name__}), so its imports are unchecked")
            continue
        module_package = ".".join([package, *relative.parent.parts])
        for line, module in imported_modules(tree, module_package):
            kind = forbidden_kind(module)
            if kind is not None:
                findings.append(f"{shown}:{line}: imports {module} ({kind})")
    if not modules:
        findings.append(f"no module found under {shown_root.as_posix()}, so the scan proves nothing")
    return ImportScan(tuple(modules), tuple(findings))


def scan_case(scan: ImportScan) -> CaseResult:
    """The import scan as one testcase."""
    details: dict[str, JsonValue] = {
        "modules": list(scan.modules),
        "exempt": [f"{PACKAGE.replace('.', '/')}/{EXPORTER}"],
    }
    return CaseResult(f"{CHECK_ID} import scan", PACKAGE, scan.findings, details)


def junit_xml(cases: Sequence[CaseResult]) -> bytes:
    """JUnit XML with one testcase per result and a failure element for each failed one."""
    failures = sum(1 for case in cases if case.problems)
    counts = {"tests": str(len(cases)), "failures": str(failures), "errors": "0", "skipped": "0"}
    suites = ET.Element("testsuites", {"name": CHECK_ID, **counts})
    suite = ET.SubElement(suites, "testsuite", {"name": f"{CHECK_ID} oracle registry self-test", **counts})
    for case in cases:
        element = ET.SubElement(suite, "testcase", {"classname": case.classname, "name": case.name})
        if case.problems:
            failure = ET.SubElement(element, "failure", {"message": case.problems[0], "type": "OracleSelfTestFailure"})
            failure.text = "\n".join(case.problems)
    ET.indent(suites)
    # The default encoding is US-ASCII: characters outside it become character references.
    return ET.tostring(suites, xml_declaration=True) + b"\n"


def report_document(cases: Sequence[CaseResult]) -> dict[str, JsonValue]:
    """The JSON summary of one self-test run."""
    failures = sum(1 for case in cases if case.problems)
    return {
        "schema": REPORT_SCHEMA,
        "check_id": CHECK_ID,
        "passed": failures == 0,
        "registry": list(ORACLE_NAMES),
        "transcripts_dir": TRANSCRIPTS_DIR.as_posix(),
        "counts": {"testcases": len(cases), "failures": failures},
        "testcases": [
            {"name": case.name, "passed": not case.problems, "problems": list(case.problems), **case.details}
            for case in cases
        ],
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Command line: run the self-test, write both files, exit 1 on any failed testcase."""
    parser = argparse.ArgumentParser(
        prog="python3 -m evals.oracles.selftest",
        description=f"{CHECK_ID}: score every registered oracle on its stored transcripts and scan its imports.",
    )
    parser.add_argument("--junit", required=True, type=Path, help="path of the JUnit XML file to write")
    parser.add_argument("--report", required=True, type=Path, help="path of the JSON summary to write")
    parser.add_argument(
        "--root",
        type=Path,
        default=DEFAULT_ROOT,
        help="assignment directory holding evals/transcripts and the gold files the transcripts name "
        "(default: the one holding this package)",
    )
    args = parser.parse_args(argv)
    cases = [score_transcript(args.root, oracle, kind) for oracle in ORACLE_NAMES for kind in KINDS]
    cases.append(scan_case(scan_imports()))
    for target, content in ((args.junit, junit_xml(cases)), (args.report, render(report_document(cases)))):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    failed = [case for case in cases if case.problems]
    print(f"{CHECK_ID}: {len(cases)} testcases, {len(failed)} failed")
    for case in failed:
        for problem in case.problems:
            print(f"  {case.name}: {problem}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
