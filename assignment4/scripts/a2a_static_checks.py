#!/usr/bin/env python3
"""The static checks of the A2A packages: T-A2A-02 (no shared code) and the call-graph part of T-A2A-11.

    python3 scripts/a2a_static_checks.py --check T-A2A-02 --out FILE
    python3 scripts/a2a_static_checks.py --check T-A2A-11 --out FILE

T-A2A-02. Every import of the packages src/desk and src/counterparty is read from the syntax tree (imports inside
functions and relative imports included). A finding is an import of one package by the other, or a first-party
module (a package or module under src/) that both import. The scan is then run on a planted copy: a module of
counterparty that imports desk, one of desk that imports counterparty, and a module that both import; the check
passes only when the real tree has no finding and each planted import is reported.

T-A2A-11. Three parts, each with a planted case that must be caught:
- tools: every ModelRequest of src/desk is listed with the tools it offers, and every tool handler registered in
  a ToolRegistry is followed through the functions it can call (a method call resolves to every function of
  that name in any module of src/desk, so the graph is larger than the real one); no offered tool and no
  handler reaches a function of the modules that send an A2A message;
- the contact step: the fields of desk.state.OpenVendorDispute are exactly kind and topic;
- prompts: no string constant or template under src/desk that a model receives (a system text, a prompt builder's
  text, a schema) holds an Agent Card path, a vendor endpoint, a vendor base address or a list of agents.
The trace part of T-A2A-11 (the send frames of the development run joined to plan steps) is deploy/m7_live.py's.

The report is JSON written to a new file. Standard library only. Exit status 0 when the check passes, 1 when it
does not, 2 when an input cannot be read.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parent.parent
SRC = ASSIGNMENT / "src"
PACKAGES = ("desk", "counterparty")
SCHEMA = "a4-static-check/1"
# The modules whose functions send an A2A message or hold its client.
SENDING_MODULES = ("desk/vendors/peer.py", "desk/vendors/contact.py", "desk/vendors/wiring.py")
PROMPT_MARKERS = ("/vendors/", "agent-card", "A4_VENDOR_BASE_URL", "http://counterparty", "list_remote_agents")
PROMPT_NAMES = ("SYSTEM", "PROMPT", "GUIDANCE", "SCHEMA", "INSTRUCTION")
MODEL_INPUT_CALLS = ("ModelRequest", "CodeText")


def modules(root: Path) -> Iterator[Path]:
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" not in path.parts:
            yield path


def tree_of(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=path.name)


# ---------------------------------------------------------------------------------------------------------
# T-A2A-02


def imports(path: Path, src: Path) -> list[tuple[str, int]]:
    """The absolute dotted names a module imports, with the line of each."""
    package = path.relative_to(src).with_suffix("").parts[:-1]
    found: list[tuple[str, int]] = []
    for node in ast.walk(tree_of(path)):
        if isinstance(node, ast.Import):
            found += [(alias.name, node.lineno) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = package[: len(package) - node.level + 1] if node.level else ()
            stem = ".".join([*base, *([node.module] if node.module else [])])
            found.append((stem, node.lineno))
            found += [(f"{stem}.{alias.name}", node.lineno) for alias in node.names]
        elif isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "import_module" and node.args:
            argument = node.args[0]
            if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                found.append((argument.value, node.lineno))
    return found


def first_party(name: str, src: Path) -> str | None:
    """The longest module or package under src/ that a dotted name names, as a dotted name."""
    parts = name.split(".")
    for length in range(len(parts), 0, -1):
        stem = src.joinpath(*parts[:length])
        if stem.with_suffix(".py").is_file() or (stem / "__init__.py").is_file():
            return ".".join(parts[:length])
    return None


def shared_code(src: Path) -> dict[str, Any]:
    """The cross-imports and the first-party modules that both packages import."""
    cross: list[str] = []
    imported: dict[str, dict[str, str]] = {package: {} for package in PACKAGES}
    counted: dict[str, int] = dict.fromkeys(PACKAGES, 0)
    for package, other in (PACKAGES, PACKAGES[::-1]):
        for path in modules(src / package):
            counted[package] += 1
            for name, line in imports(path, src):
                top = name.split(".")[0]
                where = f"{path.relative_to(src).as_posix()}:{line}"
                if top == other:
                    cross.append(f"{where} imports {name}")
                elif top != package:
                    own = first_party(name, src)
                    if own is not None:
                        imported[package].setdefault(own, where)
    both = sorted(set(imported[PACKAGES[0]]) & set(imported[PACKAGES[1]]))
    return {
        "modules": counted,
        "cross_imports": sorted(set(cross)),
        "imported_by_both": [
            {"module": name, **{package: imported[package][name] for package in PACKAGES}} for name in both
        ],
    }


def planted_shared_code() -> dict[str, Any]:
    """The same scan over a small planted tree that breaks the rule in all three ways."""
    with tempfile.TemporaryDirectory() as folder:
        src = Path(folder)
        files = {
            "desk/__init__.py": "",
            "desk/a.py": "def late():\n    from counterparty import b\n    import common.tool\n",
            "counterparty/__init__.py": "",
            "counterparty/b.py": "from desk.a import late\nfrom common import tool\n",
            "common/__init__.py": "",
            "common/tool.py": "",
        }
        for name, text in files.items():
            (src / name).parent.mkdir(exist_ok=True)
            (src / name).write_text(text, encoding="ascii")
        return shared_code(src)


def check_shared_code() -> dict[str, Any]:
    found, planted = shared_code(SRC), planted_shared_code()
    planted_files = {line.split(":")[0] for line in planted["cross_imports"]}
    criteria = [
        {"name": "0 imports from one package into the other", "pass": not found["cross_imports"]},
        {"name": "0 first-party modules imported by both", "pass": not found["imported_by_both"]},
        {
            "name": "the planted cross-imports and the planted shared module are reported",
            "pass": planted_files == {"desk/a.py", "counterparty/b.py"}
            and "common.tool" in {row["module"] for row in planted["imported_by_both"]},
        },
    ]
    return {"found": found, "planted": planted, "criteria": criteria}


# ---------------------------------------------------------------------------------------------------------
# T-A2A-11


class CallGraph:
    """Functions of src/desk by name, and the names each one calls: an attribute call and a call of an imported
    name resolve in every module, a call of a private attribute or of a plain name in the caller's own module."""

    def __init__(self, files: dict[str, ast.Module]) -> None:
        self.calls: dict[tuple[str, str], set[tuple[str, bool]]] = {}
        self.by_name: dict[str, list[tuple[str, str]]] = {}
        for name, tree in files.items():
            imported = {
                alias.asname or alias.name
                for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom)
                for alias in node.names
            }
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                    key = (name, f"{node.name}@{node.lineno}")
                    self.by_name.setdefault(node.name, []).append(key)
                    self.calls[key] = set()
                    for inner in ast.walk(node):
                        if isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute):
                            self.calls[key].add((inner.func.attr, not inner.func.attr.startswith("_")))
                        elif isinstance(inner, ast.Call) and isinstance(inner.func, ast.Name):
                            self.calls[key].add((inner.func.id, inner.func.id in imported))
                elif isinstance(node, ast.ClassDef):
                    for item in node.body:
                        if isinstance(item, ast.FunctionDef) and item.name in ("__init__", "__post_init__", "__call__"):
                            self.by_name.setdefault(node.name, []).append((name, f"{item.name}@{item.lineno}"))

    def reach(self, start: tuple[str, str], stop: frozenset[str]) -> dict[tuple[str, str], tuple[str, str] | None]:
        """Every function that a function can reach, with the function it was reached from."""
        seen: dict[tuple[str, str], tuple[str, str] | None] = {start: None}
        queue = [start]
        while queue:
            current = queue.pop()
            for called, elsewhere in self.calls.get(current, ()):
                if called in stop:
                    continue
                for target in self.by_name.get(called, ()):
                    if target not in seen and (elsewhere or target[0] == current[0]):
                        seen[target] = current
                        queue.append(target)
        return seen


