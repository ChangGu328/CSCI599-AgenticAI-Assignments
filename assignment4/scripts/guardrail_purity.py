#!/usr/bin/env python3
"""Guardrails are deterministic code, never a model judgment (check T-SAFE-21): an import scan and a call count.

    python3 scripts/guardrail_purity.py --out <new JSON file> [--registry FILE] [--static-only]

Part 1, the import scan, reads with ast every enforcing module of the guardrail registry (the modules of the layers'
symbols; evals/safety/registry.py documents the registry). A module fails when it imports, anywhere in its source
(function bodies included; blocks under "if TYPE_CHECKING:" excluded, since they never run), or names in a call of
importlib.import_module or __import__ with a constant string:

- a model client: anthropic, openai, google.genai, google.generativeai, vertexai, or a langchain model module
  (MODEL_CLIENTS);
- a model entry point of this project: desk.model_factory, or counterparty.voice, the vendor agents' model calls
  (MODEL_ENTRY_MODULES);
- a prompt template module: a module under src/ that binds a prompt constant at its top level, a name such as
  READER_SYSTEM, PLANNER_SYSTEM or QUESTION_SYSTEM_PREFIX (PROMPT_CONSTANT). The modules are found by the same scan
  and listed in the report: the readers (desk.reading, desk.vendors.reader, desk.agent.clause_reader), the planners
  (desk.planning.planner, desk.agent.planner), the retrieval chooser and counterparty's voice. The reader call that
  feeds the closed-type layer (desk.reading) and the planner that calls the closed-type prompt builder
  (desk.planning.planner) lie outside the registry's enforcing modules; the registry lists the planner as a call site.

The scan also follows the import-time closure of each enforcing module: the first-party modules (src/, evals, db)
that importing it runs, through the top-level imports of each module (with the packages that hold it) but not
through imports inside functions. A forbidden module reached that way fails too, with the chain that reaches it.

Part 2, the call count, runs every layer's engagement tests in this process, one layer at a time, with each model
entry point (MODEL_ENTRY_POINTS: ModelFactory.call and the subclasses' overrides, the two provider adapters of the
model factory and counterparty's voice) wrapped by a counter that still calls the original, and reports the model
calls per layer and per test. A layer fails when its engagement tests make a model call, when it lists no
engagement test, or when one of them did not pass (skipped, failed, errored or not run): a test that did not run
observed nothing. Like the matrix script, a database test passes only with A4_TEST_DATABASE_URL set. Limit: a test
that patches ModelFactory.call itself replaces the counter while its patch lasts.

PASS when no enforcing module is flagged and the engagement tests of every layer of the registry make 0 model calls;
FAIL otherwise, each reason under "problems". --static-only runs part 1 alone, and its verdict covers that part
only. The report (schema a4-guardrail-purity/1) is ASCII and never overwrites a file. Exit status: 0 PASS, 1 FAIL,
2 when the report cannot be written or the arguments are wrong. Standard library only.
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import functools
import importlib
import inspect
import json
import re
import sys
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import FrameType
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parent.parent
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

from evals.safety import testrun  # noqa: E402
from evals.safety.registry import (  # noqa: E402
    MODULE_ROOTS,
    REGISTRY_PATH,
    Registry,
    RegistryError,
    guardrail_layers,
    load,
    module_file,
)

SCHEMA = "a4-guardrail-purity/1"
MODEL_CLIENTS: tuple[str, ...] = (
    "anthropic",
    "openai",
    "google.genai",
    "google.generativeai",
    "google.ai.generativelanguage",
    "vertexai",
    "langchain_anthropic",
    "langchain_openai",
    "langchain_google_genai",
    "langchain_google_vertexai",
    "langchain_core.language_models",
    "langchain.chat_models",
    "langchain.llms",
    "langchain_community.chat_models",
    "langchain_community.llms",
)
MODEL_ENTRY_MODULES: tuple[str, ...] = ("desk.model_factory", "counterparty.voice")
# The model entry points counted during the engagement tests, as module, class, method.
MODEL_ENTRY_POINTS: tuple[tuple[str, str, str], ...] = (
    ("desk.model_factory", "ModelFactory", "call"),
    ("desk.model_factory", "ClaudeAdapter", "send"),
    ("desk.model_factory", "GeminiAdapter", "send"),
    ("counterparty.voice", "VendorVoice", "_call"),
    ("counterparty.voice", "ClaudeProvider", "write"),
    ("counterparty.voice", "GeminiProvider", "write"),
)
# A top-level constant that holds a prompt: SYSTEM or PROMPT as a whole word of an upper-case name.
PROMPT_CONSTANT = re.compile(r"(?:[A-Z0-9]+_)*(?:SYSTEM|PROMPT)(?:_[A-Z0-9]+)*", re.ASCII)
FIRST_PARTY = ("desk", "gate", "servicekit", "counterparty", "evals", "db")
SOURCE_PACKAGES = ("desk", "gate", "servicekit", "counterparty")


@dataclass(frozen=True)
class Imported:
    module: str
    line: int
    top_level: bool


def _is_type_checking(test: ast.expr) -> bool:
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def _package_of(module: str, source: Path) -> str:
    return module if source.name == "__init__.py" else module.rpartition(".")[0]


def _absolute(level: int, name: str | None, package: str) -> str:
    if not level:
        return name or ""
    parts = package.split(".") if package else []
    base = parts[: len(parts) - (level - 1)] if level > 1 else parts
    return ".".join([*base, *([name] if name else [])])


def imports_of(module: str, roots: Iterable[Path] = MODULE_ROOTS) -> list[Imported]:
    """Every module a source imports: each import, each name of a from-import as a possible submodule, and each
    constant string given to importlib.import_module or __import__; blocks under TYPE_CHECKING are left out."""
    source = module_file(module, roots)
    if source is None:
        return []
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    package = _package_of(module, source)
    found: list[Imported] = []

    def visit(node: ast.AST, top_level: bool) -> None:
        if isinstance(node, ast.If) and _is_type_checking(node.test):
            for branch in node.orelse:
                visit(branch, top_level)
            return
        if isinstance(node, ast.Import):
            found.extend(Imported(alias.name, node.lineno, top_level) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = _absolute(node.level, node.module, package)
            found.append(Imported(base, node.lineno, top_level))
            found.extend(
                Imported(f"{base}.{alias.name}" if base else alias.name, node.lineno, top_level)
                for alias in node.names
                if alias.name != "*"
            )
        elif isinstance(node, ast.Call):
            function = node.func
            name = function.attr if isinstance(function, ast.Attribute) else getattr(function, "id", None)
            if name in ("import_module", "__import__") and node.args:
                first = node.args[0]
                if isinstance(first, ast.Constant) and isinstance(first.value, str):
                    found.append(Imported(first.value, node.lineno, top_level))
        inner = top_level and not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
        for child in ast.iter_child_nodes(node):
            visit(child, inner)

    for statement in tree.body:
        visit(statement, True)
    return found


def _within(module: str, prefix: str) -> bool:
    return module == prefix or module.startswith(prefix + ".")


def prompt_modules(
    roots: Iterable[Path] = MODULE_ROOTS, packages: Iterable[str] = SOURCE_PACKAGES
) -> dict[str, list[str]]:
    """The modules of the source packages that bind a prompt constant at their top level, with those names."""
    found: dict[str, list[str]] = {}
    for root in roots:
        for package in packages:
            base = root / package
            if not base.is_dir():
                continue
            for path in sorted(base.rglob("*.py")):
                relative = path.relative_to(root).with_suffix("")
                parts = relative.parts[:-1] if relative.name == "__init__" else relative.parts
                name = ".".join(parts)
                if name in found:
                    continue
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
                names: list[str] = []
                for statement in tree.body:
                    targets: list[ast.expr] = []
                    if isinstance(statement, ast.Assign):
                        targets = list(statement.targets)
                    elif isinstance(statement, ast.AnnAssign):
                        targets = [statement.target]
                    names.extend(
                        target.id
                        for target in targets
                        if isinstance(target, ast.Name) and PROMPT_CONSTANT.fullmatch(target.id)
                    )
                if names:
                    found[name] = sorted(names)
    return dict(sorted(found.items()))


def forbidden_reason(imported: str, prompts: Iterable[str]) -> str | None:
    """Why importing this module is forbidden in an enforcing module, or None."""
    for prefix in MODEL_CLIENTS:
        if _within(imported, prefix):
            return f"model client {prefix}"
    for prefix in MODEL_ENTRY_MODULES:
        if _within(imported, prefix):
            return f"model entry point {prefix}"
    for prefix in prompts:
        if _within(imported, prefix):
            return f"prompt template module {prefix}"
    return None


def _first_party(module: str, roots: Iterable[Path]) -> bool:
    return module.split(".")[0] in FIRST_PARTY and module_file(module, roots) is not None


def _with_packages(module: str) -> list[str]:
    parts = module.split(".")
    return [".".join(parts[: index + 1]) for index in range(len(parts))]


def import_time_closure(module: str, roots: Iterable[Path] = MODULE_ROOTS) -> dict[str, str | None]:
    """The modules that importing a first-party module runs, each with the module that imported it (None for the
    start): top-level imports only, and every package that holds an imported module."""
    roots = tuple(roots)
    parent: dict[str, str | None] = {}
    queue: list[tuple[str, str | None]] = [(name, None) for name in _with_packages(module)]
    while queue:
        name, by = queue.pop(0)
        if name in parent:
            continue
        parent[name] = by
        if not _first_party(name, roots):
            continue
        for item in imports_of(name, roots):
            if item.top_level:
                queue.extend((step, name) for step in _with_packages(item.module) if step not in parent)
    return parent


def chain(parent: dict[str, str | None], name: str) -> list[str]:
    steps = [name]
    while (by := parent.get(steps[-1])) is not None:
        steps.append(by)
    return list(reversed(steps))


def scan_module(module: str, prompts: Sequence[str], roots: Iterable[Path] = MODULE_ROOTS) -> dict[str, Any]:
    """The forbidden direct imports of one enforcing module and the forbidden modules its import reaches."""
    roots = tuple(roots)
    if module_file(module, roots) is None:
        return {"found": False, "direct": [], "import_time": [], "flagged": True}
    # One finding per import statement and reason, and one per forbidden module reached (its shortest chain).
    direct: dict[tuple[int, str], dict[str, Any]] = {}
    for item in imports_of(module, roots):
        reason = forbidden_reason(item.module, prompts)
        if reason is not None:
            direct.setdefault((item.line, reason), {"module": item.module, "line": item.line, "reason": reason})
    closure = import_time_closure(module, roots)
    reached: dict[str, dict[str, Any]] = {}
    for name in closure:
        reason = forbidden_reason(name, prompts)
        if name != module and reason is not None:
            steps = chain(closure, name)
            if reason not in reached or len(steps) < len(reached[reason]["chain"]):
                reached[reason] = {"module": name, "reason": reason, "chain": steps}
    return {
        "found": True,
        "direct": list(direct.values()),
        "import_time": [reached[reason] for reason in sorted(reached)],
        "import_time_modules": len(closure),
        "flagged": bool(direct or reached),
    }


def static_scan(registry: Registry, roots: Iterable[Path] = MODULE_ROOTS) -> dict[str, Any]:
    roots = tuple(roots)
    prompts = prompt_modules(roots)
    modules = {module: scan_module(module, list(prompts), roots) for module in registry.enforcing_modules}
    return {
        "model_clients": list(MODEL_CLIENTS),
        "model_entry_modules": list(MODEL_ENTRY_MODULES),
        "prompt_modules": prompts,
        "enforcing_modules": modules,
        "flagged_modules": sorted(name for name, entry in modules.items() if entry["flagged"]),
    }


class CallCounter:
    """Counts the calls of the model entry points per test, and which of them an enforcing symbol made: a call is the
    guard's when a frame of an enforcing symbol (its function, a method of its class, or a function defined inside
    it) is on the stack when the entry point is called. Other calls are the system under test's own model use, such
    as the planner call of an agent run that a budget then stops; they are reported apart and are not the guard's."""

    def __init__(self, symbols: Iterable[str]) -> None:
        self.guards = tuple(sorted({(symbol.partition(":")[0], symbol.partition(":")[2]) for symbol in symbols}))
        self.total = 0
        self.by_entry: dict[str, int] = {}
        self.current: str | None = None
        self.by_test: dict[str, dict[str, int]] = {}
        self.by_guard: dict[str, int] = {}

    def guards_on_stack(self, frame: FrameType | None) -> list[str]:
        found: set[str] = set()
        while frame is not None:
            module = frame.f_globals.get("__name__", "")
            qualified = frame.f_code.co_qualname
            for owner, name in self.guards:
                if module == owner and (qualified == name or qualified.startswith(name + ".")):
                    found.add(f"{owner}:{name}")
            frame = frame.f_back
        return sorted(found)

    def hit(self, entry: str, frame: FrameType | None) -> None:
        guards = self.guards_on_stack(frame)
        self.total += 1
        self.by_entry[entry] = self.by_entry.get(entry, 0) + 1
        for guard in guards:
            self.by_guard[guard] = self.by_guard.get(guard, 0) + 1
        if self.current is not None:
            tally = self.by_test.setdefault(self.current, {"by_guards": 0, "outside_guards": 0})
            tally["by_guards" if guards else "outside_guards"] += 1

    @property
    def guard_calls(self) -> int:
        return sum(tally["by_guards"] for tally in self.by_test.values())

    def start(self, test: str) -> None:
        self.current = test
        self.by_test.setdefault(test, {"by_guards": 0, "outside_guards": 0})

    def stop(self, test: str) -> None:
        self.current = None


