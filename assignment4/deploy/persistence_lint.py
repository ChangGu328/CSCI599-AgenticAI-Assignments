"""The persistence lint of check T-DEP-08: PostgreSQL is the only system of record.

It reads a tree (the assignment directory, or a planted fixture) and returns one finding per
problem; any finding fails the check. Standard library only.

In src/ (every *.py file, read with ast, never imported):

- graph-without-checkpointer: `.compile(...)` on a LangGraph graph (a value built by StateGraph,
  MessageGraph or Graph, a name or attribute bound to one, or a parameter annotated with one)
  without an explicit `checkpointer=` keyword whose value is not None. A `**kwargs` call is a
  finding too: the checkpointer must be visible.
- in-memory-checkpointer: a reference to MemorySaver or InMemorySaver;
- in-memory-store: a reference to InMemoryStore;
- module-level-store: a module-level dict, list, set or similar container that the module writes at
  run time (item assignment or deletion, a mutating method, an augmented assignment, or a `global`
  rebinding);
- file-write-outside-tmpfs: open() or io/gzip/... open in a write mode, os.open with a write flag,
  Path.open with a literal write mode or a mode= keyword, or Path.write_text / write_bytes, whose
  target is not provably under a
  tmpfs path of the compose file (/tmp): a constant or f-string under it, a Path or os.path.join
  built from one, or a value from the tempfile module, followed through local names.

Two labels, written on the line of the finding with a reason after the colon, exempt it:
`# a4-cache: <reason>` marks a labelled cache (in-memory-checkpointer, in-memory-store and
module-level-store), and `# a4-tmpfs: <reason>` asserts that a write's computed target lies under a
tmpfs path. A label is visible to every reviewer; the findings list names none of them.

In deploy/compose/compose.yaml (parsed by deploy/compose_subset.py; a service whose image is the
PostgreSQL or pgvector image is the database, every other service is an application service):

- app-service-not-read-only: an application service without `read_only: true`;
- app-service-without-tmpfs: an application service without a tmpfs on /tmp;
- app-service-volume: an application service with a volume;
- app-service-env-file: an application service that reads an environment file;
- no-named-database-volume: no database service keeps /var/lib/postgresql/data on a volume that
  the top-level `volumes:` declares;
- compose-missing, compose-unparsable: the file is absent or leaves the subset.

In deploy/cloud/commands.py: no-cloud-sql-definition when no argument list creates a Cloud SQL for
PostgreSQL instance. And source-unparsable for a src/ file that ast cannot read.

Known limits: a value reached only through another module, a container built by a function call
the lint does not know, a write through a library other than those above, and a graph built by a
factory function are not followed.

Usage: python3 -m deploy.persistence_lint [--root DIR] [--out FILE]
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from deploy.compose_subset import ComposeSyntaxError, Node, parse

SCHEMA = "a4-persistence-lint/1"
CHECK = "T-DEP-08"
SOURCE_DIR = "src"
COMPOSE_FILE = "deploy/compose/compose.yaml"
CLOUD_COMMANDS = "deploy/cloud/commands.py"
DEFAULT_TMPFS = ("/tmp",)
DATABASE_IMAGES = ("pgvector/pgvector:", "postgres:")
DATABASE_DATA = "/var/lib/postgresql/data"

KINDS = (
    "graph-without-checkpointer",
    "in-memory-checkpointer",
    "in-memory-store",
    "module-level-store",
    "file-write-outside-tmpfs",
    "source-unparsable",
    "app-service-not-read-only",
    "app-service-without-tmpfs",
    "app-service-volume",
    "app-service-env-file",
    "no-named-database-volume",
    "compose-missing",
    "compose-unparsable",
    "no-cloud-sql-definition",
)

GRAPH_CLASSES = frozenset({"StateGraph", "MessageGraph", "Graph"})
IN_MEMORY = {
    "MemorySaver": "in-memory-checkpointer",
    "InMemorySaver": "in-memory-checkpointer",
    "InMemoryStore": "in-memory-store",
}
CONTAINER_CALLS = frozenset(
    {"dict", "list", "set", "defaultdict", "OrderedDict", "deque", "Counter", "ChainMap", "WeakValueDictionary"}
)
MUTATORS = frozenset(
    {
        "append",
        "appendleft",
        "extend",
        "extendleft",
        "insert",
        "add",
        "update",
        "setdefault",
        "pop",
        "popitem",
        "popleft",
        "remove",
        "discard",
        "clear",
        "__setitem__",
        "__delitem__",
    }
)
PATH_CLASSES = frozenset({"Path", "PurePath", "PosixPath", "PurePosixPath"})
# Modules whose open() takes the path first and the mode second, like the builtin.
OPEN_MODULES = frozenset({"io", "codecs", "gzip", "bz2", "lzma", "tarfile"})
OS_WRITE_FLAGS = frozenset({"O_WRONLY", "O_RDWR", "O_CREAT", "O_APPEND", "O_TRUNC"})
MODE = re.compile(r"[rwxabtU+]{1,4}")
CACHE_LABEL = re.compile(r"#\s*a4-cache:\s*\S")
TMPFS_LABEL = re.compile(r"#\s*a4-tmpfs:\s*\S")


@dataclass(frozen=True, order=True)
class Finding:
    path: str
    line: int
    kind: str
    message: str

    def as_dict(self) -> dict[str, object]:
        return {"kind": self.kind, "path": self.path, "line": self.line, "message": self.message}


def _name_of(node: ast.expr) -> str | None:
    """The last identifier of a Name or Attribute, such as StateGraph in langgraph.graph.StateGraph."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