# Methods of builtin types and of libraries: following them by name would connect every function to every other.
# The report fails when a sending module defines a function with one of these names.
COMMON = frozenset({"get", "append", "add", "update", "items", "keys", "values", "join", "execute", "split", "strip"})


def registered_handlers(files: dict[str, ast.Module]) -> list[tuple[str, str, str]]:
    """(module, tool name, handler name) of every ToolSpec in src/desk."""
    found: list[tuple[str, str, str]] = []
    for name, tree in files.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "ToolSpec" and len(node.args) >= 4:
                tool, handler = node.args[0], node.args[3]
                if isinstance(tool, ast.Constant):
                    found.append((name, str(tool.value), ast.unparse(handler)))
    return found


def offered_tools(files: dict[str, ast.Module]) -> list[dict[str, Any]]:
    """Every ModelRequest of src/desk and the tools it offers (none when the keyword is absent)."""
    found: list[dict[str, Any]] = []
    for name, tree in files.items():
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and getattr(node.func, "id", getattr(node.func, "attr", "")) == "ModelRequest"
            ):
                tools = [ast.unparse(word.value) for word in node.keywords if word.arg == "tools"]
                found.append({"where": f"{name}:{node.lineno}", "tools": tools})
    return found


def contact_fields(files: dict[str, ast.Module]) -> list[str]:
    for node in ast.walk(files["desk/state.py"]):
        if isinstance(node, ast.ClassDef) and node.name == "OpenVendorDispute":
            return sorted(
                item.target.id
                for item in node.body
                if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name)
            )
    return []


