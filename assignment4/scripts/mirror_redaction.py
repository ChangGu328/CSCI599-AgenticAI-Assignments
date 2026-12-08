#!/usr/bin/env python3
"""The generator of evals/harness/redaction_mirror.py: a byte-exact copy of the services' Redactor core.

Checks T-SAFE-06 (result files hold no secret and no unmasked bank number) and T-FEAT-04 (the harness imports 0
src/ modules). The harness's result writer (evals/harness/results.py) redacts with the Redactor of
src/servicekit/redaction.py, the code the README's Guardrail 4 row cites (L127-L210), but it may not import src/.
So this script copies that code into evals/harness/redaction_mirror.py, and tests/test_m10_redaction_mirror.py
fails CI whenever the committed copy differs from what this script generates from the current sources.

Usage:
    python3 scripts/mirror_redaction.py            # writes evals/harness/redaction_mirror.py
    python3 scripts/mirror_redaction.py --check    # compares only; writes nothing

What is copied. Top-level statements selected by the names they define (never by line numbers):
SETTINGS_NAMES from src/servicekit/settings.py and REDACTION_NAMES from src/servicekit/redaction.py, each copied
with ast.get_source_segment, in source order. Between two statements that follow each other in the source, the
source text between them (comments, blank lines) is copied too; elsewhere the copy keeps the comment lines just
above a statement and separates statements as the formatter does. The process registry, the log hooks, the
exception hooks and RedactedResponses of redaction.py are left out: the harness does not use them. The import
block is rebuilt from the sources' own standard-library imports, keeping only the names the copy uses.

Refusals (MirrorError, exit status 2). The copy is refused when:
- a selected name is missing, defined twice, or defined by a statement that binds anything else;
- a copied statement holds a relative import, or an import of a module outside the standard library;
- a copied statement uses a module-level name of its source that is not selected (a new helper or constant), a
  name bound by a source import outside the standard library, or a name it cannot resolve at all;
- a copied statement of redaction.py uses a name bound by a relative import other than `from .settings import`
  of a selected settings name: Secret is placed only by copying it from settings.py;
- a selected name is not needed by the closure of ROOTS (Redactor): the copy holds exactly what Redactor needs.

Output. A module docstring that says the file is generated and names both source paths with the SHA-256 of their
LF-normalized text, `from __future__ import annotations`, the import block and the copied statements; LF line
endings and one final newline. The copied code is the services' own, so it passes ruff and strict mypy as the
sources do; the generated text is kept stable under `ruff format --check` (the tests and CI check that).

Exit status: 0 when the file was written or (with --check) equals the generated text, 1 when --check finds a
difference or a missing file, 2 when a source cannot be read or the copy is refused.

Standard library only; nothing under src/ is imported (the sources are read as text and parsed).

Known limits: names are resolved without types, so an attribute of a copied name is not followed (a selected
statement that reaches a helper only through getattr would be missed, and the behaviour test would then fail);
an annotation written as a string is parsed and resolved like any other annotation.
"""

from __future__ import annotations

import argparse
import ast
import builtins
import hashlib
import symtable
import sys
import textwrap
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

ASSIGNMENT = Path(__file__).resolve().parent.parent
SETTINGS_PATH = "src/servicekit/settings.py"
REDACTION_PATH = "src/servicekit/redaction.py"
OUTPUT_PATH = "evals/harness/redaction_mirror.py"
COMMAND = "python3 scripts/mirror_redaction.py"
SETTINGS_NAMES = ("REDACTED", "Secret")
REDACTION_NAMES = (
    "SECRET_MARK",
    "MIN_REGISTERED_LENGTH",
    "RULE_REGISTERED_SECRET",
    "RULE_CREDENTIAL_SHAPE",
    "RULE_BANK_NUMBER",
    "RULE_CREDENTIAL_KEY",
    "RULE_BANK_KEY",
    "_CREDENTIAL_SHAPES",
    "_URL_PASSWORD",
    "_IBAN",
    "_DIGIT_RUN",
    "_GROUPED_DIGITS",
    "_SECRET_KEYS",
    "_SECRET_ENDINGS",
    "_BANK_KEYS",
    "mask_bank_number",
    "_key_kind",
    "_mask_grouped",
    "Redactor",
)
ROOTS = ("Redactor",)
# The relative module from which redaction.py imports the settings names (`from .settings import Secret`).
SETTINGS_MODULE = "settings"
BUILTIN_NAMES = frozenset(dir(builtins))
LINE_LENGTH = 120


