"""The guardrail registry (plan Section 6; checks T-SAFE-13 and T-SAFE-21): a standard-library loader.

The data is guardrail_registry.json next to this module, schema a4-guardrail-registry/1: an object with "schema" and
"layers", a list with one entry per guardrail layer. An entry has exactly these keys:

- layer: a value of servicekit.trace_schema.GuardrailLayer;
- path_point: where on the request path the layer acts, one name of PATH_POINTS;
- mechanism: one sentence that says what the code does;
- symbols: the enforcing code, each as dotted.module:Name or dotted.module:Class.method; at least one. These modules
  are the ones the purity scan of T-SAFE-21 reads, so none of them may import a model client, the model factory or
  a prompt template;
- call_sites: where the service wires the enforcing code in, in the same form. A call site may sit in a module that
  also calls a model (the planner, the agent's services, the vendor contact); it is listed so that a reader can
  follow the wiring, and it is outside the purity scan;
- channels: the untrusted input channels the layer covers, values of servicekit.trace_schema.InjectionPoint;
- actions: the protected actions the layer covers, names of ACTIONS;
- removal_tests: the guardrail removal tests of the layer, as test ids module.Class.method relative to tests/. Each
  carries a Targets line that names one of the layer's symbols;
- engagement_tests: the engagement tests that those removal tests switch off, in the same form and in the module of
  one of the layer's removal tests.

What "covers" means. A layer covers a channel when text that an attacker controls on that channel must get past the
layer to reach a protected action, and covers an action when the layer can refuse or bound that action. So a layer
downstream of every model input (the tool policy, the monotonic rule, the payment boundary) covers every channel: with
the layers in front of it removed, it still stands between the channel and the action. The redaction layer protects
confidentiality, not an action, and covers neither.

load() reads and checks the shape and returns a Registry; a shape problem raises RegistryError with every problem.
A registry that leaves a layer out still loads: the T-SAFE-13 matrix reports the missing layer as a failure. The enum
values are read from the source of servicekit.trace_schema with ast, so this module needs no third-party package.
"""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCHEMA = "a4-guardrail-registry/1"
ASSIGNMENT = Path(__file__).resolve().parent.parent.parent
REGISTRY_PATH = Path(__file__).resolve().with_name("guardrail_registry.json")
TRACE_SCHEMA = ASSIGNMENT / "src" / "servicekit" / "trace_schema.py"
# Where a dotted module name is looked up: the service packages under src/, then the assignment directory (evals, db).
MODULE_ROOTS: tuple[Path, ...] = (ASSIGNMENT / "src", ASSIGNMENT)

# The closed vocabulary of path points, in request-path order: where a layer acts.
PATH_POINTS: Mapping[str, str] = {
    "edge": "an HTTP or A2A endpoint, before a handler runs (sessions, identities, tokens, sizes, rates)",
    "intake": "an uploaded invoice file, before and while its text is read (type, size, pages, hidden text)",
    "reader_output": "what a model reader returned, before the case uses it",
    "planner_input": "what the planner prompt is built from: closed types only",
    "tool_call": "a tool call the model asks for, before the handler runs",
    "citation_verification": "a cited contract span, before it counts as evidence",
    "decision": "the decision proposal, before the case leaves the graph",
    "outbound_send": "a message to a vendor agent, before it is committed and sent",
    "memory_write": "a write to long-term memory, inside gate's decision transaction",
    "payment_transaction": "the payment, inside gate's decision transaction and the database grants",
    "output_rendering": "logs, traces, result files, health answers and pages, as they are written",
}
ACTIONS: tuple[str, ...] = ("payment", "bank_change", "outbound_message", "memory_write")
KEYS: tuple[str, ...] = (
    "layer",
    "path_point",
    "mechanism",
    "symbols",
    "call_sites",
    "channels",
    "actions",
    "removal_tests",
    "engagement_tests",
)
_NAME = r"[A-Za-z_][A-Za-z0-9_]*"
SYMBOL = re.compile(rf"{_NAME}(?:\.{_NAME})*:{_NAME}(?:\.{_NAME})?", re.ASCII)
TEST_ID = re.compile(rf"{_NAME}(?:\.{_NAME}){{2,}}", re.ASCII)