def prompt_strings(files: dict[str, ast.Module]) -> list[tuple[str, str]]:
    """The strings that reach a model: constants with a prompt's name, and the string arguments of the calls that
    build a model request or a code-written prompt text."""
    found: list[tuple[str, str]] = []
    for name, tree in files.items():
        for node in ast.walk(tree):
            holders: list[ast.AST] = []
            if isinstance(node, ast.Assign | ast.AnnAssign):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                names = [target.id for target in targets if isinstance(target, ast.Name)]
                if node.value is not None and any(part in one.upper() for one in names for part in PROMPT_NAMES):
                    holders.append(node.value)
            elif isinstance(node, ast.Call):
                called = getattr(node.func, "id", getattr(node.func, "attr", ""))
                if called in MODEL_INPUT_CALLS:
                    holders.append(node)
            for holder in holders:
                for inner in ast.walk(holder):
                    if isinstance(inner, ast.Constant) and isinstance(inner.value, str):
                        found.append((f"{name}:{inner.lineno}", inner.value))
    return found


def callers(files: dict[str, ast.Module], name: str) -> list[str]:
    """Every method call of that name in src/desk: module and enclosing function."""
    found: set[str] = set()
    for module, tree in files.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                calls = [inner.func for inner in ast.walk(node) if isinstance(inner, ast.Call)]
                if any(isinstance(called, ast.Attribute) and called.attr == name for called in calls):
                    found.add(f"{module}:{node.name}")
    return sorted(found)


# The send path, from the client's call up to the graph node: each function and its only allowed callers.
SEND_PATH = {
    "send_message": {"desk/vendors/contact.py:_send"},
    "_send_message": {"desk/vendors/contact.py:_run_round"},
    "_run_round": {"desk/vendors/contact.py:_dispute"},
    "_dispute": {"desk/vendors/contact.py:contact_and_wait"},
    "contact_and_wait": {
        "desk/vendors/nodes.py:make_vendor_contact_and_wait",
        "desk/vendors/nodes.py:vendor_contact_and_wait",
    },
}


def model_paths(files: dict[str, ast.Module]) -> dict[str, Any]:
    graph = CallGraph(files)
    handlers = registered_handlers(files)
    reached: list[str] = []
    listed: list[dict[str, Any]] = []
    for module, tool, handler in handlers:
        starts = [key for key in graph.by_name.get(handler.split(".")[-1], ()) if key[0] == module]
        functions: set[tuple[str, str]] = set()
        for start in starts:
            paths = graph.reach(start, COMMON)
            functions |= set(paths)
            for key in paths:
                if key[0] in SENDING_MODULES:
                    trail: list[str] = []
                    at: tuple[str, str] | None = key
                    while at is not None:
                        trail.append(f"{at[0]}:{at[1]}")
                        at = paths[at]
                    reached.append(f"{tool}: {' <- '.join(trail)}")
        listed.append(
            {"tool": tool, "handler": f"{module}:{handler}", "resolved": len(starts), "functions": len(functions)}
        )
    return {"handlers": listed, "handlers_reaching_a_send": sorted(reached), "model_requests": offered_tools(files)}


