#!/usr/bin/env python3
"""The reach scan of check T-FEAT-04: each claimed feature is built inside the services, with its framework.

    python3 scripts/feature_reach.py --out FILE [--rev REV | --root DIR]

T-FEAT-04 (M10) passes when each claimed feature package is reachable from an entry point and calls its API
(planning StateGraph, approvals interrupt and Command, memory the memory tables with 0 checkpointer calls, A2A
a2a-sdk, retrieval pgvector), the harness and the demo driver import 0 src/ modules, and src/ holds 0 branches on
demo flags, seeds or case ids. The record of the check is this tool's JSON report on the release-candidate tree;
that run has not happened yet, and a run on any other tree is a dry run, never evidence.

Tree. --rev REV (default HEAD) reads the assignment directory of a commit from Git: `git ls-tree -r --name-only`
lists it, every path that matches a sealed pattern (SEALED_PATTERNS: evals/*/sealed* and
evals/manifests/sealed.json, and any part of an evals/ path that starts with "sealed") is dropped from the listing
before anything is read, and each file is read alone with `git show REV:<prefix>/<path>`. Nothing is extracted to
disk and no archive is made. --root DIR reads a directory the same way (planted fixtures in the tests). Only .py
files under src/, deploy/, db/, evals/ and scripts/ (top level) and db/memory.sql are read. The report counts the
sealed paths skipped, the refused attempts to read one, and the sealed paths among the paths read, counted again
from the record of every read (Tree.read refuses a sealed path, so both counts must be 0).

Entry points (ENTRY_POINTS). Every image starts with deploy/launch.sh (the Dockerfile's ENTRYPOINT), which runs
`python -m "$A4_SERVICE"` with PYTHONPATH=/app/src; deploy/build_context.py stages per image:
    desk, gate, counterparty   src/<service>/__main__.py
    migrate                    deploy/migrate.py (the generated runner of src/migrate calls deploy.migrate.main)
    tick                       deploy/tick.py (staged as src/tick/__main__.py)
A missing entry module is a finding, and so is a difference between this list and IMAGES, SERVICE_PACKAGES or
HELPER_MODULES of the tree's deploy/build_context.py (read with ast, never imported).

Import graph. Every import of every read module, from the syntax tree: top level, inside functions, relative,
importlib.import_module, __import__ and runpy.run_module with a constant name. Names resolve to first-party
modules: src/<package>/... as <package>...., deploy, db and evals from the assignment directory, and the top-level
scripts by their stem; importing a module also imports its parent packages. The reachable set starts at the entry
modules and their packages and follows every import except those under `if TYPE_CHECKING:`.

Features (FEATURES). For each claimed feature: its package modules in the reachable set, and the call sites of its
API in reachable modules that lie in a feature package or import one (directly or through other modules):
- planning: a call of langgraph's StateGraph;
- approvals: calls of langgraph.types interrupt and Command, each at least once;
- memory: SQL in a string constant that reads (FROM, JOIN) and SQL that writes (INSERT INTO, UPDATE, DELETE FROM)
  a trusted memory table (TRUSTED_MEMORY_TABLES, each checked against CREATE TABLE in db/memory.sql), and 0
  checkpointer calls in the memory modules. The memory modules are the modules of the memory packages and every
  src/ module whose strings name a table of schema memory. A checkpointer call is any of: an import from
  langgraph.checkpoint or langgraph.store; a reference to a saver or store class (SAVER_NAMES, which include
  deploy.persistence_lint.IN_MEMORY); a call of a checkpoint method of a graph or saver (CHECKPOINT_METHODS); a
  keyword checkpointer=, or store= on a .compile() call; SQL naming the schema checkpoint; an import of a src/
  module that itself imports langgraph.checkpoint or langgraph.store;
- A2A: a call of a name imported from the a2a package (a2a-sdk), in a reachable module of each feature package
  (desk/vendors and counterparty);
- retrieval: a pgvector distance operator (<=>, <->, <#>, <+>, <~>, <%>) in a string constant, or a call into the
  pgvector package.

Harness and demo driver. Every module of evals/harness/ and the demo driver modules evals/release/demo_*.py and
evals/release/legibility.py (absent modules are reported as absent and fail the criterion, never pass it). A
finding is an import of a src/ package (any kind above, also under TYPE_CHECKING, which the report labels), a
sys.path entry or a PYTHONPATH value built from a "src" path, or a string constant holding a program that imports
a src/ package (run in a subprocess). Imports are also followed through the first-party modules outside src/: a
harness module importing deploy.migrate, which imports desk.embedding, reaches src/; the report gives each finding
with file, line and the chain of imports.

Branches. Over every module of src/: deploy.m3_final_checks.demo_branches (a test that reads 'demo' or 'seed') and
environ_lookups (an A4_ constant naming a demo flag or a seed), and the case-id part: a test (if, while, conditional
expression, comprehension filter, match subject or case pattern) holding a string with a task, sequence or case id
of this project (CASE_ID: dev-013, dev-s01, dev-s01-2, demo-1, sealed-... and rerun-..., the shapes of
evals/world/planner.py and evals/world/demo.py) or one of their prefixes alone (dev-, demo-s). The pattern is checked
against the file names of evals/tasks/dev, evals/tasks/demo and evals/sequences/dev in the listing (names only).

Output: JSON of schema a4-feature-reach/1 written to a new file (--out; an existing file is never overwritten),
with the commit, the entry points, the reach of each feature, the harness and driver findings, the branch findings
and the criteria (name, passed, detail). Exit status 0 when every criterion passes, 1 when one fails, 2 when an
input cannot be read. Standard library only; nothing under src/ is imported.

Known limits: names are resolved without types, so a method call on an object of the API (graph.add_node) is not
an API call of its own, and a call through a variable bound to an API callable is missed; a dynamic import with a
computed name is listed as unresolved and not followed; SQL assembled at run time from fragments is matched per
fragment; the reachable set is an over-approximation (an import in a function that never runs counts).
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import json
import re
import sys
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

SCRIPTS = Path(__file__).resolve().parent
ASSIGNMENT = SCRIPTS.parent
for _entry in (ASSIGNMENT, SCRIPTS):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))

import build_release  # noqa: E402
from deploy import persistence_lint  # noqa: E402
from deploy.m3_final_checks import demo_branches, environ_lookups  # noqa: E402

SCHEMA = "a4-feature-reach/1"
CHECK_ID = "T-FEAT-04"
SEALED_PATTERNS = ("evals/*/sealed*", "evals/manifests/sealed.json")
SCANNED_ROOTS = ("src/", "deploy/", "db/", "evals/", "scripts/")
MEMORY_SQL = "db/memory.sql"
BUILD_CONTEXT = "deploy/build_context.py"
HARNESS_PREFIX = "evals/harness/"
DRIVER_PATTERNS = ("evals/release/demo_*.py", "evals/release/legibility.py")
ID_FOLDERS = ("evals/tasks/dev/", "evals/tasks/demo/", "evals/sequences/dev/")


@dataclass(frozen=True)
class EntryPoint:
    service: str
    path: str
    how: str


ENTRY_POINTS: tuple[EntryPoint, ...] = (
    EntryPoint("desk", "src/desk/__main__.py", "python -m desk (deploy/launch.sh, A4_SERVICE=desk)"),
    EntryPoint("gate", "src/gate/__main__.py", "python -m gate (deploy/launch.sh, A4_SERVICE=gate)"),
    EntryPoint(
        "counterparty",
        "src/counterparty/__main__.py",
        "python -m counterparty (deploy/launch.sh, A4_SERVICE=counterparty)",
    ),
    EntryPoint("migrate", "deploy/migrate.py", "python -m migrate: the generated runner calls deploy.migrate.main"),
    EntryPoint("tick", "deploy/tick.py", "python -m tick: deploy/tick.py staged as src/tick/__main__.py"),
)
SERVICE_IMAGES = ("desk", "gate", "counterparty")


@dataclass(frozen=True)
class Feature:
    name: str
    packages: tuple[str, ...]
    api: str
    per_package: bool = False


FEATURES: tuple[Feature, ...] = (
    Feature("planning", ("src/desk/planning/",), "langgraph StateGraph"),
    Feature("approvals", ("src/desk/approvals/",), "langgraph.types interrupt and Command"),
    Feature("memory", ("src/desk/memory/", "src/gate/memory/"), "SQL reading and writing the trusted memory tables"),
    Feature("a2a", ("src/desk/vendors/", "src/counterparty/"), "the a2a package (a2a-sdk)", per_package=True),
    Feature("retrieval", ("src/desk/retrieval/",), "pgvector distance operators"),
)

STATE_GRAPH = frozenset({"langgraph.graph.StateGraph", "langgraph.graph.state.StateGraph"})
INTERRUPT = frozenset({"langgraph.types.interrupt"})
COMMAND = frozenset({"langgraph.types.Command"})
TRUSTED_MEMORY_TABLES = ("vendor_facts", "precedents", "preferences")
SAVER_NAMES = frozenset(
    {
        *persistence_lint.IN_MEMORY,
        "BaseCheckpointSaver",
        "PostgresSaver",
        "AsyncPostgresSaver",
        "SqliteSaver",
        "AsyncSqliteSaver",
        "BaseStore",
        "PostgresStore",
        "AsyncPostgresStore",
        "get_store",
    }
)
CHECKPOINT_METHODS = frozenset(
    {
        "get_state",
        "aget_state",
        "update_state",
        "aupdate_state",
        "get_state_history",
        "aget_state_history",
        "bulk_update_state",
        "abulk_update_state",
        "get_tuple",
        "aget_tuple",
        "put_writes",
        "aput_writes",
    }
)
CHECKPOINT_PACKAGES = ("langgraph.checkpoint", "langgraph.store")
CHECKPOINT_SQL = re.compile(r"\b(?:FROM|JOIN|INTO|UPDATE)\s+checkpoint\.\w+", re.IGNORECASE)
PGVECTOR_OPERATOR = re.compile(r"<=>|<->|<#>|<\+>|<~>|<%>")
CASE_ID = re.compile(
    r"(?<![A-Za-z0-9_-])(?:(?:dev|sealed|rerun)-(?:\d{3}|s\d{2}(?:-[12])?)|demo-[1-9]\d{0,2})(?![A-Za-z0-9_])"
)
CASE_ID_PREFIX = re.compile(r"(?:dev|sealed|rerun|demo)-s?")
SRC_PATH = re.compile(r"(?:^|/)src(?:/|$)")
PROGRAM_IMPORT = re.compile(
    r"^[ \t]*(?:from[ \t]+(?P<source>[A-Za-z_][\w.]*)[ \t]+import\b"
    r"|import[ \t]+(?P<names>[A-Za-z_][\w.]*(?:[ \t]*,[ \t]*[A-Za-z_][\w.]*)*))",
    re.MULTILINE,
)
DYNAMIC_IMPORTS = frozenset({"importlib.import_module", "import_module", "__import__", "runpy.run_module"})
PATH_CALLS = frozenset({"sys.path.insert", "sys.path.append", "sys.path.extend", "site.addsitedir"})


class TreeError(Exception):
    """The tree cannot be read: a bad revision, a missing directory or a failed Git command."""


class SealedPathError(Exception):
    """A read of a sealed path was attempted; it is refused."""


def is_sealed(path: str) -> bool:
    """True for a path that matches a sealed pattern, compared without letter case."""
    folded = path.casefold()
    if any(fnmatch.fnmatchcase(folded, pattern) for pattern in SEALED_PATTERNS):
        return True
    parts = folded.split("/")
    return parts[0] == "evals" and any(part.startswith("sealed") for part in parts[1:])


class Tree:
    """The files of one assignment tree. Sealed paths leave the listing before anything is read; read() refuses them."""

    def __init__(
        self, *, origin: str, rev: str | None, prefix: str, listed: Iterable[str], fetch: Callable[[str], bytes]
    ) -> None:
        names = sorted(set(listed))
        self.origin = origin
        self.rev = rev
        self.prefix = prefix
        self.paths: tuple[str, ...] = tuple(name for name in names if not is_sealed(name))
        self.sealed_skipped = len(names) - len(self.paths)
        self.sealed_refused = 0
        self.read_paths: list[str] = []
        self._fetch = fetch
        self._present = frozenset(self.paths)

    def __contains__(self, path: object) -> bool:
        return path in self._present

    def read(self, path: str) -> bytes:
        if is_sealed(path):
            self.sealed_refused += 1
            raise SealedPathError("a sealed path is never read")
        data = self._fetch(path)
        self.read_paths.append(path)
        return data

    @property
    def read_count(self) -> int:
        return len(self.read_paths)

    @property
    def sealed_read(self) -> int:
        """The sealed paths among the paths read, counted again from the record of reads."""
        return sum(1 for path in self.read_paths if is_sealed(path))

    def summary(self) -> dict[str, Any]:
        return {
            "origin": self.origin,
            "rev": self.rev,
            "prefix": self.prefix,
            "listed_paths": len(self.paths),
            "files_read": self.read_count,
            "sealed_paths_skipped": self.sealed_skipped,
            "sealed_paths_read": self.sealed_read,
            "sealed_reads_refused": self.sealed_refused,
            "sealed_patterns": list(SEALED_PATTERNS),
        }


def open_git_tree(repository: Path, rev: str) -> Tree:
    """The assignment directory of a commit, listed with git ls-tree and read file by file with git show."""
    if not rev or rev.startswith("-"):
        raise TreeError(f"{rev!r} is not a revision")
    try:
        commit = build_release.git(repository, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
        commit_id = commit.decode("ascii").strip()
        prefix = build_release.resolve_prefix(repository, None)
        listing = build_release.git(
            repository, "ls-tree", "-r", "-z", "--name-only", "--full-tree", f"{commit_id}:{prefix}"
        )
    except build_release.GitReadError as error:
        raise TreeError(str(error)) from error
    names = [raw.decode("utf-8", errors="surrogateescape") for raw in listing.split(b"\0") if raw]

    def fetch(path: str) -> bytes:
        location = f"{prefix}/{path}" if prefix else path
        try:
            return build_release.git(repository, "show", f"{commit_id}:{location}")
        except build_release.GitReadError as error:
            raise TreeError(f"cannot read {path} at {commit_id[:12]}: {error}") from error

    return Tree(origin="git", rev=commit_id, prefix=prefix, listed=names, fetch=fetch)


def open_directory_tree(root: Path) -> Tree:
    """A directory read as a tree: regular files below it, no links, no caches."""
    if not root.is_dir():
        raise TreeError(f"{root} is not a directory")
    base = root.resolve()
    names: list[str] = []
    for path in sorted(base.rglob("*")):
        relative = path.relative_to(base).as_posix()
        if "__pycache__" in relative.split("/") or path.is_symlink() or not path.is_file():
            continue
        names.append(relative)

    def fetch(path: str) -> bytes:
        candidate = base / path
        if candidate.is_symlink() or not candidate.resolve().is_relative_to(base):
            raise TreeError(f"{path} is a link or leaves the tree")
        return candidate.read_bytes()

    return Tree(origin="directory", rev=None, prefix="", listed=names, fetch=fetch)


def open_tree(rev: str | None, root: Path | None, repository: Path = ASSIGNMENT) -> Tree:
    return open_directory_tree(root) if root is not None else open_git_tree(repository, rev or "HEAD")


# ---------------------------------------------------------------------------------------------------------------
# Modules and imports


@dataclass(frozen=True)
class ImportSite:
    """One import: the absolute dotted name, the imported member of a from-import, and where it stands."""

    name: str
    member: str | None
    line: int
    kind: str
    type_checking: bool
    in_function: bool


@dataclass
class Module:
    path: str
    name: str
    is_package: bool
    text: str
    tree: ast.Module
    sites: list[ImportSite] = field(default_factory=list)
    aliases: dict[str, str] = field(default_factory=dict)
    strings: list[tuple[int, str]] = field(default_factory=list)

    @property
    def in_src(self) -> bool:
        return self.path.startswith("src/")


def module_name(path: str) -> tuple[str, bool] | None:
    """The dotted name of a .py path and whether it is a package's __init__, or None outside the scanned roots."""
    pure = PurePosixPath(path)
    if pure.suffix != ".py" or not path.startswith(SCANNED_ROOTS):
        return None
    parts = list(pure.with_suffix("").parts)
    if parts[0] == "src":
        parts = parts[1:]
    elif parts[0] == "scripts":
        if len(parts) != 2:
            return None
        parts = parts[1:]
    is_package = bool(parts) and parts[-1] == "__init__"
    if is_package:
        parts = parts[:-1]
    if not parts or not all(part.isidentifier() for part in parts):
        return None
    return ".".join(parts), is_package