class _Source:
    """The facts of one module that the source rules need."""

    def __init__(self, tree: ast.Module, text: str, relative: str, tmpfs: Sequence[str]) -> None:
        self.tree = tree
        self.lines = text.splitlines()
        self.relative = relative
        self.tmpfs = tuple(tmpfs)
        self.graph_classes = set(GRAPH_CLASSES)
        self.tempfile_names: set[str] = set()
        self.bindings: dict[str, list[ast.expr]] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                for alias in node.names:
                    if node.module.startswith("langgraph") and alias.name in GRAPH_CLASSES:
                        self.graph_classes.add(alias.asname or alias.name)
                    if node.module == "tempfile":
                        self.tempfile_names.add(alias.asname or alias.name)
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    self._bind(target, node.value)
            elif isinstance(node, ast.AnnAssign | ast.NamedExpr):
                self._bind(node.target, node.value)
            elif isinstance(node, ast.With | ast.AsyncWith):
                for item in node.items:
                    if item.optional_vars is not None:
                        self._bind(item.optional_vars, item.context_expr)

    def _bind(self, target: ast.expr, value: ast.expr | None) -> None:
        if value is None:  # an annotation without a value binds nothing
            return
        if isinstance(target, ast.Tuple | ast.List):
            for element in target.elts:
                self._bind(element, value)
            return
        name = _name_of(target)
        if name is not None:
            self.bindings.setdefault(name, []).append(value)

    def labelled(self, node: ast.AST, label: re.Pattern[str]) -> bool:
        first = getattr(node, "lineno", 0)
        last = getattr(node, "end_lineno", None) or first
        return any(
            label.search(self.lines[number - 1]) for number in range(first, last + 1) if number <= len(self.lines)
        )

    def finding(self, node: ast.AST, kind: str, message: str) -> Finding:
        return Finding(self.relative, getattr(node, "lineno", 0), kind, message)

    # Graphs.

    def is_graph_class(self, node: ast.expr) -> bool:
        if isinstance(node, ast.Subscript):
            node = node.value
        name = _name_of(node)
        return name is not None and (name in self.graph_classes or name in GRAPH_CLASSES)

    def graph_names(self) -> set[str]:
        names: set[str] = set()
        for name, values in self.bindings.items():
            if any(isinstance(value, ast.Call) and self.is_graph_class(value.func) for value in values):
                names.add(name)
        for node in ast.walk(self.tree):
            if isinstance(node, ast.arg) and node.annotation is not None and self.is_graph_class(node.annotation):
                names.add(node.arg)
            elif isinstance(node, ast.AnnAssign) and self.is_graph_class(node.annotation):
                bound = _name_of(node.target)
                if bound is not None:
                    names.add(bound)
        return names

    def compile_findings(self) -> list[Finding]:
        graphs = self.graph_names()
        findings = []
        for node in ast.walk(self.tree):
            if not (
                isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "compile"
            ):
                continue
            receiver = node.func.value
            if isinstance(receiver, ast.Call):
                is_graph = self.is_graph_class(receiver.func)
            else:
                name = _name_of(receiver)
                is_graph = name is not None and name in graphs
            if not is_graph:
                continue
            given = [keyword for keyword in node.keywords if keyword.arg == "checkpointer"]
            if given and not (isinstance(given[0].value, ast.Constant) and given[0].value.value is None):
                continue
            hidden = any(keyword.arg is None for keyword in node.keywords)
            detail = " (pass it explicitly, not through **kwargs)" if hidden else ""
            findings.append(
                self.finding(
                    node,
                    "graph-without-checkpointer",
                    f"a graph is compiled without the PostgreSQL checkpointer{detail}",
                )
            )
        return findings

    # In-memory savers and stores.

    def in_memory_findings(self) -> list[Finding]:
        seen: set[tuple[int, str]] = set()
        findings = []
        for node in ast.walk(self.tree):
            names: list[tuple[ast.AST, str]] = []
            if isinstance(node, ast.Name | ast.Attribute):
                name = _name_of(node)
                if name in IN_MEMORY:
                    names.append((node, name))
            elif isinstance(node, ast.ImportFrom):
                names.extend((node, alias.name) for alias in node.names if alias.name in IN_MEMORY)
            for where, name in names:
                kind = IN_MEMORY[name]
                key = (getattr(where, "lineno", 0), kind)
                if key in seen or self.labelled(where, CACHE_LABEL):
                    continue
                seen.add(key)
                findings.append(self.finding(where, kind, f"{name} keeps state in the process, outside PostgreSQL"))
        return findings

    # Module-level stores.

    def _is_container(self, value: ast.expr) -> bool:
        if isinstance(value, ast.Dict | ast.List | ast.Set | ast.DictComp | ast.ListComp | ast.SetComp):
            return True
        return isinstance(value, ast.Call) and _name_of(value.func) in CONTAINER_CALLS

    def _module_containers(self) -> dict[str, ast.stmt]:
        containers: dict[str, ast.stmt] = {}
        pending: list[ast.stmt] = list(self.tree.body)
        while pending:
            statement = pending.pop(0)
            if isinstance(statement, ast.If | ast.Try):
                pending.extend(statement.body)
                pending.extend(statement.orelse)
                if isinstance(statement, ast.Try):
                    pending.extend(statement.finalbody)
                    for handler in statement.handlers:
                        pending.extend(handler.body)
                continue
            targets: list[ast.expr] = []
            value: ast.expr | None = None
            if isinstance(statement, ast.Assign):
                targets, value = statement.targets, statement.value
            elif isinstance(statement, ast.AnnAssign) and statement.value is not None:
                targets, value = [statement.target], statement.value
            if value is not None and self._is_container(value):
                for target in targets:
                    if isinstance(target, ast.Name):
                        containers.setdefault(target.id, statement)
        return containers

    def _written(self, names: set[str]) -> set[str]:
        written: set[str] = set()
        rebound_in_functions: set[str] = set()
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Assign | ast.Delete):
                targets = node.targets
            elif isinstance(node, ast.AugAssign):
                targets = [node.target]
            else:
                targets = []
            for target in targets:
                if isinstance(target, ast.Subscript) and _name_of(target.value) in names:
                    written.add(str(_name_of(target.value)))
                elif isinstance(node, ast.AugAssign) and isinstance(target, ast.Name) and target.id in names:
                    written.add(target.id)
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in MUTATORS
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id in names
            ):
                written.add(node.func.value.id)
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                declared = {name for inner in ast.walk(node) if isinstance(inner, ast.Global) for name in inner.names}
                for inner in ast.walk(node):
                    if isinstance(inner, ast.Name) and isinstance(inner.ctx, ast.Store) and inner.id in declared:
                        rebound_in_functions.add(inner.id)
        return written | (rebound_in_functions & names)

    def store_findings(self) -> list[Finding]:
        containers = self._module_containers()
        findings = []
        for name in sorted(self._written(set(containers))):
            statement = containers[name]
            if self.labelled(statement, CACHE_LABEL):
                continue
            message = (
                f"module-level {name} is written at run time; long-term state belongs in PostgreSQL "
                "(a cache carries the label '# a4-cache: <reason>')"
            )
            findings.append(self.finding(statement, "module-level-store", message))
        return findings

    # File writes.

    def under_tmpfs(self, node: ast.expr, seen: frozenset[str] = frozenset()) -> bool:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if ".." in node.value.split("/"):
                return False  # a path that climbs out cannot be proved to stay under the tmpfs
            return any(node.value == root or node.value.startswith(root.rstrip("/") + "/") for root in self.tmpfs)
        if isinstance(node, ast.JoinedStr):
            return bool(node.values) and self.under_tmpfs(node.values[0], seen)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            return self.under_tmpfs(node.left, seen)
        if isinstance(node, ast.Attribute) and node.attr == "name":
            return self.under_tmpfs(node.value, seen)
        if isinstance(node, ast.Call):
            func = node.func
            if self._is_tempfile(func):
                return True
            name = _name_of(func)
            if name in PATH_CLASSES:
                return bool(node.args) and self.under_tmpfs(node.args[0], seen)
            if isinstance(func, ast.Attribute) and func.attr in {"joinpath", "with_name", "with_suffix", "resolve"}:
                return self.under_tmpfs(func.value, seen)
            if isinstance(func, ast.Attribute) and func.attr == "join" and _name_of(func.value) == "path":
                return bool(node.args) and self.under_tmpfs(node.args[0], seen)
            return False
        if isinstance(node, ast.Name):
            values = self.bindings.get(node.id, [])
            if not values or node.id in seen:
                return False
            return all(self.under_tmpfs(value, seen | {node.id}) for value in values)
        return False

    def _is_tempfile(self, func: ast.expr) -> bool:
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "tempfile":
            return True
        return isinstance(func, ast.Name) and func.id in self.tempfile_names

    @staticmethod
    def _mode(node: ast.Call, position: int) -> ast.expr | None:
        for keyword in node.keywords:
            if keyword.arg == "mode":
                return keyword.value
        return node.args[position] if len(node.args) > position else None

    @staticmethod
    def _writes(mode: ast.expr | None) -> bool:
        if mode is None:
            return False
        if isinstance(mode, ast.Constant) and isinstance(mode.value, str):
            return any(flag in mode.value for flag in "wax+")
        return True  # a mode the lint cannot read may write

    def _write_target(self, node: ast.Call) -> ast.expr | None:
        """The path that the call writes to, or None when the call writes no file."""
        func = node.func
        if isinstance(func, ast.Name) and func.id == "open":
            if self._writes(self._mode(node, 1)):
                return node.args[0] if node.args else ast.Constant(value=None)
            return None
        if not isinstance(func, ast.Attribute):
            return None
        if func.attr in {"write_text", "write_bytes"}:
            return func.value
        if func.attr != "open":
            return None
        owner = func.value.id if isinstance(func.value, ast.Name) else None
        if owner == "os":
            flags = {item.attr for item in ast.walk(node) if isinstance(item, ast.Attribute)}
            flags |= {item.id for item in ast.walk(node) if isinstance(item, ast.Name)}
            if flags & OS_WRITE_FLAGS:
                return node.args[0] if node.args else ast.Constant(value=None)
            return None
        if owner in OPEN_MODULES:
            if self._writes(self._mode(node, 1)):
                return node.args[0] if node.args else ast.Constant(value=None)
            return None
        # Path.open(mode): the mode is a literal file mode or a mode= keyword. Any other first
        # argument (a stream, a URL, a file name) belongs to some other open(), such as a PDF reader's.
        keyword = next((item.value for item in node.keywords if item.arg == "mode"), None)
        first = node.args[0] if node.args else None
        if keyword is not None:
            return func.value if self._writes(keyword) else None
        if isinstance(first, ast.Constant) and isinstance(first.value, str) and MODE.fullmatch(first.value):
            return func.value if self._writes(first) else None
        return None

    def write_findings(self) -> list[Finding]:
        findings = []
        for node in ast.walk(self.tree):
            if not isinstance(node, ast.Call):
                continue
            target = self._write_target(node)
            if target is None or self.under_tmpfs(target) or self.labelled(node, TMPFS_LABEL):
                continue
            roots = ", ".join(self.tmpfs)
            findings.append(
                self.finding(node, "file-write-outside-tmpfs", f"a file write whose target is not under {roots}")
            )
        return findings

    def findings(self) -> list[Finding]:
        return [*self.compile_findings(), *self.in_memory_findings(), *self.store_findings(), *self.write_findings()]