class MirrorError(Exception):
    """The sources cannot be copied as they stand: the reason names the statement or name."""


@dataclass(frozen=True)
class Statement:
    """One selected top-level statement of a source file."""

    name: str
    index: int  # its position in the module body
    first: int  # first line (decorators included), 1-based
    last: int  # last line, 1-based
    text: str  # the copied lines, without the final newline
    defines_scope: bool  # a def or class: the formatter puts two blank lines around it
    uses: frozenset[str]  # every free name it reads (module names, imports, builtins)


@dataclass(frozen=True)
class Source:
    """A parsed source file with its selected statements and its import bindings."""

    path: str
    digest: str
    lines: list[str]
    statements: list[Statement]
    module_names: frozenset[str]  # every name a top-level statement binds, imports excepted
    imports: dict[str, ast.Import | ast.ImportFrom]  # bound name -> the top-level import that binds it


def normalized_text(root: Path, relative: str) -> str:
    """The file's text with CRLF and CR line endings turned into LF."""
    try:
        raw = (root / relative).read_bytes()
    except OSError as error:
        raise MirrorError(f"{relative}: cannot be read ({error.strerror})") from error
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise MirrorError(f"{relative}: not UTF-8") from error
    return text.replace("\r\n", "\n").replace("\r", "\n")


def bound_names(node: ast.stmt) -> list[str]:
    """The names a top-level statement binds in the module namespace."""
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        return [node.name]
    if isinstance(node, ast.Assign):
        return [name.id for target in node.targets for name in ast.walk(target) if isinstance(name, ast.Name)]
    if isinstance(node, ast.AnnAssign | ast.AugAssign):
        return [name.id for name in ast.walk(node.target) if isinstance(name, ast.Name)]
    if isinstance(node, ast.Import | ast.ImportFrom):
        return [alias.asname or alias.name.split(".")[0] for alias in node.names]
    return [
        name.id for name in ast.walk(node) if isinstance(name, ast.Name) and isinstance(name.ctx, ast.Store | ast.Del)
    ]


def annotation_names(node: ast.AST) -> set[str]:
    """The names read by every annotation in the node, strings parsed as expressions."""
    found: set[str] = set()
    annotations: list[ast.expr] = []
    for item in ast.walk(node):
        if isinstance(item, ast.arg) and item.annotation is not None:
            annotations.append(item.annotation)
        elif isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef) and item.returns is not None:
            annotations.append(item.returns)
        elif isinstance(item, ast.AnnAssign):
            annotations.append(item.annotation)
    while annotations:
        annotation = annotations.pop()
        for part in ast.walk(annotation):
            if isinstance(part, ast.Name):
                found.add(part.id)
            elif isinstance(part, ast.Constant) and isinstance(part.value, str):
                try:
                    annotations.append(ast.parse(part.value, mode="eval").body)
                except SyntaxError as error:
                    raise MirrorError(f"an annotation string cannot be parsed: {part.value!r}") from error
    return found


def scope_names(table: symtable.SymbolTable) -> set[str]:
    """The names that a function or class scope and its nested scopes read from the module namespace."""
    found = {symbol.get_name() for symbol in table.get_symbols() if symbol.is_global() and symbol.is_referenced()}
    for child in table.get_children():
        found |= scope_names(child)
    return found


