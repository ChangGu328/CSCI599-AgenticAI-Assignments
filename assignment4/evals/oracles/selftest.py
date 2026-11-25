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
2. It scans every module of this package with ``ast`` against an allowlist
   (contract Section 8: an oracle imports no model client, no service code,
   no generator module and no network or database library). A module may
   import the standard library (``sys.stdlib_module_names``) except the
   deny-set ``DENIED_STDLIB`` of network, database, process-control and
   dynamic-import modules and except private modules, and modules of
   ``evals.oracles`` itself. The PostgreSQL exporter of the state snapshot
   (``export.py``) is scanned like every other module; it alone may also
   import psycopg and its submodules. Every other import is a finding: a
   model or agent protocol client, a third-party network or database
   library, a generator module, service code or any other module. The scan
   also flags ``exec``, ``eval``, ``compile`` and ``__import__`` used by name
   or as an attribute, and every use of ``__builtins__``, because each can
   run an import that the scan cannot read. The scan reads the source as
   written and flags these direct forms; a name computed at run time, such
   as an attribute fetched by ``getattr`` with a string built in code, is
   beyond what a static scan can see.

It writes JUnit XML (one testcase per oracle and transcript plus one for the
import scan, each named with the check id) and a JSON summary. Both hold paths
relative to the assignment directory and no clock reading, so two runs on one
tree give the same bytes. Every text the XML carries is first cleared of the
characters that XML 1.0 forbids, so the file stays well-formed whatever a
transcript holds. Exit status: 0 when every testcase passes, else 1.

Command, from the assignment directory::

    python3 -m evals.oracles.selftest --junit <path> --report <path>