def _is_type_checking(test: ast.expr) -> bool:
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def dotted(node: ast.expr) -> str | None:
    """The dotted text of a name or an attribute chain, such as sys.path.insert."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = dotted(node.value)
        return None if base is None else f"{base}.{node.attr}"
    return None


class _ImportVisitor(ast.NodeVisitor):
    def __init__(self, name: str, is_package: bool) -> None:
        self.package = name.split(".") if is_package else name.split(".")[:-1]
        self.sites: list[ImportSite] = []
        self.unresolved: list[int] = []
        self.functions = 0
        self.typing_only = 0

    def _add(self, name: str, member: str | None, line: int, kind: str) -> None:
        self.sites.append(ImportSite(name, member, line, kind, self.typing_only > 0, self.functions > 0))

    def base(self, level: int, module: str | None) -> str:
        if not level:
            return module or ""
        stem = self.package[: len(self.package) - level + 1] if level - 1 <= len(self.package) else []
        return ".".join([*stem, *([module] if module else [])])

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.functions += 1
        self.generic_visit(node)
        self.functions -= 1

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.functions += 1
        self.generic_visit(node)
        self.functions -= 1

    def visit_If(self, node: ast.If) -> None:
        if not _is_type_checking(node.test):
            self.generic_visit(node)
            return
        self.typing_only += 1
        for statement in node.body:
            self.visit(statement)
        self.typing_only -= 1
        for statement in node.orelse:
            self.visit(statement)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self._add(alias.name, None, node.lineno, "import")

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        stem = self.base(node.level, node.module)
        for alias in node.names:
            self._add(stem, None if alias.name == "*" else alias.name, node.lineno, "from")

    def visit_Call(self, node: ast.Call) -> None:
        called = dotted(node.func)
        if called in DYNAMIC_IMPORTS:
            argument = node.args[0] if node.args else None
            if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                self._add(argument.value, None, node.lineno, called or "dynamic")
            else:
                self.unresolved.append(node.lineno)
        self.generic_visit(node)


def _docstrings(tree: ast.Module) -> set[int]:
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                found.add(id(first.value))
    return found


def build_aliases(tree: ast.Module, visitor: _ImportVisitor) -> dict[str, str]:
    """Each local name bound by an import, with the qualified name it stands for."""
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    aliases[alias.asname] = alias.name
                else:
                    top = alias.name.split(".")[0]
                    aliases[top] = top
        elif isinstance(node, ast.ImportFrom):
            stem = visitor.base(node.level, node.module)
            for alias in node.names:
                if alias.name != "*":
                    aliases[alias.asname or alias.name] = f"{stem}.{alias.name}" if stem else alias.name
    return aliases


def qualified(node: ast.expr, aliases: Mapping[str, str]) -> str | None:
    """The qualified name of a called expression through the module's imports, or None when it is not imported."""
    if isinstance(node, ast.Name):
        return aliases.get(node.id)
    if isinstance(node, ast.Attribute):
        base = qualified(node.value, aliases)
        return None if base is None else f"{base}.{node.attr}"
    return None


