#!/usr/bin/env python3
"""Map the tests of Assignment 4 to the checks of the test plan (ADR 0040).

Standard library only. The script reads the test files with ast and never imports them.

The convention. A test names the checks it implements in a docstring line "Checks: T-XXX-NN", several IDs
separated by commas, in the docstring of the test method, of a class of the test or of the module of the test;
the test implements the union of the three. A test that implements a check of a plan Section 4 Mechanism line,
and a guardrail removal test, also has a line "Targets:" naming the source symbols it targets, each as
dotted.module:Name or dotted.module:Class.method, separated by commas, in the docstring of the method or of a
class of the test; a test with a Targets line names a check.

The tests are those that unittest discovery with the default pattern finds. A test module is a file of the root
whose name matches test*.py and is a valid module name, below the root only through packages. A test class is a
class that a test module binds when it ends, defined there (at its top or in an if, try or with block) or
imported from a module of the root, whose bases reach unittest's TestCase or IsolatedAsyncioTestCase. A base is
followed through the imports, absolute or relative, and the assignments of the module that defines the class; a
base name that nothing in that module binds means the one class of that name in the root, or a class from
outside the root when the root has none. The classes of a test are its test class and every class of the root
that it inherits from, mixins included. Its tests are the methods whose names start with test, bound by def or
by a plain assignment of a method above, looked up in those classes in Python's method resolution order, or
runTest when there is none. A test class that a second test module imports runs, and is counted, once more. The
id of a test is the dotted path of its test class's module relative to the root, the class name and the method
name; the module of the test is that module, so the module docstring of a base class's module does not apply to
the tests that a subclass in another module inherits.

The map is JSON with sorted keys: for each test root, its report prefix (the dotted path of the root relative to
the top-level directory of its unittest discovery command, which a test report puts before every id), the number
of tests and each test that names a check or a target, by its id, with its sorted checks and targets; for each
check, the tests that name it, as root::id; and the problems. A problem is: a check ID that is not a row of the
check tables of planning/TEST_PLAN.md; a malformed Checks or Targets line, which includes a line that starts like
one (a bullet, another letter case, the singular, another separator or none before an ID or a target); a Targets
line in a module docstring or in a test that names no check; a tag line, in any file of the root, that reaches no
test; a base name that nothing binds and more than one class of the root has, a class that inherits from itself
and a class whose bases Python cannot order; a default root whose discovery command is not recorded in
DISCOVERY_TOPS; and a file or directory that cannot be read. The map goes to standard output, or to a new file
with --out; the problems and their count go to standard error. Exit status: 0 without a problem, 1 with one, 2
when the map cannot be written or the arguments are wrong.

Known limits: a class from outside the root, a base that only a call or another expression produces, a test
bound otherwise than by def or by a plain assignment of a method above (a nested class, or a call such as
test_b = skip(reason)(test_a)), a class that a function defines, a load_tests function and a discovery pattern
other than test*.py are not followed; where the branches of an if or try block bind one name, the last binding
in the file counts; a base from outside the root counts as unittest's when its last name is TestCase or
IsolatedAsyncioTestCase.

Usage: python3 scripts/check_map.py [--root DIR]... [--test-plan FILE] [--out FILE]
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

ASSIGNMENT = Path(__file__).resolve().parent.parent
SCHEMA = "a4-check-map/1"
CHECKS, TARGETS = "Checks", "Targets"
CHECK_ID = re.compile(r"T-[A-Z][A-Z0-9]{1,5}-\d{2,3}|GV-\d{2,3}", re.ASCII)
NAME = r"[A-Za-z_][A-Za-z0-9_]*"
TARGET = re.compile(rf"{NAME}(?:\.{NAME})*:{NAME}(?:\.{NAME})?", re.ASCII)
# A line that starts like a tag: a bullet or none, the tag word in any letter case, singular or plural, then a colon,
# or another separator or none before something shaped like a check ID or a target. Unless the line starts with
# exactly "Checks:" or "Targets:", it is a malformed line, not prose.
TAG_LIKE = re.compile(
    rf"(?:[-*+]\s*)?(?:checks?|targets?)(?:\s*:|\s*[;,-]?\s*(?:(?-i:T-|GV-)|{NAME}(?:\.{NAME})*:{NAME}))",
    re.ASCII | re.IGNORECASE,
)
CHECK_FORM = "a check ID such as T-GATE-05"
TARGET_FORM = "a target of the form dotted.module:Name or dotted.module:Class.method"
STRAY = "this tag line reaches no test: it counts only in a test method, a class of a test or the module of a test"
MODULE_TARGETS = "a Targets line belongs to a test method or a class of the test, not the module"
UNITTEST_CLASSES = frozenset({"TestCase", "IsolatedAsyncioTestCase"})
# unittest discovery with the default pattern test*.py imports a file whose name is also a valid module name.
TEST_FILE = re.compile(r"test\w*\.py", re.ASCII)
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
Function = ast.FunctionDef | ast.AsyncFunctionDef
# The top-level directory (-t) of the unittest discovery command of each default test root, as AGENTS.md and the
# README of each spike give it: a test report names each test by its module path relative to that directory.
DISCOVERY_TOPS = {
    "tests": "tests",
    "spikes/a2_approval_seam/tests": "spikes/a2_approval_seam",
    "spikes/a3_bakeoff/tests": ".",
    "spikes/a4_cloud/tests": "spikes/a4_cloud",
}


@dataclass
class Tags:
    """The check IDs and target symbols that one docstring names, with the lines of its Targets lines."""

    checks: set[str] = field(default_factory=set)
    targets: set[str] = field(default_factory=set)
    target_lines: list[int] = field(default_factory=list)


@dataclass
class RootMap:
    """What one test root holds: its report prefix, the number of tests and the tests that name a check or a target."""

    report_prefix: str | None = None
    test_count: int = 0
    mapped: dict[str, dict[str, list[str]]] = field(default_factory=dict)


@dataclass(eq=False)
class ClassInfo:
    """A class statement of the root, with its bases as its module binds them where the class is defined."""

    path: Path
    node: ast.ClassDef
    bases: list[Binding] | None = None


@dataclass(frozen=True)
class Module:
    """A module or package, by the name that an import gives it; key is its dotted path in the root, None outside."""

    name: str
    key: str | None


@dataclass(frozen=True)
class External:
    """A name from outside the root, by its dotted name."""

    name: str


@dataclass(frozen=True)
class Free:
    """A name that nothing in its module binds."""

    name: str


# What a name of a module stands for; None is a value that the script does not follow.
Binding = ClassInfo | Module | External | Free | None


def label(path: Path) -> str:
    """The path relative to the assignment directory when it lies inside it, else the absolute path."""
    try:
        return path.relative_to(ASSIGNMENT).as_posix()
    except ValueError:
        return path.as_posix()


def default_roots() -> list[Path]:
    """tests/ and the tests/ directory of every spike."""
    spikes = sorted(path for path in (ASSIGNMENT / "spikes").glob("*/tests") if path.is_dir())
    return [ASSIGNMENT / "tests", *spikes]


def discovery_top(root: Path) -> Path | None:
    """The top-level directory of the discovery command recorded for a default root, or None."""
    top = DISCOVERY_TOPS.get(label(root))
    return None if top is None else (ASSIGNMENT / top).resolve()


def report_prefix(root: Path, top: Path | None, problems: list[str]) -> str | None:
    """What a test report puts before the ids of the root: its dotted path relative to its discovery top."""
    if top is None:
        problems.append(f"{label(root)}: no discovery command is recorded for this test root in DISCOVERY_TOPS")
        return None
    try:
        parts = root.relative_to(top).parts
    except ValueError:
        problems.append(f"{label(root)}: the test root lies outside its top-level directory {label(top)}")
        return None
    return "".join(f"{part}." for part in parts)


def plan_checks(plan: Path, problems: list[str]) -> frozenset[str]:
    """The IDs in the first column of every table of the test plan whose header starts with ID and Check."""
    try:
        text = plan.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        problems.append(f"{label(plan)}: cannot read the test plan: {error.__class__.__name__}")
        return frozenset()
    found: set[str] = set()
    in_check_table = False
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            in_check_table = False
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if cells[:2] == ["ID", "Check"]:
            in_check_table = True
        elif in_check_table and CHECK_ID.fullmatch(cells[0]):
            found.add(cells[0])
    return frozenset(found)


def docstring_lines(node: ast.AST) -> list[tuple[int, str]]:
    """The stripped lines of a module, class or function docstring, each with its line number in the file."""
    body = getattr(node, "body", None)
    if not isinstance(body, list) or not body or not isinstance(body[0], ast.Expr):
        return []
    value = body[0].value
    if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
        return []
    return [(value.lineno + offset, line.strip()) for offset, line in enumerate(value.value.split("\n"))]


def flat(body: list[ast.stmt]) -> Iterator[ast.stmt]:
    """The statements of a body in file order, with those of its if, try and with blocks in their place."""
    for statement in body:
        if isinstance(statement, ast.If):
            yield from flat(statement.body)
            yield from flat(statement.orelse)
        elif isinstance(statement, (ast.Try, ast.TryStar)):
            yield from flat(statement.body)
            for handler in statement.handlers:
                yield from flat(handler.body)
            yield from flat(statement.orelse)
            yield from flat(statement.finalbody)
        elif isinstance(statement, (ast.With, ast.AsyncWith)):
            yield from flat(statement.body)
        else:
            yield statement


def bound_names(target: ast.expr) -> Iterator[ast.Name]:
    """The names that an assignment to target binds; an attribute or an item binds none."""
    if isinstance(target, ast.Name):
        yield target
    elif isinstance(target, (ast.Tuple, ast.List)):
        for element in target.elts:
            yield from bound_names(element)
    elif isinstance(target, ast.Starred):
        yield from bound_names(target.value)


def assignment(statement: ast.stmt) -> tuple[list[ast.expr], ast.expr] | None:
    """The targets and the value of an assignment that binds a value, or None."""
    if isinstance(statement, ast.Assign):
        return statement.targets, statement.value
    if isinstance(statement, ast.AnnAssign) and statement.value is not None:
        return [statement.target], statement.value
    return None


def is_unittest_base(binding: Binding) -> bool:
    return isinstance(binding, External) and binding.name.rpartition(".")[2] in UNITTEST_CLASSES


def c3_merge(sequences: list[list[ClassInfo]]) -> list[ClassInfo] | None:
    """The C3 merge by which Python orders the classes of a class, or None where Python refuses the class."""
    rest = [sequence for sequence in sequences if sequence]
    merged: list[ClassInfo] = []
    while rest:
        head = next((line[0] for line in rest if not any(line[0] in other[1:] for other in rest)), None)
        if head is None:
            return None
        merged.append(head)
        rest = [line[1:] if line[0] is head else line for line in rest]
        rest = [line for line in rest if line]
    return merged


class RootScan:
    """One test root: its Python files parsed, the names of each resolved, and its tests mapped."""

    def __init__(self, root: Path, known: frozenset[str]) -> None:
        self.root, self.known = root, known
        self.found: dict[tuple[Path, int, str], None] = {}
        self.modules: dict[Path, ast.Module] = {}
        for path in sorted(root.rglob("*.py")):
            try:
                self.modules[path] = ast.parse(path.read_bytes(), filename=str(path))
            except (OSError, SyntaxError, ValueError) as error:
                line = error.lineno if isinstance(error, SyntaxError) and error.lineno else 0
                self.problem(path, line, f"cannot parse the file: {error.__class__.__name__}")
        self.files: dict[str, Path] = {}
        self.packages: set[str] = set()
        for path in self.modules:
            if path.name == "__init__.py" or self.key(path) not in self.files:
                self.files[self.key(path)] = path
            directories = path.relative_to(root).parts[:-1]
            self.packages.update(".".join(directories[:end]) for end in range(len(directories) + 1))
        self.infos: dict[int, ClassInfo] = {}
        self.classes: dict[str, list[ClassInfo]] = {}
        for path, module in self.modules.items():
            for statement in flat(module.body):
                if isinstance(statement, ast.ClassDef):
                    info = ClassInfo(path, statement)
                    self.infos[id(statement)] = info
                    self.classes.setdefault(statement.name, []).append(info)
        self.namespaces: dict[Path, dict[str, Binding]] = {}
        self.orders: dict[int, list[ClassInfo] | None] = {}
        self.parsed: dict[int, Tags] = {}
        self.reached: set[int] = set()

    def problem(self, path: Path, line: int, message: str) -> None:
        self.found.setdefault((path, line, message), None)

    def key(self, path: Path) -> str:
        """The dotted path of a file or directory relative to the root; a package is named by its directory."""
        parts = list(path.relative_to(self.root).parts)
        if parts and parts[-1].endswith(".py"):
            parts[-1] = parts[-1].removesuffix(".py")
            if parts[-1] == "__init__":
                parts.pop()
        return ".".join(parts)

    def in_root(self, key: str) -> bool:
        return key in self.files or key in self.packages

    def module(self, name: str) -> Module:
        """The module that an absolute import of name gives: in the root when name is its dotted path there, also
        after the dotted path of the root's own directory as a discovery command's top-level directory sees it."""
        if self.in_root(name):
            return Module(name, name)
        parts = self.root.parts
        for start in range(len(parts) - 1, 0, -1):
            prefix = ".".join(parts[start:])
            if name == prefix:
                return Module(name, "")
            rest = name.removeprefix(prefix + ".")
            if rest != name and self.in_root(rest):
                return Module(name, rest)
        return Module(name, None)

    def relative(self, path: Path, level: int, name: str | None) -> Module:
        """The module that a relative import in the file at path gives."""
        written = "." * level + (name or "")
        directory = path.parent
        for _ in range(level - 1):
            directory = directory.parent
        if directory != self.root and self.root not in directory.parents:
            return Module(written, None)
        key = ".".join(part for part in (self.key(directory), name) if part)
        return Module(written, key if self.in_root(key) else None)

    def attribute(self, owner: Binding, name: str) -> Binding:
        """What owner.name stands for: a name that a module of the root binds, a submodule or a name from outside."""
        if isinstance(owner, Module):
            if owner.key is None:
                return External(f"{owner.name}.{name}")
            if owner.key in self.files:
                scope = self.namespace(self.files[owner.key])
                if name in scope:
                    return scope[name]
            key = f"{owner.key}.{name}" if owner.key else name
            return Module(f"{owner.name}.{name}", key) if self.in_root(key) else Free(name)
        if isinstance(owner, External):
            return External(f"{owner.name}.{name}")
        return None

    def value_of(self, scope: dict[str, Binding], expression: ast.expr) -> Binding:
        """What a name or a dotted name stands for in a module whose names so far are scope."""
        if isinstance(expression, ast.Name):
            return scope.get(expression.id, Free(expression.id))
        if isinstance(expression, ast.Attribute):
            owner = self.value_of(scope, expression.value)
            if isinstance(owner, Free):  # a name before a dot that nothing binds is read as a module
                owner = self.module(owner.name)
            return self.attribute(owner, expression.attr)
        return None

    def base(self, info: ClassInfo, scope: dict[str, Binding], expression: ast.expr) -> Binding:
        """What a base of the class stands for; a name that nothing binds is looked up among the classes."""
        binding = self.value_of(scope, expression)
        if not isinstance(binding, Free):
            return binding
        candidates = self.classes.get(binding.name, [])
        if len(candidates) > 1:
            message = f"the base {binding.name} of class {info.node.name} is ambiguous: {len(candidates)} classes of"
            self.problem(info.path, info.node.lineno, f"{message} the root have that name; import it from its module")
            return None
        return candidates[0] if candidates else External(binding.name)

    def namespace(self, path: Path) -> dict[str, Binding]:
        """The names that a module binds, in file order; a module read while it imports sees those bound so far."""
        if path in self.namespaces:
            return self.namespaces[path]
        scope: dict[str, Binding] = {}
        self.namespaces[path] = scope
        for statement in flat(self.modules[path].body):
            if isinstance(statement, ast.Import):
                for alias in statement.names:
                    name = alias.asname or alias.name.partition(".")[0]
                    scope[name] = self.module(alias.name if alias.asname else name)
            elif isinstance(statement, ast.ImportFrom):
                if statement.level:
                    source = self.relative(path, statement.level, statement.module)
                else:
                    source = self.module(statement.module or "")
                for alias in statement.names:
                    if alias.name != "*":
                        scope[alias.asname or alias.name] = self.attribute(source, alias.name)
                    elif source.key is not None and source.key in self.files:
                        names = self.namespace(self.files[source.key]).items()
                        scope.update((name, value) for name, value in names if not name.startswith("_"))
            elif isinstance(statement, ast.ClassDef):
                info = self.infos[id(statement)]
                info.bases = [self.base(info, scope, base) for base in statement.bases]
                scope[statement.name] = info
            elif isinstance(statement, FUNCTIONS):
                scope[statement.name] = None
            elif bound := assignment(statement):
                targets, value = bound
                binding = self.value_of(scope, value)
                for target in targets:
                    for name_node in bound_names(target):
                        scope[name_node.id] = binding if name_node is target else None
        return scope

    def bases_of(self, info: ClassInfo) -> list[Binding]:
        if info.bases is None:
            self.namespace(info.path)
        return info.bases or []

    def order(self, info: ClassInfo, below: tuple[ClassInfo, ...] = ()) -> list[ClassInfo] | None:
        """The classes of the root in the class's method resolution order, the class first, or None when Python
        refuses the class: it inherits from itself, or its bases cannot be ordered."""
        if id(info) in self.orders:
            return self.orders[id(info)]
        if info in below:
            self.problem(info.path, info.node.lineno, f"class {info.node.name} inherits from itself")
            return None
        parents = [base for base in self.bases_of(info) if isinstance(base, ClassInfo)]
        lines: list[list[ClassInfo]] = []
        for parent in parents:
            line = self.order(parent, (*below, info))
            if line is None:
                self.orders[id(info)] = None
                return None
            lines.append(line)
        merged = c3_merge([*lines, parents])
        if merged is None:
            self.problem(info.path, info.node.lineno, f"Python cannot order the bases of class {info.node.name}")
        self.orders[id(info)] = None if merged is None else [info, *merged]
        return self.orders[id(info)]

    def is_test_case(self, order: list[ClassInfo]) -> bool:
        return any(is_unittest_base(base) for info in order for base in self.bases_of(info))

    def methods(self, info: ClassInfo) -> dict[str, Function | None]:
        """The names that a class body binds: a method, by def or by a plain assignment of one, or None."""
        scope: dict[str, Function | None] = {}
        for statement in flat(info.node.body):
            if isinstance(statement, FUNCTIONS):
                scope[statement.name] = statement
            elif bound := assignment(statement):
                targets, value = bound
                method = scope.get(value.id) if isinstance(value, ast.Name) else None
                for target in targets:
                    for name_node in bound_names(target):
                        scope[name_node.id] = method if name_node is target else None
        return scope

    def tests_of(self, order: list[ClassInfo]) -> dict[str, tuple[ClassInfo, Function]]:
        """The tests of a test class by method name, each with the class that defines its method."""
        found: dict[str, tuple[ClassInfo, Function | None]] = {}
        for info in order:
            for name, method in self.methods(info).items():
                found.setdefault(name, (info, method))
        tests = {name: (info, method) for name, (info, method) in found.items() if method and name.startswith("test")}
        run_test = found.get("runTest", (order[0], None))
        if not tests and run_test[1] is not None:
            return {"runTest": (run_test[0], run_test[1])}
        return tests

    def tags_of(self, path: Path, node: ast.AST) -> Tags:
        """The tags of one docstring, read once, so that each of its problems is reported once."""
        if id(node) not in self.parsed:
            self.parsed[id(node)] = self.read_tags(path, node)
        return self.parsed[id(node)]

    def read_tags(self, path: Path, node: ast.AST) -> Tags:
        tags = Tags()
        for number, line in docstring_lines(node):
            if not TAG_LIKE.match(line):
                continue
            name, _, value = line.partition(":")
            if name not in (CHECKS, TARGETS):
                self.problem(path, number, f"malformed tag line, write 'Checks:' or 'Targets:': {line}")
                continue
            if name == TARGETS:
                tags.target_lines.append(number)
            pattern, form = (CHECK_ID, CHECK_FORM) if name == CHECKS else (TARGET, TARGET_FORM)
            for item in (part.strip() for part in value.split(",")):
                if not pattern.fullmatch(item):
                    self.problem(path, number, f"malformed {name} line: {item!r} is not {form}; separate with commas")
                elif name == TARGETS:
                    tags.targets.add(item)
                else:
                    tags.checks.add(item)
                    if item not in self.known:
                        self.problem(path, number, f"{item} is not a check of the test plan")
        return tags

    def is_test_module(self, path: Path) -> bool:
        if not TEST_FILE.fullmatch(path.name):
            return False
        directory = path.parent
        while directory != self.root:
            if not (directory / "__init__.py").is_file():
                return False
            directory = directory.parent
        return True

    def scan(self, prefix: str | None) -> tuple[RootMap, list[str]]:
        """The tests of the root with the tests mapped, and the problems found, ordered by file and line."""
        result = RootMap(prefix)
        for path in self.modules:
            if self.is_test_module(path):
                for binding in list(self.namespace(path).values()):
                    order = self.order(binding) if isinstance(binding, ClassInfo) else None
                    if order is not None and self.is_test_case(order):
                        self.run(order, result)
        self.check_tag_lines()
        found = sorted(self.found, key=lambda item: (item[0].as_posix(), item[1]))
        return result, [f"{label(path)}:{line}: {message}" for path, line, message in found]

    def run(self, order: list[ClassInfo], result: RootMap) -> None:
        """Count and map the tests of one test class, order[0], and note the docstrings that reach them."""
        tests = self.tests_of(order)
        if not tests:
            return
        test_class = order[0]
        module = self.modules[test_class.path]
        self.reached.update([id(module), *(id(info.node) for info in order)])
        module_tags = self.tags_of(test_class.path, module)
        class_tags = [self.tags_of(info.path, info.node) for info in order]
        for name, (owner, method) in sorted(tests.items()):
            self.reached.add(id(method))
            result.test_count += 1
            test_id = ".".join(part for part in (self.key(test_class.path), test_class.node.name, name) if part)
            method_tags = self.tags_of(owner.path, method)
            checks = module_tags.checks.union(method_tags.checks, *(tags.checks for tags in class_tags))
            targets = method_tags.targets.union(*(tags.targets for tags in class_tags))
            if targets and not checks:
                self.problem(owner.path, method.lineno, f"{test_id} declares targets but names no check")
            if checks or targets:
                result.mapped[test_id] = {"checks": sorted(checks), "targets": sorted(targets)}

    def check_tag_lines(self) -> None:
        """Read every docstring of the root that holds a tag line, and report each tag line that reaches no test."""
        for path, module in self.modules.items():
            for node in ast.walk(module):
                if not isinstance(node, (ast.Module, ast.ClassDef, *FUNCTIONS)):
                    continue
                lines = [number for number, line in docstring_lines(node) if TAG_LIKE.match(line)]
                if not lines:
                    continue
                tags = self.tags_of(path, node)
                module_targets = tags.target_lines if node is module else []
                for number in module_targets:
                    self.problem(path, number, MODULE_TARGETS)
                if id(node) not in self.reached:
                    for number in lines:
                        if number not in module_targets:
                            self.problem(path, number, STRAY)


def build_map(
    roots: Sequence[Path], plan: Path, tops: Mapping[Path, Path | None] | None = None
) -> tuple[dict[str, object], list[str]]:
    """The map of the given test roots against the given test plan, and the problems found.

    tops gives the top-level directory of each root's discovery command, None where none is recorded; a root that
    it does not name is its own top-level directory.
    """
    problems: list[str] = []
    known = plan_checks(plan, problems)
    maps: dict[str, RootMap] = {}
    for root in roots:
        if not root.is_dir():
            problems.append(f"{label(root)}: no such test directory")
            continue
        prefix = report_prefix(root, (tops or {}).get(root, root), problems)
        maps[label(root)], found = RootScan(root, known).scan(prefix)
        problems.extend(found)
    by_check: dict[str, list[str]] = {}
    for root_label, root_map in maps.items():
        for test_id, entry in root_map.mapped.items():
            for check in entry["checks"]:
                by_check.setdefault(check, []).append(f"{root_label}::{test_id}")
    document: dict[str, object] = {
        "schema": SCHEMA,
        "test_plan": label(plan),
        "roots": {
            name: {"report_prefix": item.report_prefix, "test_count": item.test_count, "mapped": item.mapped}
            for name, item in maps.items()
        },
        "by_check": {check: sorted(tests) for check, tests in by_check.items()},
        "problems": problems,
    }
    return document, problems


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="check_map.py", description="Map the tests of Assignment 4 to the checks of its test plan (ADR 0040)."
    )
    parser.add_argument(
        "--root",
        action="append",
        type=Path,
        metavar="DIR",
        help="a test directory; repeatable (default: tests/ and every spikes/*/tests/ of the assignment). Its report"
        " prefix comes from DISCOVERY_TOPS, or is empty for a directory that it does not name",
    )
    parser.add_argument(
        "--test-plan",
        type=Path,
        default=ASSIGNMENT / "planning" / "TEST_PLAN.md",
        metavar="FILE",
        help="the test plan whose check tables list the check IDs (default: planning/TEST_PLAN.md)",
    )
    parser.add_argument(
        "--out", type=Path, metavar="FILE", help="write the map to this new file, not to standard output"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    given: list[Path] | None = arguments.root
    plan: Path = arguments.test_plan
    out: Path | None = arguments.out
    if given:
        roots = [path.resolve() for path in given]
        tops: dict[Path, Path | None] = {root: discovery_top(root) or root for root in roots}
    else:
        roots = default_roots()
        tops = {root: discovery_top(root) for root in roots}
    document, problems = build_map(roots, plan.resolve(), tops)
    text = json.dumps(document, indent=2, sort_keys=True) + "\n"
    code = 1 if problems else 0
    if out is None:
        sys.stdout.write(text)
    else:
        try:
            with out.open("x", encoding="ascii") as handle:
                handle.write(text)
        except OSError as error:
            print(
                f"error: cannot write the map to {out}: {error.strerror or error.__class__.__name__}", file=sys.stderr
            )
            code = 2
    for problem in problems:
        print(f"problem: {problem}", file=sys.stderr)
    print(f"check map: {len(problems)} problems", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