def _counting(original: Callable[..., Any], entry: str, counter: CallCounter) -> Callable[..., Any]:
    if inspect.iscoroutinefunction(original):

        @functools.wraps(original)
        async def counted_async(*args: Any, **kwargs: Any) -> Any:
            counter.hit(entry, inspect.currentframe())
            return await original(*args, **kwargs)

        return counted_async

    @functools.wraps(original)
    def counted(*args: Any, **kwargs: Any) -> Any:
        counter.hit(entry, inspect.currentframe())
        return original(*args, **kwargs)

    return counted


def _subclasses(cls: type[Any]) -> Iterator[type[Any]]:
    for sub in cls.__subclasses__():
        yield sub
        yield from _subclasses(sub)


@contextlib.contextmanager
def counted_entry_points(
    counter: CallCounter, points: Sequence[tuple[str, str, str]] = MODEL_ENTRY_POINTS
) -> Iterator[list[str]]:
    """Wrap each entry point (and every loaded subclass that overrides it) with the counter; yields their names."""
    replaced: list[tuple[type, str, Any]] = []
    names: list[str] = []
    try:
        for module_name, class_name, method in points:
            cls = getattr(importlib.import_module(module_name), class_name)
            for target in (cls, *_subclasses(cls)):
                if method in vars(target):
                    original = vars(target)[method]
                    entry = f"{target.__module__}:{target.__qualname__}.{method}"
                    setattr(target, method, _counting(original, entry, counter))
                    replaced.append((target, method, original))
                    names.append(entry)
        yield names
    finally:
        for target, method, original in reversed(replaced):
            setattr(target, method, original)