@dataclass
class Scan:
    """The parsed modules of a tree and the facts the criteria need."""

    tree: Tree
    modules: dict[str, Module]
    by_path: dict[str, Module]
    unparsable: list[str]
    unresolved: dict[str, list[int]]
    duplicates: list[str]
    src_packages: tuple[str, ...]

    def resolve(self, site: ImportSite) -> list[str]:
        """The first-party modules an import loads: its target and the target's parent packages."""
        target: str | None = None
        if site.member is not None:
            candidate = f"{site.name}.{site.member}" if site.name else site.member
            if candidate in self.modules:
                target = candidate
        if target is None and site.name:
            parts = site.name.split(".")
            for length in range(len(parts), 0, -1):
                if ".".join(parts[:length]) in self.modules:
                    target = ".".join(parts[:length])
                    break
        return [] if target is None else self.with_parents(target)

    def with_parents(self, name: str) -> list[str]:
        """A module and its parent packages that the tree holds, outermost first."""
        parts = name.split(".")
        stems = (".".join(parts[:length]) for length in range(1, len(parts) + 1))
        return [stem for stem in stems if stem in self.modules]

    def src_top(self, site: ImportSite) -> str | None:
        """The src/ package an import names, or None."""
        name = site.name or (site.member or "")
        top = name.split(".")[0]
        return top if top in self.src_packages else None