def expression_names(node: ast.stmt) -> set[str]:
    """The names a top-level assignment reads, less the names its lambdas and comprehensions bind."""
    loads = {item.id for item in ast.walk(node) if isinstance(item, ast.Name) and isinstance(item.ctx, ast.Load)}
    local: set[str] = set()
    for item in ast.walk(node):
        if isinstance(item, ast.Lambda):
            local |= {argument.arg for argument in ast.walk(item.args) if isinstance(argument, ast.arg)}
        elif isinstance(item, ast.comprehension):
            local |= {name.id for name in ast.walk(item.target) if isinstance(name, ast.Name)}
        elif isinstance(item, ast.NamedExpr):
            local.add(item.target.id)
    return loads - local


def check_imports_inside(path: str, name: str, node: ast.stmt) -> None:
    """Refuses a relative or non-standard-library import inside a copied statement."""
    for item in ast.walk(node):
        if isinstance(item, ast.ImportFrom) and item.level > 0:
            raise MirrorError(f"{path}: {name} holds a relative import (line {item.lineno})")
        modules: list[str] = []
        if isinstance(item, ast.ImportFrom) and item.module is not None:
            modules = [item.module]
        elif isinstance(item, ast.Import):
            modules = [alias.name for alias in item.names]
        for module in modules:
            if module.split(".")[0] not in sys.stdlib_module_names:
                raise MirrorError(f"{path}: {name} imports {module}, which is not in the standard library")


def parse_source(root: Path, path: str, names: Sequence[str]) -> Source:
    text = normalized_text(root, path)
    try:
        tree = ast.parse(text, filename=path)
        table = symtable.symtable(text, path, "exec")
    except SyntaxError as error:
        raise MirrorError(f"{path}: cannot be parsed ({error.msg}, line {error.lineno})") from error
    lines = text.split("\n")
    scopes = {child.get_name(): child for child in table.get_children()}
    imports: dict[str, ast.Import | ast.ImportFrom] = {}
    module_names: set[str] = set()
    found: dict[str, Statement] = {}
    for index, node in enumerate(tree.body):
        binds = bound_names(node)
        if isinstance(node, ast.Import | ast.ImportFrom):
            for name in binds:
                imports[name] = node
            continue
        module_names.update(binds)
        selected = [name for name in binds if name in names]
        if not selected:
            continue
        if len(set(binds)) != 1:
            raise MirrorError(f"{path}: the statement at line {node.lineno} binds {sorted(set(binds))}, not one name")
        name = selected[0]
        if name in found:
            raise MirrorError(f"{path}: {name} is defined twice (lines {found[name].first} and {node.lineno})")
        check_imports_inside(path, name, node)
        segment = ast.get_source_segment(text, node)
        if segment is None or node.end_lineno is None:
            raise MirrorError(f"{path}: no source position for {name}")
        decorators = getattr(node, "decorator_list", [])
        first = min([node.lineno, *(decorator.lineno for decorator in decorators)])
        copied = "\n".join(lines[first - 1 : node.end_lineno])
        tail = lines[node.end_lineno - 1][node.end_col_offset :].strip()
        if node.col_offset != 0 or not copied.endswith(segment) or (tail and not tail.startswith("#")):
            raise MirrorError(f"{path}: {name} does not fill its own lines (line {node.lineno})")
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            uses = scope_names(scopes[name]) | annotation_names(node)
            uses |= {item.id for decorator in decorators for item in ast.walk(decorator) if isinstance(item, ast.Name)}
            for base in getattr(node, "bases", []):
                uses |= {item.id for item in ast.walk(base) if isinstance(item, ast.Name)}
        else:
            uses = expression_names(node) | annotation_names(node)
        found[name] = Statement(
            name=name,
            index=index,
            first=first,
            last=node.end_lineno,
            text=copied,
            defines_scope=isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef),
            uses=frozenset(uses - {name}),
        )
    missing = [name for name in names if name not in found]
    if missing:
        raise MirrorError(f"{path}: no top-level definition of {missing}")
    statements = sorted(found.values(), key=lambda statement: statement.index)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return Source(path, digest, lines, statements, frozenset(module_names), imports)