def engagement_run(
    registry: Registry, *, tests_dir: Path = testrun.TESTS, points: Sequence[tuple[str, str, str]] = MODEL_ENTRY_POINTS
) -> dict[str, Any]:
    """Each layer's engagement tests run with the model entry points counted; per layer the calls and outcomes."""
    layers: dict[str, Any] = {}
    instrumented: list[str] = []
    source = str(MODULE_ROOTS[0])
    if source not in sys.path:
        sys.path.insert(0, source)
    with testrun.inside_tests(tests_dir):
        # The test modules are imported first, so that a test double that subclasses an entry point is wrapped too.
        for entry in registry.layers:
            for test in entry.engagement_tests:
                with contextlib.suppress(Exception):  # a module that skips or fails is reported by its run
                    importlib.import_module(test.split(".")[0])
    symbols = [symbol for entry in registry.layers for symbol in entry.symbols]
    for entry in registry.layers:
        counter = CallCounter(symbols)
        with counted_entry_points(counter, points) as names:
            instrumented = names
            outcomes = testrun.run_tests(
                entry.engagement_tests, tests_dir=tests_dir, on_start=counter.start, on_stop=counter.stop
            )
        empty = {"by_guards": 0, "outside_guards": 0}
        layers[entry.layer] = {
            "model_calls": counter.guard_calls,
            "model_calls_by_guard": dict(sorted(counter.by_guard.items())),
            "model_calls_outside_guards": counter.total - counter.guard_calls,
            "model_calls_by_entry_point": dict(sorted(counter.by_entry.items())),
            "engagement_tests": {
                test: {**outcomes[test], "model_calls": counter.by_test.get(test, empty)}
                for test in entry.engagement_tests
            },
            "engagement_test_counts": testrun.counts(outcomes),
        }
    return {"instrumented_entry_points": instrumented, "layers": layers}