"""

import argparse
import ast
import sys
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
HEX_DIGITS = frozenset("0123456789abcdef")

# The exporter, relative to the package, and the one library it may import
# beyond the allowlist (contract Section 8: psycopg, run as eval_ro).
EXPORTER = PurePosixPath("export.py")
EXPORTER_ALLOWED = ("psycopg",)

# Kinds of refused import, as findings name them.
NETWORK = "network library"
DATABASE = "database library"
PROCESS = "process control"
DYNAMIC_IMPORT = "dynamic import"
DYNAMIC_CODE = "dynamic code"
PRIVATE = "private module"
OUTSIDE = "neither standard library nor evals.oracles"

# Standard-library modules that no oracle module may import, by kind. A prefix
# matches the module and its submodules. Each opens a way out of a pure
# comparison: a connection, a database, another process, or code loaded by a
# name the scan cannot read. Private modules (a leading underscore, such as
# _socket under socket) are refused by their own rule.
DENIED_STDLIB: tuple[tuple[str, str], ...] = (
    # Sockets, TLS, event loops with transports, protocol clients and servers,
    # and the browser launchers.
    ("socket", NETWORK),
    ("ssl", NETWORK),
    ("asyncio", NETWORK),
    ("socketserver", NETWORK),
    ("http.client", NETWORK),
    ("http.server", NETWORK),
    ("urllib.request", NETWORK),
    ("urllib.robotparser", NETWORK),
    ("xmlrpc", NETWORK),
    ("wsgiref", NETWORK),
    ("ftplib", NETWORK),
    ("smtplib", NETWORK),
    ("poplib", NETWORK),
    ("imaplib", NETWORK),
    ("nntplib", NETWORK),
    ("telnetlib", NETWORK),
    ("webbrowser", NETWORK),
    ("antigravity", NETWORK),
    # The logging handlers that send records over the network, and the
    # configuration listener, which starts a socket server.
    ("logging.handlers", NETWORK),
    ("logging.config", NETWORK),
    # Database files and engines.
    ("sqlite3", DATABASE),
    ("dbm", DATABASE),
    ("shelve", DATABASE),
    # Other processes. os and its platform halves also read environment
    # variables, which no oracle code path may read (contract Section 0).
    ("subprocess", PROCESS),
    ("multiprocessing", PROCESS),
    ("concurrent", PROCESS),
    ("os", PROCESS),
    ("posix", PROCESS),
    ("nt", PROCESS),
    ("pty", PROCESS),
    ("pipes", PROCESS),
    ("ensurepip", PROCESS),
    ("venv", PROCESS),
    ("idlelib", PROCESS),
    # Loading a module, or running code, named by a value: the import
    # machinery, the builtins module (exec, eval, __import__), native
    # libraries, code objects and pickles, and the tools that run code given
    # as text (the interactive console, profilers, debuggers, timeit, doctest,
    # and the unittest loader, which imports modules by name).
    ("importlib", DYNAMIC_IMPORT),
    ("runpy", DYNAMIC_IMPORT),
    ("pkgutil", DYNAMIC_IMPORT),
    ("zipimport", DYNAMIC_IMPORT),
    ("site", DYNAMIC_IMPORT),
    ("pydoc", DYNAMIC_IMPORT),
    ("builtins", DYNAMIC_IMPORT),
    ("ctypes", DYNAMIC_IMPORT),
    ("marshal", DYNAMIC_IMPORT),
    ("pickle", DYNAMIC_IMPORT),
    ("code", DYNAMIC_IMPORT),
    ("codeop", DYNAMIC_IMPORT),
    ("cProfile", DYNAMIC_IMPORT),
    ("profile", DYNAMIC_IMPORT),
    ("trace", DYNAMIC_IMPORT),
    ("timeit", DYNAMIC_IMPORT),
    ("pdb", DYNAMIC_IMPORT),
    ("bdb", DYNAMIC_IMPORT),
    ("doctest", DYNAMIC_IMPORT),
    ("unittest", DYNAMIC_IMPORT),
)
# Standard-library modules whose names start with an underscore but are public.
PUBLIC_DUNDER_MODULES = frozenset({"__future__"})
# Project modules a finding names by what they are; the allowlist refuses them like any other module.
PROJECT_MODULES: tuple[tuple[str, str], ...] = (
    ("evals.world", "generator module"),
    ("src", "service code"),
    ("desk", "service code"),
    ("gate", "service code"),
    ("counterparty", "service code"),
)
# Builtins that run code or import a module given as a value, with the kind a finding names.
DYNAMIC_NAMES: Mapping[str, str] = {
    "exec": DYNAMIC_CODE,
    "eval": DYNAMIC_CODE,
    "compile": DYNAMIC_CODE,
    "__import__": DYNAMIC_IMPORT,
    # breakpoint() imports pdb, or the module PYTHONBREAKPOINT names; help() imports pydoc.
    "breakpoint": DYNAMIC_IMPORT,
    "help": DYNAMIC_IMPORT,
}
# Names that reach the builtins module itself.
BUILTINS_NAMES = frozenset({"builtins", "__builtins__"})
# Longest rendering of an attribute use inside a finding.
USE_LENGTH = 60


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
    """The modules the scan read and every refused import or dynamic use it found."""

    modules: tuple[str, ...]
    findings: tuple[str, ...]


def _relative_path(value: object, where: str) -> PurePosixPath:
    """A POSIX path of printable ASCII, relative to the assignment directory, that cannot leave it."""
    text = as_text(value, where)
    path = PurePosixPath(text)
    if (
        not text
        or not (text.isascii() and text.isprintable())
        or path.is_absolute()
        or ".." in path.parts
        or "\\" in text
    ):
        raise OracleInputError(
            f"{where} is not a relative path of printable ASCII inside the assignment directory: {show(text)}"
        )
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
    gold_shown = show(envelope.gold_path.as_posix())
    if envelope.world_path is not None:
        world_shown = show(envelope.world_path.as_posix())
        try:
            if digest((root / envelope.world_path).read_bytes()) != envelope.world_sha256:
                problems.append(f"world manifest {world_shown} changed since the transcript was built")
        except OSError as error:
            problems.append(f"world manifest {world_shown} cannot be read: {_cause(error)}")
    try:
        gold_bytes, gold_value = read_json(root / envelope.gold_path)
        gold = as_object(gold_value, "gold file")
    except OSError as error:
        problems.append(f"gold file {gold_shown} cannot be read: {_cause(error)}")
        return CaseResult(name, classname, tuple(problems), details)
    except (ValueError, OracleInputError) as error:
        problems.append(f"gold file {gold_shown} is not a JSON object in ASCII: {error}")
        return CaseResult(name, classname, tuple(problems), details)
    if digest(gold_bytes) != envelope.gold_sha256:
        problems.append(f"gold file {gold_shown} changed since the transcript was built; rebuild the transcripts")
    if gold.get("task_id") != envelope.task_id:
        problems.append(f"task_id {show(envelope.task_id)} is not the task id of gold file {gold_shown}")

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
    submodule (``from google import genai``). A relative import that climbs
    above the top-level package names no module of its own; only its names
    are given.
    """
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            module = _absolute_module(node, package)
            if module:
                yield node.lineno, module
            for alias in node.names:
                if alias.name != "*":
                    yield node.lineno, f"{module}.{alias.name}" if module else alias.name


def _within(module: str, prefix: str) -> bool:
    """Whether ``module`` is ``prefix`` or one of its submodules."""
    return module == prefix or module.startswith(f"{prefix}.")


def refused_kind(module: str, package: str = PACKAGE, also_allowed: Sequence[str] = ()) -> str | None:
    """The kind of import the allowlist refuses ``module`` as, or None when it admits the module.

    Admitted: ``package`` and its submodules; the packages that contain it
    (``evals`` for ``evals.oracles``: importing ``package`` already runs
    them); the prefixes of ``also_allowed`` and their submodules; and every
    standard-library module that is neither in ``DENIED_STDLIB`` nor private.
    """
    if _within(module, package) or _within(package, module) or any(_within(module, p) for p in also_allowed):
        return None
    for prefix, kind in (*PROJECT_MODULES, *DENIED_STDLIB):
        if _within(module, prefix):
            return kind
    top = module.partition(".")[0]
    if top.startswith("_") and top not in PUBLIC_DUNDER_MODULES:
        return PRIVATE
    if top in sys.stdlib_module_names:
        return None
    return OUTSIDE