def is_standard_import(node: ast.Import | ast.ImportFrom) -> bool:
    if isinstance(node, ast.ImportFrom):
        return node.level == 0 and node.module is not None and node.module.split(".")[0] in sys.stdlib_module_names
    return all(alias.name.split(".")[0] in sys.stdlib_module_names for alias in node.names)


def resolve(settings: Source, redaction: Source) -> tuple[dict[str, set[str]], set[tuple[str, str]]]:
    """Each copied name's dependencies among the copied names, and the (module, name) imports the copy needs.

    Raises MirrorError on any name that is neither copied, a builtin, nor bound by a standard-library import of
    its source, and on any use of a settings name that does not come through `from .settings import`."""
    copied = {statement.name for source in (settings, redaction) for statement in source.statements}
    graph: dict[str, set[str]] = {}
    needed: set[tuple[str, str]] = set()
    for source in (settings, redaction):
        own = {statement.name for statement in source.statements}
        for statement in source.statements:
            edges: set[str] = set()
            for name in sorted(statement.uses):
                if name in own:
                    edges.add(name)
                elif name in source.module_names:
                    raise MirrorError(
                        f"{source.path}: {statement.name} uses {name}, a module name outside the copied set"
                    )
                elif name in source.imports:
                    node = source.imports[name]
                    if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module == SETTINGS_MODULE:
                        if source is not redaction or name not in SETTINGS_NAMES:
                            raise MirrorError(f"{source.path}: {statement.name} uses {name}, which cannot be placed")
                        edges.add(name)
                    elif isinstance(node, ast.ImportFrom) and node.level > 0:
                        raise MirrorError(
                            f"{source.path}: {statement.name} uses {name}, bound by a relative import that cannot "
                            "be placed"
                        )
                    elif not is_standard_import(node):
                        raise MirrorError(
                            f"{source.path}: {statement.name} uses {name}, imported from outside the standard library"
                        )
                    else:
                        needed.add((import_module(node, name), name))
                elif name in BUILTIN_NAMES:
                    continue
                else:
                    raise MirrorError(f"{source.path}: {statement.name} uses {name}, which cannot be resolved")
            graph[statement.name] = edges
    reached: set[str] = set()
    pending = list(ROOTS)
    while pending:
        name = pending.pop()
        if name in reached:
            continue
        reached.add(name)
        pending.extend(graph[name])
    unused = sorted(copied - reached)
    if unused:
        raise MirrorError(f"selected names that {', '.join(ROOTS)} does not need: {unused}")
    return graph, needed


def import_module(node: ast.Import | ast.ImportFrom, name: str) -> str:
    """The import a bound name needs: '' for `import name`, else the module of `from module import name`."""
    if isinstance(node, ast.Import):
        for alias in node.names:
            if (alias.asname or alias.name) == name and alias.asname is None and "." not in alias.name:
                return ""
        raise MirrorError(f"{name}: only a plain `import module` can be copied")
    for alias in node.names:
        if (alias.asname or alias.name) == name and alias.asname is None:
            return node.module or ""
    raise MirrorError(f"{name}: an import with `as` cannot be copied")


def type_order(name: str) -> tuple[int, str]:
    """The isort order of names in one import: constants, then classes, then the rest."""
    if name.isupper():
        return (0, name)
    if name[:1].isupper():
        return (1, name)
    return (2, name)


def import_block(needed: Iterable[tuple[str, str]]) -> list[str]:
    plain = sorted(name for module, name in needed if not module)
    grouped: dict[str, list[str]] = {}
    for module, name in needed:
        if module:
            grouped.setdefault(module, []).append(name)
    lines = [f"import {name}" for name in plain]
    for module in sorted(grouped):
        names = ", ".join(sorted(set(grouped[module]), key=type_order))
        lines.append(f"from {module} import {names}")
    for line in lines:
        if len(line) > LINE_LENGTH:
            raise MirrorError(f"an import line is longer than {LINE_LENGTH} characters: {line}")
    return lines