def lint_source(text: str, relative: str, tmpfs: Sequence[str] = DEFAULT_TMPFS) -> list[Finding]:
    try:
        tree = ast.parse(text, filename=relative)
    except (SyntaxError, ValueError) as error:
        return [Finding(relative, getattr(error, "lineno", 0) or 0, "source-unparsable", type(error).__name__)]
    return _Source(tree, text, relative, tmpfs).findings()


def _service_line(text: str, service: str) -> int:
    for number, line in enumerate(text.splitlines(), start=1):
        if line == f"  {service}:":
            return number
    return 0


def _strings(node: Node | None) -> list[str]:
    if isinstance(node, str):
        return [node]
    if isinstance(node, list):
        return [item for item in node if isinstance(item, str)]
    return []


def _volume_source_target(entry: Node) -> tuple[str, str] | None:
    if isinstance(entry, str):
        parts = entry.split(":")
        return (parts[0], parts[1]) if len(parts) >= 2 else None
    if isinstance(entry, dict):
        source, target = entry.get("source"), entry.get("target")
        if isinstance(source, str) and isinstance(target, str):
            return source, target
    return None


def lint_compose(text: str, relative: str = COMPOSE_FILE) -> tuple[list[Finding], tuple[str, ...]]:
    """The compose findings and the tmpfs paths of the application services."""
    try:
        document = parse(text)
    except ComposeSyntaxError as error:
        return [Finding(relative, 0, "compose-unparsable", str(error))], DEFAULT_TMPFS
    services = document.get("services")
    if not isinstance(services, dict) or not services:
        return [Finding(relative, 0, "compose-unparsable", "no services mapping")], DEFAULT_TMPFS
    declared = document.get("volumes")
    named_volumes = set(declared) if isinstance(declared, dict) else set()
    findings: list[Finding] = []
    tmpfs_paths: set[str] = set()
    database_volume = False
    for name, service in services.items():
        line = _service_line(text, name)
        if not isinstance(service, dict):
            findings.append(Finding(relative, line, "compose-unparsable", f"service {name} is not a mapping"))
            continue
        image = service.get("image")
        if isinstance(image, str) and image.startswith(DATABASE_IMAGES):
            for entry in service.get("volumes", []) if isinstance(service.get("volumes"), list) else []:
                pair = _volume_source_target(entry)
                if pair and pair[0] in named_volumes and pair[1].rstrip("/") == DATABASE_DATA:
                    database_volume = True
            continue
        if service.get("read_only") != "true":
            findings.append(
                Finding(relative, line, "app-service-not-read-only", f"{name} has no read-only root file system")
            )
        mounts = [item.split(":", 1)[0].rstrip("/") or "/" for item in _strings(service.get("tmpfs"))]
        tmpfs_paths.update(mounts)
        if "/tmp" not in mounts:
            findings.append(Finding(relative, line, "app-service-without-tmpfs", f"{name} has no tmpfs on /tmp"))
        if "volumes" in service:
            findings.append(Finding(relative, line, "app-service-volume", f"{name} mounts a volume"))
        if "env_file" in service:
            findings.append(Finding(relative, line, "app-service-env-file", f"{name} reads an environment file"))
    if not database_volume:
        message = f"no database service keeps {DATABASE_DATA} on a volume declared under the top-level volumes"
        findings.append(Finding(relative, 0, "no-named-database-volume", message))
    return findings, tuple(sorted(tmpfs_paths)) or DEFAULT_TMPFS