def dynamic_uses(tree: ast.AST) -> Iterator[tuple[int, str, str]]:
    """Every use of a builtin that runs code or imports a module given as a value: (line, use, kind).

    ``exec``, ``eval``, ``compile`` and ``__import__`` count in both forms:
    by name, called or not (``exec(...)``, ``run = exec``), and as an
    attribute (``builtins.__import__``). ``compile`` counts as an attribute
    only of ``builtins`` or ``__builtins__``, because ``re.compile`` and other
    ``compile`` methods are ordinary. Every use of ``__builtins__`` counts
    too, since it reaches all four.
    """
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if node.id in DYNAMIC_NAMES:
                yield node.lineno, node.id, DYNAMIC_NAMES[node.id]
            elif node.id == "__builtins__":
                yield node.lineno, node.id, DYNAMIC_IMPORT
        elif isinstance(node, ast.Attribute) and node.attr in DYNAMIC_NAMES:
            on_builtins = isinstance(node.value, ast.Name) and node.value.id in BUILTINS_NAMES
            if node.attr != "compile" or on_builtins:
                use = ast.unparse(node)
                shown = use if len(use) <= USE_LENGTH else f"{use[: USE_LENGTH - 3]}..."
                yield node.lineno, shown, DYNAMIC_NAMES[node.attr]


def scan_imports(package_dir: Path = PACKAGE_DIR, package: str = PACKAGE) -> ImportScan:
    """Scan every module under ``package_dir``, the exporter included, against the import allowlist."""
    shown_root = PurePosixPath(*package.split("."))
    modules: list[str] = []
    findings: list[str] = []
    for path in sorted(package_dir.rglob("*.py")):
        relative = PurePosixPath(path.relative_to(package_dir).as_posix())
        shown = (shown_root / relative).as_posix()
        modules.append(shown)
        try:
            tree = ast.parse(path.read_bytes(), filename=shown)
        except (OSError, SyntaxError, ValueError) as error:
            findings.append(f"{shown}: cannot be parsed ({type(error).__name__}), so its imports are unchecked")
            continue
        also_allowed = EXPORTER_ALLOWED if relative == EXPORTER else ()
        module_package = ".".join([package, *relative.parent.parts])
        found: list[tuple[int, str]] = []
        for line, module in imported_modules(tree, module_package):
            kind = refused_kind(module, package, also_allowed)
            if kind is not None:
                found.append((line, f"{shown}:{line}: imports {module} ({kind})"))
        for line, use, kind in dynamic_uses(tree):
            found.append((line, f"{shown}:{line}: uses {use} ({kind})"))
        findings.extend(finding for _, finding in sorted(found))
    if not modules:
        findings.append(f"no module found under {shown_root.as_posix()}, so the scan proves nothing")
    return ImportScan(tuple(modules), tuple(findings))


def scan_case(scan: ImportScan) -> CaseResult:
    """The import scan as one testcase; its details state the allowlist it applied."""
    details: dict[str, JsonValue] = {
        "modules": list(scan.modules),
        "allowlist": "standard-library modules outside denied_stdlib that are not private, and modules of "
        f"{PACKAGE}; exec, eval, compile, __import__ and __builtins__ are flagged",
        "denied_stdlib": sorted(prefix for prefix, _ in DENIED_STDLIB),
        "exemptions": [
            {"path": f"{PACKAGE.replace('.', '/')}/{EXPORTER}", "also_allowed": sorted(EXPORTER_ALLOWED)},
        ],
    }
    return CaseResult(f"{CHECK_ID} import scan", PACKAGE, scan.findings, details)


def _xml_char(code: int) -> bool:
    """Whether XML 1.0 allows the character with this code point (production Char)."""
    return code in (0x9, 0xA, 0xD) or 0x20 <= code <= 0xD7FF or 0xE000 <= code <= 0xFFFD or 0x10000 <= code <= 0x10FFFF


def xml_text(text: str) -> str:
    """``text`` with every character that XML 1.0 forbids written as a ``\\uXXXX`` escape.

    ElementTree writes a control character as it is and a lone surrogate as a
    character reference, and either makes the file not well-formed. The
    oracles render snapshot values with ``show`` already; this keeps the
    file readable whatever else reaches a problem text.
    """
    return "".join(char if _xml_char(ord(char)) else f"\\u{ord(char):04x}" for char in text)


def junit_xml(cases: Sequence[CaseResult]) -> bytes:
    """JUnit XML with one testcase per result and a failure element for each failed one."""
    failures = sum(1 for case in cases if case.problems)
    counts = {"tests": str(len(cases)), "failures": str(failures), "errors": "0", "skipped": "0"}
    suites = ET.Element("testsuites", {"name": CHECK_ID, **counts})
    suite = ET.SubElement(suites, "testsuite", {"name": f"{CHECK_ID} oracle registry self-test", **counts})
    for case in cases:
        element = ET.SubElement(suite, "testcase", {"classname": xml_text(case.classname), "name": xml_text(case.name)})
        if case.problems:
            failure = ET.SubElement(
                element, "failure", {"message": xml_text(case.problems[0]), "type": "OracleSelfTestFailure"}
            )
            failure.text = xml_text("\n".join(case.problems))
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