def parse_tree(tree: Tree) -> Scan:
    modules: dict[str, Module] = {}
    by_path: dict[str, Module] = {}
    unparsable: list[str] = []
    unresolved: dict[str, list[int]] = {}
    duplicates: list[str] = []
    for path in tree.paths:
        named = module_name(path)
        if named is None:
            continue
        name, is_package = named
        try:
            text = tree.read(path).decode("utf-8")
            parsed = ast.parse(text, filename=path)
        except (SyntaxError, ValueError) as error:
            unparsable.append(f"{path}: {type(error).__name__}")
            continue
        visitor = _ImportVisitor(name, is_package)
        visitor.visit(parsed)
        skip = _docstrings(parsed)
        strings = [
            (node.lineno, node.value)
            for node in ast.walk(parsed)
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip
        ]
        module = Module(path, name, is_package, text, parsed, visitor.sites, build_aliases(parsed, visitor), strings)
        if visitor.unresolved:
            unresolved[path] = visitor.unresolved
        if name in modules:
            duplicates.append(f"{path} and {modules[name].path} are both {name}")
            continue
        modules[name] = module
        by_path[path] = module
    packages = sorted(
        {path.split("/")[1] for path in tree.paths if path.startswith("src/") and path.count("/") >= 2}
        & {name.split(".")[0] for name, module in modules.items() if module.in_src}
    )
    return Scan(tree, modules, by_path, unparsable, unresolved, duplicates, tuple(packages))


def edges(scan: Scan, module: Module, *, runtime_only: bool) -> Iterator[tuple[str, ImportSite]]:
    for site in module.sites:
        if runtime_only and site.type_checking:
            continue
        for target in scan.resolve(site):
            if target != module.name:
                yield target, site


def reachable_from(scan: Scan, starts: Iterable[str], *, runtime_only: bool = True) -> set[str]:
    seen = {name for name in starts if name in scan.modules}
    queue = list(seen)
    while queue:
        current = scan.modules[queue.pop()]
        for target, _ in edges(scan, current, runtime_only=runtime_only):
            if target not in seen:
                seen.add(target)
                queue.append(target)
    return seen


# ---------------------------------------------------------------------------------------------------------------
# Entry points


def _module_literal(tree: ast.Module, name: str) -> Any:
    for node in tree.body:
        targets: list[ast.expr] = []
        value: ast.expr | None = None
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign):
            targets, value = [node.target], node.value
        if value is not None and any(isinstance(target, ast.Name) and target.id == name for target in targets):
            try:
                return ast.literal_eval(value)
            except ValueError:
                return None
    return None