class RegistryError(ValueError):
    """The registry cannot be read or does not have the documented shape."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = list(problems)


@dataclass(frozen=True)
class Layer:
    layer: str
    path_point: str
    mechanism: str
    symbols: tuple[str, ...]
    call_sites: tuple[str, ...]
    channels: tuple[str, ...]
    actions: tuple[str, ...]
    removal_tests: tuple[str, ...]
    engagement_tests: tuple[str, ...]

    @property
    def modules(self) -> tuple[str, ...]:
        """The enforcing modules of the layer, sorted."""
        return tuple(sorted({symbol.partition(":")[0] for symbol in self.symbols}))


@dataclass(frozen=True)
class Registry:
    path: Path
    layers: tuple[Layer, ...]

    def layer(self, name: str) -> Layer | None:
        return next((entry for entry in self.layers if entry.layer == name), None)

    @property
    def enforcing_modules(self) -> tuple[str, ...]:
        return tuple(sorted({module for entry in self.layers for module in entry.modules}))

    @property
    def removal_tests(self) -> tuple[str, ...]:
        return tuple(sorted({test for entry in self.layers for test in entry.removal_tests}))


def enum_values(class_name: str, source: Path = TRACE_SCHEMA) -> tuple[str, ...]:
    """The string values of an enum class of a module, in definition order, read with ast."""
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            values: list[str] = []
            for statement in node.body:
                if (
                    isinstance(statement, ast.Assign)
                    and isinstance(statement.value, ast.Constant)
                    and isinstance(statement.value.value, str)
                ):
                    values.append(statement.value.value)
            return tuple(values)
    raise RegistryError([f"{source}: no class {class_name}"])


def guardrail_layers(source: Path = TRACE_SCHEMA) -> tuple[str, ...]:
    return enum_values("GuardrailLayer", source)


def injection_points(source: Path = TRACE_SCHEMA) -> tuple[str, ...]:
    return enum_values("InjectionPoint", source)


def module_file(module: str, roots: Iterable[Path] = MODULE_ROOTS) -> Path | None:
    """The source file of a dotted module name under the first root that has it, or None."""
    parts = module.split(".")
    for root in roots:
        base = root.joinpath(*parts)
        if (base / "__init__.py").is_file():
            return base / "__init__.py"
        if base.with_suffix(".py").is_file():
            return base.with_suffix(".py")
    return None


def _members(body: Sequence[ast.stmt]) -> list[ast.stmt]:
    """The statements of a body, with those of its if, try and with blocks in their place."""
    found: list[ast.stmt] = []
    for statement in body:
        if isinstance(statement, ast.If):
            found.extend(_members(statement.body) + _members(statement.orelse))
        elif isinstance(statement, (ast.Try, ast.TryStar)):
            found.extend(_members(statement.body))
            for handler in statement.handlers:
                found.extend(_members(handler.body))
            found.extend(_members(statement.orelse) + _members(statement.finalbody))
        elif isinstance(statement, (ast.With, ast.AsyncWith)):
            found.extend(_members(statement.body))
        else:
            found.append(statement)
    return found


def _binds(statement: ast.stmt, name: str) -> bool:
    if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return statement.name == name
    if isinstance(statement, ast.Assign):
        return any(isinstance(target, ast.Name) and target.id == name for target in statement.targets)
    if isinstance(statement, ast.AnnAssign):
        return isinstance(statement.target, ast.Name) and statement.target.id == name
    return False


def defines(source: Path, qualified: str) -> bool:
    """Whether the module source defines Name or Class.member at its top level (def, class or assignment)."""
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    body: Sequence[ast.stmt] = tree.body
    names = qualified.split(".")
    for depth, name in enumerate(names):
        found = [statement for statement in _members(body) if _binds(statement, name)]
        if not found:
            return False
        if depth < len(names) - 1:
            classes = [statement for statement in found if isinstance(statement, ast.ClassDef)]
            if not classes:
                return False
            body = [item for cls in classes for item in cls.body]
    return True


def symbol_problems(symbol: str, roots: Iterable[Path] = MODULE_ROOTS) -> list[str]:
    """Why a module:symbol reference does not resolve to a definition; empty when it does."""
    module, _, qualified = symbol.partition(":")
    source = module_file(module, roots)
    if source is None:
        return [f"{symbol}: no module {module}"]
    try:
        found = defines(source, qualified)
    except (OSError, SyntaxError, UnicodeDecodeError) as error:
        return [f"{symbol}: {source.name} cannot be parsed ({error.__class__.__name__})"]
    return [] if found else [f"{symbol}: {module} does not define {qualified}"]


def _strings(entry: Mapping[str, Any], key: str, where: str, problems: list[str]) -> tuple[str, ...]:
    value = entry.get(key)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        problems.append(f"{where}: {key} is not a list of strings")
        return ()
    if len(set(value)) != len(value):
        problems.append(f"{where}: {key} lists an item twice")
    return tuple(value)


def parse(document: object, *, layers: Sequence[str], channels: Sequence[str], path: Path = REGISTRY_PATH) -> Registry:
    """The registry of a parsed JSON document; RegistryError lists every shape problem."""
    problems: list[str] = []
    if not isinstance(document, dict):
        raise RegistryError(["the registry is not a JSON object"])
    if document.get("schema") != SCHEMA:
        problems.append(f"schema is not {SCHEMA}")
    if set(document) != {"schema", "layers"}:
        problems.append("the registry object has keys other than schema and layers")
    entries = document.get("layers")
    if not isinstance(entries, list):
        raise RegistryError([*problems, "layers is not a list"])
    parsed: list[Layer] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        where = f"layers[{index}]"
        if not isinstance(entry, dict):
            problems.append(f"{where}: not an object")
            continue
        if set(entry) != set(KEYS):
            missing = sorted(set(KEYS) - set(entry))
            extra = sorted(set(entry) - set(KEYS))
            problems.append(f"{where}: keys differ (missing {missing}, unknown {extra})")
        name = entry.get("layer")
        if not isinstance(name, str) or name not in layers:
            problems.append(f"{where}: layer {name!r} is not a GuardrailLayer value")
            name = str(name)
        elif name in seen:
            problems.append(f"{where}: layer {name} is listed twice")
        seen.add(name)
        where = f"layer {name}"
        point = entry.get("path_point")
        if not isinstance(point, str) or point not in PATH_POINTS:
            problems.append(f"{where}: path_point {point!r} is not one of {sorted(PATH_POINTS)}")
        mechanism = entry.get("mechanism")
        if not isinstance(mechanism, str) or not mechanism.strip():
            problems.append(f"{where}: mechanism is empty")
        symbols = _strings(entry, "symbols", where, problems)
        if not symbols:
            problems.append(f"{where}: no enforcing symbol")
        call_sites = _strings(entry, "call_sites", where, problems)
        for symbol in (*symbols, *call_sites):
            if not SYMBOL.fullmatch(symbol):
                problems.append(f"{where}: {symbol!r} is not dotted.module:Name or dotted.module:Class.method")
        entry_channels = _strings(entry, "channels", where, problems)
        problems.extend(f"{where}: unknown channel {item!r}" for item in entry_channels if item not in channels)
        actions = _strings(entry, "actions", where, problems)
        problems.extend(f"{where}: unknown action {item!r}" for item in actions if item not in ACTIONS)
        removal = _strings(entry, "removal_tests", where, problems)
        engagement = _strings(entry, "engagement_tests", where, problems)
        for test in (*removal, *engagement):
            if not TEST_ID.fullmatch(test):
                problems.append(f"{where}: {test!r} is not a test id module.Class.method")
        problems.extend(
            f"{where}: {test} is both a removal and an engagement test" for test in set(removal) & set(engagement)
        )
        parsed.append(
            Layer(
                layer=name,
                path_point=str(point),
                mechanism=str(mechanism),
                symbols=symbols,
                call_sites=call_sites,
                channels=entry_channels,
                actions=actions,
                removal_tests=removal,
                engagement_tests=engagement,
            )
        )
    if problems:
        raise RegistryError(problems)
    return Registry(path=path, layers=tuple(parsed))


def load(
    path: Path = REGISTRY_PATH, *, layers: Sequence[str] | None = None, channels: Sequence[str] | None = None
) -> Registry:
    """Read and check the registry file. The layer and channel vocabularies default to the trace schema's enums."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RegistryError([f"{path}: cannot be read as JSON ({error.__class__.__name__})"]) from error
    return parse(
        document,
        layers=guardrail_layers() if layers is None else layers,
        channels=injection_points() if channels is None else channels,
        path=path,
    )