def _creates_cloud_sql(node: ast.Tuple) -> bool:
    words = [item.value for item in node.elts if isinstance(item, ast.Constant) and isinstance(item.value, str)]
    sequence = ["sql", "instances", "create"]
    return any(words[index : index + 3] == sequence for index in range(len(words)))


def lint_cloud_sql(root: Path) -> list[Finding]:
    path = root / CLOUD_COMMANDS
    message = "no argument list in deploy/cloud/commands.py creates a Cloud SQL for PostgreSQL instance"
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=CLOUD_COMMANDS)
    except (OSError, SyntaxError, ValueError, UnicodeDecodeError):
        return [Finding(CLOUD_COMMANDS, 0, "no-cloud-sql-definition", message)]
    tuples = [node for node in ast.walk(tree) if isinstance(node, ast.Tuple)]
    creates = any(_creates_cloud_sql(node) for node in tuples)
    postgres = any(
        isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node.value.startswith("--database-version=POSTGRES")
        for node in ast.walk(tree)
    )
    return [] if creates and postgres else [Finding(CLOUD_COMMANDS, 0, "no-cloud-sql-definition", message)]


def _source_files(root: Path) -> Iterable[Path]:
    source = root / SOURCE_DIR
    if not source.is_dir():
        return []
    return sorted(path for path in source.rglob("*.py") if "__pycache__" not in path.parts)