def entry_points(scan: Scan) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """The entry points with their presence, the findings, and the dotted names reachability starts from."""
    rows: list[dict[str, Any]] = []
    findings: list[str] = []
    starts: list[str] = []
    for entry in ENTRY_POINTS:
        present = entry.path in scan.tree
        parsed = entry.path in scan.by_path
        rows.append({"service": entry.service, "path": entry.path, "how": entry.how, "present": present})
        if not present:
            findings.append(f"the entry point {entry.path} of {entry.service} is missing")
        elif not parsed:
            findings.append(f"the entry point {entry.path} of {entry.service} cannot be parsed")
        else:
            starts += scan.with_parents(scan.by_path[entry.path].name)
    context = scan.by_path.get(BUILD_CONTEXT)
    if context is None:
        findings.append(f"{BUILD_CONTEXT} is missing or unparsable: the image list cannot be compared")
        return rows, findings, starts
    images = _module_literal(context.tree, "IMAGES")
    helpers = _module_literal(context.tree, "HELPER_MODULES")
    packages = _module_literal(context.tree, "SERVICE_PACKAGES")
    declared = {entry.service for entry in ENTRY_POINTS}
    if not isinstance(images, tuple | list) or set(images) != declared:
        findings.append(f"{BUILD_CONTEXT} IMAGES is {images!r}, the entry points cover {sorted(declared)}")
    for entry in ENTRY_POINTS:
        if entry.service in SERVICE_IMAGES:
            wanted = f"src/{entry.service}"
            if not isinstance(packages, dict) or wanted not in packages.get(entry.service, ()):
                findings.append(f"{BUILD_CONTEXT} SERVICE_PACKAGES does not stage {wanted} for {entry.service}")
        elif not isinstance(helpers, dict) or helpers.get(entry.service) != entry.path:
            findings.append(f"{BUILD_CONTEXT} HELPER_MODULES does not name {entry.path} for {entry.service}")
    return rows, findings, starts


# ---------------------------------------------------------------------------------------------------------------
# Features


def calls_of(module: Module, wanted: Callable[[str], bool]) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for node in ast.walk(module.tree):
        if isinstance(node, ast.Call):
            name = qualified(node.func, module.aliases)
            if name is not None and wanted(name):
                found.append((node.lineno, name))
    return found


def memory_tables(scan: Scan) -> tuple[set[str], list[str]]:
    """The tables of schema memory that db/memory.sql creates, and the findings about the trusted ones."""
    if MEMORY_SQL not in scan.tree:
        return set(), [f"{MEMORY_SQL} is missing: the memory tables cannot be named"]
    text = scan.tree.read(MEMORY_SQL).decode("utf-8", errors="replace")
    tables = set(re.findall(r"CREATE\s+TABLE\s+memory\.(\w+)", text, flags=re.IGNORECASE))
    missing = [f"memory.{name} is not created in {MEMORY_SQL}" for name in TRUSTED_MEMORY_TABLES if name not in tables]
    return tables, missing


def _sql_pattern(verbs: str, tables: Iterable[str]) -> re.Pattern[str]:
    names = "|".join(sorted(re.escape(name) for name in tables)) or "(?!)"
    return re.compile(rf"\b(?:{verbs})\s+memory\.(?:{names})\b", re.IGNORECASE)


MEMORY_READ = r"FROM|JOIN"
MEMORY_WRITE = r"INSERT\s+INTO|UPDATE|DELETE\s+FROM|MERGE\s+INTO"


def strings_matching(module: Module, pattern: re.Pattern[str]) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for line, value in module.strings:
        match = pattern.search(value)
        if match:
            found.append((line, " ".join(match.group(0).split())))
    return found


def checkpointer_uses(scan: Scan, module: Module, checkpointer_modules: set[str]) -> list[tuple[int, str]]:
    """Every checkpointer or store call of one module, by the definition in the module docstring."""
    found: list[tuple[int, str]] = []
    for site in module.sites:
        if site.name.startswith(CHECKPOINT_PACKAGES):
            found.append((site.line, f"imports {site.name}"))
        resolved = scan.resolve(site)
        if resolved and resolved[-1] in checkpointer_modules and resolved[-1] != module.name:
            found.append((site.line, f"imports the checkpointer module {resolved[-1]}"))
    for node in ast.walk(module.tree):
        if isinstance(node, ast.Name) and node.id in SAVER_NAMES:
            found.append((node.lineno, f"references {node.id}"))
        elif isinstance(node, ast.Attribute) and node.attr in SAVER_NAMES:
            found.append((node.lineno, f"references {node.attr}"))
        elif isinstance(node, ast.alias) and node.name.rsplit(".", 1)[-1] in SAVER_NAMES:
            found.append((node.lineno, f"imports {node.name}"))
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute) and node.func.attr in CHECKPOINT_METHODS:
                found.append((node.lineno, f"calls .{node.func.attr}()"))
            compiled = isinstance(node.func, ast.Attribute) and node.func.attr == "compile"
            for keyword in node.keywords:
                if keyword.arg == "checkpointer" or (keyword.arg == "store" and compiled):
                    found.append((node.lineno, f"passes {keyword.arg}="))
    found += [
        (line, f"SQL on the checkpoint schema: {text}") for line, text in strings_matching(module, CHECKPOINT_SQL)
    ]
    return sorted(set(found))