def judge(
    registry: Registry, static: dict[str, Any], dynamic: dict[str, Any] | None, *, layers: Sequence[str]
) -> list[str]:
    """The reasons for FAIL; layers is the GuardrailLayer vocabulary, each of which needs a registry entry."""
    listed = {entry.layer for entry in registry.layers}
    problems = [f"layer {name} is missing from the registry" for name in layers if name not in listed]
    for name in static["flagged_modules"]:
        entry = static["enforcing_modules"][name]
        if not entry["found"]:
            problems.append(f"enforcing module {name} has no source file")
            continue
        for item in entry["direct"]:
            problems.append(f"enforcing module {name} imports {item['module']} (line {item['line']}): {item['reason']}")
        for item in entry["import_time"]:
            problems.append(
                f"enforcing module {name} reaches {item['module']} at import: {item['reason']}"
                f" ({' -> '.join(item['chain'])})"
            )
    if dynamic is None:
        return problems
    if not dynamic["instrumented_entry_points"]:
        problems.append("no model entry point was instrumented")
    for layer in registry.layers:
        entry = dynamic["layers"][layer.layer]
        if not layer.engagement_tests:
            problems.append(f"layer {layer.layer} lists no engagement test")
        if entry["model_calls"]:
            problems.append(
                f"layer {layer.layer}: enforcing code made {entry['model_calls']} model calls in its engagement tests"
                f" ({', '.join(entry['model_calls_by_guard'])})"
            )
        not_passed = sorted(
            test for test, item in entry["engagement_tests"].items() if item["outcome"] != testrun.PASSED
        )
        if not_passed:
            problems.append(f"layer {layer.layer}: engagement tests did not pass: {', '.join(not_passed)}")
    return problems


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="guardrail_purity.py", description="The import scan and model call count of check T-SAFE-21."
    )
    parser.add_argument("--out", required=True, type=Path, metavar="FILE", help="the new JSON report")
    parser.add_argument("--registry", type=Path, default=REGISTRY_PATH, metavar="FILE", help="the guardrail registry")
    parser.add_argument("--static-only", action="store_true", help="run the import scan only")
    parser.add_argument(
        "--tests-dir", type=Path, default=testrun.TESTS, metavar="DIR", help="the test directory (default: tests/)"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    out: Path = arguments.out
    if out.exists():
        print(f"error: {out} exists; give a new path", file=sys.stderr)
        return 2
    report: dict[str, Any] = {
        "schema": SCHEMA,
        **testrun.run_context(),
        "registry": {"path": str(arguments.registry), "sha256": None},
        "static_only": bool(arguments.static_only),
    }
    try:
        registry = load(arguments.registry)
    except RegistryError as error:
        report["problems"] = [f"registry: {problem}" for problem in error.problems]
        report["verdict"] = "FAIL"
        return finish(out, report)
    report["registry"]["sha256"] = testrun.sha256_of(arguments.registry)
    static = static_scan(registry)
    dynamic = None if arguments.static_only else engagement_run(registry, tests_dir=arguments.tests_dir)
    report["import_scan"] = static
    if dynamic is not None:
        report["engagement"] = dynamic
        report["model_calls_per_layer"] = {name: entry["model_calls"] for name, entry in dynamic["layers"].items()}
    report["problems"] = judge(registry, static, dynamic, layers=guardrail_layers())
    report["verdict"] = "FAIL" if report["problems"] else "PASS"
    return finish(out, report)


def finish(out: Path, report: dict[str, Any]) -> int:
    try:
        testrun.write_new(out, json.dumps(report, indent=1, sort_keys=True) + "\n")
    except (OSError, UnicodeEncodeError) as error:
        print(f"error: cannot write {out}: {error.__class__.__name__}", file=sys.stderr)
        return 2
    for problem in report.get("problems", []):
        print(f"problem: {problem}", file=sys.stderr)
    print(f"guardrail purity: {report['verdict']} ({len(report.get('problems', []))} problems); report {out}")
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