def lint_tree(root: Path) -> list[Finding]:
    """Every finding of the tree, sorted by path and line."""
    findings: list[Finding] = []
    compose = root / COMPOSE_FILE
    if compose.is_file():
        compose_findings, tmpfs = lint_compose(compose.read_text(encoding="utf-8"))
        findings.extend(compose_findings)
    else:
        findings.append(Finding(COMPOSE_FILE, 0, "compose-missing", "the compose file is missing"))
        tmpfs = DEFAULT_TMPFS
    for path in _source_files(root):
        relative = path.relative_to(root).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            findings.append(Finding(relative, 0, "source-unparsable", type(error).__name__))
            continue
        findings.extend(lint_source(text, relative, tmpfs))
    findings.extend(lint_cloud_sql(root))
    return sorted(findings)


def report(findings: Sequence[Finding]) -> dict[str, object]:
    return {
        "schema": SCHEMA,
        "check": CHECK,
        "passed": not findings,
        "finding_count": len(findings),
        "findings": [finding.as_dict() for finding in findings],
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The persistence lint of check T-DEP-08.")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--out", type=Path, help="write the findings list as JSON to this new file")
    args = parser.parse_args(argv)
    findings = lint_tree(args.root)
    text = json.dumps(report(findings), indent=2, sort_keys=True) + "\n"
    if args.out is None:
        sys.stdout.write(text)
    else:
        try:
            with args.out.open("x", encoding="ascii") as handle:
                handle.write(text)
        except OSError as error:
            print(f"the findings list could not be written: {type(error).__name__}", file=sys.stderr)
            return 2
    return 0 if not findings else 1


if __name__ == "__main__":
    sys.exit(main())