def feature_report(scan: Scan, reachable: set[str]) -> list[dict[str, Any]]:
    """The reach of each claimed feature."""
    tables, table_findings = memory_tables(scan)
    read_sql = _sql_pattern(MEMORY_READ, TRUSTED_MEMORY_TABLES)
    write_sql = _sql_pattern(MEMORY_WRITE, TRUSTED_MEMORY_TABLES)
    any_memory = _sql_pattern(f"{MEMORY_READ}|{MEMORY_WRITE}", tables) if tables else None
    checkpointer_modules = {
        name
        for name, module in scan.modules.items()
        if module.in_src and any(site.name.startswith(CHECKPOINT_PACKAGES) for site in module.sites)
    }
    reach_cache: dict[str, set[str]] = {}

    def reaches(name: str) -> set[str]:
        if name not in reach_cache:
            reach_cache[name] = reachable_from(scan, [name])
        return reach_cache[name]

    def pgvector(module: Module) -> list[tuple[int, str]]:
        hits = strings_matching(module, PGVECTOR_OPERATOR)
        return hits + calls_of(module, lambda name: name.split(".")[0] == "pgvector")

    parts_of: dict[str, list[tuple[str, Callable[[Module], list[tuple[int, str]]]]]] = {
        "planning": [("StateGraph", lambda module: calls_of(module, STATE_GRAPH.__contains__))],
        "approvals": [
            ("interrupt", lambda module: calls_of(module, INTERRUPT.__contains__)),
            ("Command", lambda module: calls_of(module, COMMAND.__contains__)),
        ],
        "memory": [
            ("read", lambda module: strings_matching(module, read_sql)),
            ("write", lambda module: strings_matching(module, write_sql)),
        ],
        "a2a": [("a2a-sdk", lambda module: calls_of(module, lambda name: name.split(".")[0] == "a2a"))],
        "retrieval": [("pgvector", pgvector)],
    }
    reports: list[dict[str, Any]] = []
    for feature in FEATURES:
        package_modules = sorted(
            module.path for module in scan.modules.values() if module.path.startswith(feature.packages)
        )
        reached = [path for path in package_modules if scan.by_path[path].name in reachable]
        package_names = {scan.by_path[path].name for path in package_modules}
        parts: list[dict[str, Any]] = []
        problems: list[str] = []
        if not package_modules:
            problems.append(f"no module of {', '.join(feature.packages)} is in the tree")
        elif not reached:
            problems.append(f"no module of {', '.join(feature.packages)} is reachable from an entry point")
        for part, finder in parts_of[feature.name]:
            sites: list[dict[str, Any]] = []
            for name in sorted(reachable):
                module = scan.modules[name]
                if not module.in_src:
                    continue
                hits = finder(module)
                if not hits:
                    continue
                inside = module.path.startswith(feature.packages)
                wired = sorted(reaches(name) & package_names)
                if not inside and not wired:
                    continue
                for line, text in hits:
                    sites.append(
                        {
                            "path": module.path,
                            "line": line,
                            "call": text,
                            "in_package": inside,
                            "package": next((p for p in feature.packages if module.path.startswith(p)), None),
                            "imports_package_modules": len(wired),
                        }
                    )
            parts.append({"part": part, "call_sites": sites})
            if feature.per_package:
                for package in feature.packages:
                    if not any(site["package"] == package for site in sites):
                        problems.append(f"no reachable module of {package} calls {feature.api}")
            elif not sites:
                problems.append(f"no reachable module in or wired to the package calls {part}")
        entry: dict[str, Any] = {
            "feature": feature.name,
            "api": feature.api,
            "packages": list(feature.packages),
            "package_modules": len(package_modules),
            "package_modules_reachable": reached,
            "package_modules_unreachable": [path for path in package_modules if path not in reached],
            "parts": parts,
        }
        if feature.name == "memory":
            memory_modules = sorted(
                module.path
                for module in scan.modules.values()
                if module.in_src
                and (
                    module.path.startswith(feature.packages)
                    or (any_memory is not None and strings_matching(module, any_memory))
                )
            )
            uses = [
                {"path": path, "line": line, "use": text}
                for path in memory_modules
                for line, text in checkpointer_uses(scan, scan.by_path[path], checkpointer_modules)
            ]
            entry["memory_tables"] = sorted(f"memory.{name}" for name in tables)
            entry["trusted_tables"] = [f"memory.{name}" for name in TRUSTED_MEMORY_TABLES]
            entry["memory_modules"] = memory_modules
            entry["checkpointer_modules"] = sorted(scan.modules[name].path for name in checkpointer_modules)
            entry["checkpointer_calls_in_memory_modules"] = uses
            problems += table_findings
            problems += [f"{use['path']}:{use['line']} {use['use']}" for use in uses]
        entry["passed"] = not problems
        entry["problems"] = problems
        reports.append(entry)
    return reports


# ---------------------------------------------------------------------------------------------------------------
# Harness and demo driver