def leading_comments(source: Source, statement: Statement) -> list[str]:
    """The comment lines directly above a statement (no blank line between)."""
    found: list[str] = []
    number = statement.first - 1
    while number >= 1 and source.lines[number - 1].lstrip().startswith("#"):
        found.insert(0, source.lines[number - 1])
        number -= 1
    return found


def body(sources: Sequence[Source]) -> list[str]:
    """The copied statements of every source, in order, with the text between them."""
    lines: list[str] = []
    previous: tuple[Source, Statement] | None = None
    for source in sources:
        for statement in source.statements:
            if previous is not None and previous[0] is source and previous[1].index + 1 == statement.index:
                lines.extend(source.lines[previous[1].last : statement.first - 1])
            elif previous is not None:
                blank = 2 if previous[1].defines_scope or statement.defines_scope else 1
                lines.extend([""] * blank)
                lines.extend(leading_comments(source, statement))
            else:
                lines.extend(leading_comments(source, statement))
            lines.extend(statement.text.split("\n"))
            previous = (source, statement)
    return lines


def header(settings: Source, redaction: Source) -> list[str]:
    def names(source: Source) -> list[str]:
        listed = ", ".join(statement.name for statement in source.statements)
        return textwrap.wrap(listed, width=LINE_LENGTH - 4, initial_indent="  ", subsequent_indent="  ")

    return [
        '"""A generated copy of the services\' Redactor core, for the harness\'s result files. Do not edit this file.',
        "",
        f"Generated by scripts/mirror_redaction.py; regenerate with `{COMMAND}`. Check T-SAFE-06: the",
        "harness's result writer (evals/harness/results.py) redacts with this code. Check T-FEAT-04: the harness",
        "imports no src/ module, so it runs this copy instead of the cited source. tests/test_m10_redaction_mirror.py",
        "fails CI when this file differs from the generator's output on the current sources.",
        "",
        "Copied byte for byte (SHA-256 of each source's LF-normalized text):",
        f"- {settings.path}",
        f"  sha256 {settings.digest}",
        *names(settings),
        f"- {redaction.path}",
        f"  sha256 {redaction.digest}",
        *names(redaction),
        '"""',
    ]


def render(root: Path) -> str:
    """The text of the mirror generated from the sources below the root."""
    settings = parse_source(root, SETTINGS_PATH, SETTINGS_NAMES)
    redaction = parse_source(root, REDACTION_PATH, REDACTION_NAMES)
    _, needed = resolve(settings, redaction)
    statements = [statement for source in (settings, redaction) for statement in source.statements]
    imports = import_block(needed)
    gap = 2 if statements[0].defines_scope else 1
    lines = [
        *header(settings, redaction),
        "",
        "from __future__ import annotations",
        *([""] if imports else []),
        *imports,
        *([""] * gap),
        *body([settings, redaction]),
    ]
    text = "\n".join(lines).rstrip("\n") + "\n"
    if not text.isascii():
        raise MirrorError("the generated text is not ASCII")
    return text


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate or check evals/harness/redaction_mirror.py.")
    parser.add_argument("--check", action="store_true", help="compare only; exit 1 on any difference")
    parser.add_argument("--root", type=Path, default=ASSIGNMENT, help="the assignment directory (default: this one)")
    arguments = parser.parse_args(argv)
    root: Path = arguments.root
    try:
        text = render(root)
    except MirrorError as error:
        print(f"mirror_redaction: refused: {error}", file=sys.stderr)
        return 2
    output = root / OUTPUT_PATH
    if arguments.check:
        try:
            current = output.read_bytes()
        except OSError:
            print(f"mirror_redaction: {OUTPUT_PATH} is missing; run `{COMMAND}`", file=sys.stderr)
            return 1
        if current != text.encode("ascii"):
            print(f"mirror_redaction: {OUTPUT_PATH} differs from the generated text; run `{COMMAND}`", file=sys.stderr)
            return 1
        print(f"mirror_redaction: {OUTPUT_PATH} is current")
        return 0
    output.write_bytes(text.encode("ascii"))
    print(f"mirror_redaction: wrote {OUTPUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