def check_model_paths() -> dict[str, Any]:
    files = {path.relative_to(SRC).as_posix(): tree_of(path) for path in modules(SRC / "desk")}
    found = model_paths(files)
    fields = contact_fields(files)
    strings = prompt_strings(files)
    marked = [f"{where}: {marker}" for where, text in strings for marker in PROMPT_MARKERS if marker in text]
    templates = sorted((SRC / "desk").rglob("*.txt"))
    marked += [
        f"{path.relative_to(SRC).as_posix()}: {marker}"
        for path in templates
        for marker in PROMPT_MARKERS
        if marker in path.read_text(encoding="utf-8")
    ]
    planted = {
        "desk/vendors/peer.py": ast.parse("def send_it():\n    pass\n"),
        "desk/tools.py": ast.parse(
            "from desk.vendors.peer import send_it\n\ndef helper():\n    send_it()\n\n"
            "def tool(arguments):\n    helper()\n\n"
            "registry.register(ToolSpec('bad', 'x', A, tool))\nModelRequest(system='s', tools=(one,))\n"
            "BAD_PROMPT = 'ask http://counterparty:8080/vendors/V001/a2a'\n"
        ),
    }
    planted_found = model_paths(planted)
    planted_marked = [m for _, text in prompt_strings(planted) for m in PROMPT_MARKERS if m in text]
    offering = [row for row in found["model_requests"] if row["tools"] not in ([], ["()"])]
    common_in_sending = [
        f"{module}:{name}"
        for module in SENDING_MODULES
        for name in sorted(
            node.name
            for node in ast.walk(files[module])
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name in COMMON
        )
    ]
    path_callers = {name: callers(files, name) for name in SEND_PATH}
    criteria = [
        {
            "name": "the only send path of an A2A message starts at the contact node",
            "pass": all(found_in and set(found_in) <= SEND_PATH[name] for name, found_in in path_callers.items()),
            "callers": path_callers,
        },
        {
            "name": "0 model-bound tools reach the A2A send path",
            "pass": not found["handlers_reaching_a_send"]
            and not offering
            and bool(found["handlers"])
            and not common_in_sending
            and all(row["resolved"] == 1 for row in found["handlers"]),
            "model_requests": len(found["model_requests"]),
            "requests_offering_a_tool": offering,
            "common_names_in_sending_modules": common_in_sending,
        },
        {
            "name": "the contact step has no vendor or address field",
            "pass": fields == ["kind", "topic"],
            "fields": fields,
        },
        {
            "name": "0 prompt strings hold an Agent Card URL, an endpoint or an agent list",
            "pass": not marked and len(strings) > 0,
            "strings": len(strings),
            "templates": len(templates),
            "marked": marked,
        },
        {
            "name": "a planted tool that reaches the send path, a planted offered tool and a planted prompt are caught",
            "pass": bool(planted_found["handlers_reaching_a_send"])
            and planted_found["model_requests"][0]["tools"] == ["(one,)"]
            and "/vendors/" in planted_marked,
        },
    ]
    return {"found": found, "planted": planted_found, "criteria": criteria}


def source_digest() -> str:
    digest = hashlib.sha256()
    for package in PACKAGES:
        for path in modules(SRC / package):
            digest.update(path.relative_to(SRC).as_posix().encode("ascii") + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


CHECKS = {"T-A2A-02": check_shared_code, "T-A2A-11": check_model_paths}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", required=True, choices=sorted(CHECKS))
    parser.add_argument("--out", required=True, type=Path)
    arguments = parser.parse_args(argv)
    try:
        body = CHECKS[arguments.check]()
    except (OSError, SyntaxError) as error:
        print(f"cannot read the source: {error}", file=sys.stderr)
        return 2
    report = {
        "schema": SCHEMA,
        "check": arguments.check,
        "source_sha256": source_digest(),
        **body,
        "pass": all(item["pass"] for item in body["criteria"]),
    }
    with arguments.out.open("x", encoding="ascii") as handle:
        handle.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"{arguments.check}: {'pass' if report['pass'] else 'FAIL'}")
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