def _bindings(tree: ast.Module) -> dict[str, list[ast.expr]]:
    found: dict[str, list[ast.expr]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    found.setdefault(target.id, []).append(node.value)
        elif (
            isinstance(node, ast.AnnAssign | ast.NamedExpr)
            and node.value is not None
            and isinstance(node.target, ast.Name)
        ):
            found.setdefault(node.target.id, []).append(node.value)
    return found


def _mentions_src(node: ast.AST, bindings: Mapping[str, list[ast.expr]], seen: frozenset[str] = frozenset()) -> bool:
    """True when an expression, followed through the module's assignments, holds a constant naming a src path."""
    for part in ast.walk(node):
        if isinstance(part, ast.Constant) and isinstance(part.value, str) and SRC_PATH.search(part.value):
            return True
        if (
            isinstance(part, ast.Name)
            and part.id in bindings
            and part.id not in seen
            and any(_mentions_src(value, bindings, seen | {part.id}) for value in bindings[part.id])
        ):
            return True
    return False


def src_touches(scan: Scan, module: Module) -> list[dict[str, Any]]:
    """Every way one module reaches src/ by itself: imports, sys.path or PYTHONPATH entries, string programs."""
    found: list[dict[str, Any]] = []
    for site in module.sites:
        top = scan.src_top(site)
        if top is not None:
            imported = f"{site.name}.{site.member}" if site.member and site.name else (site.name or site.member)
            found.append(
                {
                    "line": site.line,
                    "kind": "type-checking import"
                    if site.type_checking
                    else ("import" if site.kind in ("import", "from") else f"dynamic import ({site.kind})"),
                    "imports": imported,
                    "in_function": site.in_function,
                }
            )
    bindings = _bindings(module.tree)
    for node in ast.walk(module.tree):
        if (
            isinstance(node, ast.Call)
            and dotted(node.func) in PATH_CALLS
            and any(_mentions_src(argument, bindings) for argument in node.args)
        ):
            found.append({"line": node.lineno, "kind": "sys.path entry of src", "imports": dotted(node.func)})
        values: list[ast.expr] = []
        if isinstance(node, ast.Dict):
            values = [
                value
                for key, value in zip(node.keys, node.values, strict=True)
                if isinstance(key, ast.Constant) and key.value == "PYTHONPATH"
            ]
        elif isinstance(node, ast.Call):
            values = [keyword.value for keyword in node.keywords if keyword.arg == "PYTHONPATH"]
        elif isinstance(node, ast.Assign):
            values = [
                node.value
                for target in node.targets
                if isinstance(target, ast.Subscript)
                and isinstance(target.slice, ast.Constant)
                and target.slice.value == "PYTHONPATH"
            ]
        if any(_mentions_src(value, bindings) for value in values):
            found.append({"line": getattr(node, "lineno", 0), "kind": "PYTHONPATH of src", "imports": "PYTHONPATH"})
    for line, value in module.strings:
        if "import" not in value or "\n" not in value:
            continue
        for match in PROGRAM_IMPORT.finditer(value):
            names = [match.group("source")] if match.group("source") else match.group("names").split(",")
            for name in (item.strip() for item in names):
                if name.split(".")[0] in scan.src_packages:
                    found.append({"line": line, "kind": "string program import", "imports": name})
    unique = {(item["line"], item["kind"], item["imports"]): item for item in found}
    return [unique[key] for key in sorted(unique)]


def outside_reach(scan: Scan, start: Module, group: set[str]) -> list[dict[str, Any]]:
    """The findings of a harness or driver module: its own, and those of every first-party module outside src/ that
    its imports reach, each with the shortest chain of imports from the module."""
    findings = [{"file": start.path, **item, "via": []} for item in src_touches(scan, start)]
    previous: dict[str, tuple[str, int]] = {}
    queue = [start.name]
    seen = {start.name}
    while queue:
        current = scan.modules[queue.pop(0)]
        for target, site in edges(scan, current, runtime_only=False):
            reached = scan.modules[target]
            if target in seen or reached.in_src or reached.path in group:
                continue  # src/ is reported at the import; another module of the group under its own name
            seen.add(target)
            previous[target] = (current.name, site.line)
            queue.append(target)
            touches = src_touches(scan, reached)
            if not touches:
                continue
            chain: list[str] = []
            step = target
            while step in previous:
                parent, line = previous[step]
                chain.insert(0, f"{scan.modules[parent].path}:{line} imports {step}")
                step = parent
            findings += [{"file": reached.path, **item, "via": chain} for item in touches]
    return findings


def harness_report(scan: Scan) -> dict[str, Any]:
    harness = sorted(path for path in scan.by_path if path.startswith(HARNESS_PREFIX))
    driver = sorted(
        path for path in scan.by_path if any(fnmatch.fnmatchcase(path, pattern) for pattern in DRIVER_PATTERNS)
    )
    listed_harness = [path for path in scan.tree.paths if path.startswith(HARNESS_PREFIX) and path.endswith(".py")]
    listed_driver = [
        path for path in scan.tree.paths if any(fnmatch.fnmatchcase(path, pattern) for pattern in DRIVER_PATTERNS)
    ]
    result: dict[str, Any] = {}
    for label, modules, listed in (("harness", harness, listed_harness), ("demo_driver", driver, listed_driver)):
        group = set(modules)
        rows = []
        for path in modules:
            found = outside_reach(scan, scan.by_path[path], group)
            rows.append({"module": path, "src_findings": found})
        result[label] = {
            "present": bool(listed),
            "modules": modules,
            "unparsable": [path for path in listed if path not in scan.by_path],
            "findings": sum(len(row["src_findings"]) for row in rows),
            "per_module": rows,
            "unresolved_dynamic_imports": [
                {"path": path, "lines": scan.unresolved[path]} for path in modules if path in scan.unresolved
            ],
        }
    result["demo_driver"]["patterns"] = list(DRIVER_PATTERNS)
    return result


# ---------------------------------------------------------------------------------------------------------------
# Branches


def _tests(tree: ast.Module) -> Iterator[tuple[int, ast.AST]]:
    for node in ast.walk(tree):
        if isinstance(node, ast.If | ast.While | ast.IfExp):
            yield node.lineno, node.test
        elif isinstance(node, ast.Match):
            yield node.lineno, node.subject
            for case in node.cases:
                yield getattr(case.pattern, "lineno", node.lineno), case.pattern
                if case.guard is not None:
                    yield case.guard.lineno, case.guard
        elif isinstance(node, ast.comprehension):
            for condition in node.ifs:
                yield condition.lineno, condition


def case_id_branches(tree: ast.Module) -> list[tuple[int, str]]:
    found: set[tuple[int, str]] = set()
    for line, test in _tests(tree):
        for part in ast.walk(test):
            if (
                isinstance(part, ast.Constant)
                and isinstance(part.value, str)
                and (CASE_ID.search(part.value) or CASE_ID_PREFIX.fullmatch(part.value))
            ):
                found.add((line, part.value))
    return sorted(found)


def id_pattern_check(tree: Tree) -> dict[str, Any]:
    stems = [PurePosixPath(path).stem for path in tree.paths if path.startswith(ID_FOLDERS) and path.endswith(".json")]
    return {
        "folders": list(ID_FOLDERS),
        "names_checked": len(stems),
        "not_matched": sorted(stem for stem in stems if not CASE_ID.fullmatch(stem)),
    }


def branch_report(scan: Scan) -> dict[str, Any]:
    demo: list[dict[str, Any]] = []
    environment: list[dict[str, Any]] = []
    case_ids: list[dict[str, Any]] = []
    for module in sorted(scan.modules.values(), key=lambda item: item.path):
        if not module.in_src:
            continue
        demo += [{"path": module.path, "finding": item} for item in demo_branches(module.text)]
        environment += [{"path": module.path, "name": item} for item in environ_lookups(module.text)]
        case_ids += [
            {"path": module.path, "line": line, "value": value} for line, value in case_id_branches(module.tree)
        ]
    return {
        "demo_or_seed_tests": demo,
        "demo_or_seed_environment_names": environment,
        "case_id_tests": case_ids,
        "case_id_pattern": CASE_ID.pattern,
        "id_pattern_check": id_pattern_check(scan.tree),
    }


# ---------------------------------------------------------------------------------------------------------------
# The check


def criterion(name: str, problems: Sequence[str], **detail: Any) -> dict[str, Any]:
    return {"name": name, "passed": not problems, "detail": {"problems": list(problems), **detail}}


def check(tree: Tree) -> dict[str, Any]:
    scan = parse_tree(tree)
    rows, entry_findings, starts = entry_points(scan)
    reachable = reachable_from(scan, starts)
    features = feature_report(scan, reachable)
    harness = harness_report(scan)
    branches = branch_report(scan)
    src_modules = sorted(module.path for module in scan.modules.values() if module.in_src)
    unreachable = sorted(path for path in src_modules if scan.by_path[path].name not in reachable)

    def import_lines(section: dict[str, Any]) -> list[str]:
        lines = []
        for row in section["per_module"]:
            for item in row["src_findings"]:
                via = f" via {' -> '.join(item['via'])}" if item["via"] else ""
                lines.append(f"{row['module']}: {item['file']}:{item['line']} {item['kind']} {item['imports']}{via}")
        return lines

    driver = harness["demo_driver"]
    driver_problems = import_lines(driver) + [f"{path} does not parse" for path in driver["unparsable"]]
    if not driver["present"]:
        driver_problems.insert(0, f"no demo driver module ({', '.join(DRIVER_PATTERNS)}) is in the tree")
    harness_problems = import_lines(harness["harness"]) + [
        f"{path} does not parse" for path in harness["harness"]["unparsable"]
    ]
    if not harness["harness"]["present"]:
        harness_problems.insert(0, f"no harness module under {HARNESS_PREFIX} is in the tree")
    pattern = branches["id_pattern_check"]
    criteria = [
        criterion(
            "every entry point of the images is in the tree and matches deploy/build_context.py",
            entry_findings,
            entry_points=len(rows),
        ),
        *[
            criterion(
                f"{item['feature']}: the package is reachable from an entry point and calls {item['api']}"
                + (" with 0 checkpointer calls in the memory modules" if item["feature"] == "memory" else ""),
                item["problems"],
                reachable_package_modules=len(item["package_modules_reachable"]),
                call_sites={part["part"]: len(part["call_sites"]) for part in item["parts"]},
            )
            for item in features
        ],
        criterion(
            "the harness imports 0 src/ modules, directly or through other modules",
            harness_problems,
            modules=len(harness["harness"]["modules"]),
        ),
        criterion(
            "the demo driver is present and imports 0 src/ modules, directly or through other modules",
            driver_problems,
            modules=len(driver["modules"]),
        ),
        criterion(
            "0 tests in src/ branch on a demonstration flag or a seed",
            [f"{item['path']} {item['finding']}" for item in branches["demo_or_seed_tests"]]
            + [f"{item['path']} names {item['name']}" for item in branches["demo_or_seed_environment_names"]],
        ),
        criterion(
            "0 tests in src/ compare with a task, sequence or case id",
            [f"{item['path']}:{item['line']} {item['value']}" for item in branches["case_id_tests"]]
            + [f"the case-id pattern does not match the task file {stem}" for stem in pattern["not_matched"]]
            + ([] if pattern["names_checked"] else ["no task or sequence file name was found to check the pattern"]),
            names_checked=pattern["names_checked"],
        ),
        criterion(
            "every scanned Python module parses and has one dotted name",
            scan.unparsable + scan.duplicates,
            modules=len(scan.modules),
        ),
        criterion(
            "0 sealed paths read",
            (["a sealed path was requested and refused"] if tree.sealed_refused else [])
            + ([f"{tree.sealed_read} sealed paths were read"] if tree.sealed_read else []),
            sealed_paths_skipped=tree.sealed_skipped,
        ),
    ]
    return {
        "schema": SCHEMA,
        "check_id": CHECK_ID,
        "tree": tree.summary(),
        "entry_points": rows,
        "src_packages": list(scan.src_packages),
        "reach": {
            "src_modules": len(src_modules),
            "reachable_src_modules": len(src_modules) - len(unreachable),
            "unreachable_src_modules": unreachable,
        },
        "features": features,
        "harness": harness["harness"],
        "demo_driver": driver,
        "branches": branches,
        "criteria": criteria,
        "passed": all(item["passed"] for item in criteria),
    }


def write_new(path: Path, value: Mapping[str, Any]) -> None:
    data = (json.dumps(value, indent=1, sort_keys=True, ensure_ascii=True) + "\n").encode("ascii")
    with path.open("xb") as handle:
        handle.write(data)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 scripts/feature_reach.py", description=__doc__.splitlines()[0])
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--rev", help="the commit whose assignment directory is read from Git (default HEAD)")
    source.add_argument("--root", type=Path, help="a directory read as the assignment tree instead")
    parser.add_argument("--out", type=Path, required=True, help="the JSON report, a new file")
    arguments = parser.parse_args(argv)
    if arguments.out.exists():
        print(f"{arguments.out} exists; the report is a new file", file=sys.stderr)
        return 2
    try:
        report = check(open_tree(arguments.rev, arguments.root))
        write_new(arguments.out, report)
    except (TreeError, SealedPathError, OSError, UnicodeDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    for item in report["criteria"]:
        print(f"{CHECK_ID} {'pass' if item['passed'] else 'FAIL'}  {item['name']}")
        for problem in item["detail"]["problems"][:5]:
            print(f"    {problem}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
