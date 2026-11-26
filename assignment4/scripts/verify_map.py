#!/usr/bin/env python3
"""Verify the Capability-to-Code Map in the README of Assignment 4 (check T-GATE-70; T-SRC-15 runs it in M12).

Standard library only. The script reads files and never imports or runs them.

The map. The map is the first Markdown table under the heading "Capability-to-Code Map" (an ATX or setext heading;
letter case and runs of spaces do not count) and before the next heading; headings and tables inside fenced code
blocks do not count. Every table line starts with a pipe; a backslash before a pipe keeps it inside its cell. The
table needs the columns "Source File(s) & Line Numbers" and "Key Class / Function" of the instructor's sample, and
every data row has as many cells as the header.

A source cell holds one or more citations separated by commas outside parentheses. A citation is a relative path,
optionally followed by a space and a line range in the sample form "(Lstart-Lend)", as in
"src/memory/store.py (L45-L92)"; the path, or the whole citation, may stand in backticks. A path uses forward
slashes and the characters letters, digits and ._@+- only; an empty path, an absolute path, an empty or "." part and
a ".." part are malformed. A key cell names one class or function: Name, Name() or a dotted Class.method, optionally
in backticks.

What it checks, per row. Every cited path names a regular file relative to the README's directory, with the same
letter case, and does not escape that directory through a symbolic link. A range has 1 <= start <= end <= the
file's line count. A cited Python file (.py) carries a range; other files (YAML, Dockerfile, JSON and the like) are
checked for existence, and for their range when they carry one. The key symbol is defined by a def, async def or
class statement, found with ast, in a ranged Python citation of the same row, and the line of that def or class
keyword (decorators come before it) lies inside that citation's range; for Class.method the def is a member of the
class. A name that only appears in a comment, a string, a call or an assignment is not a definition. The symbol is
looked up only when every citation of its row passes, because a broken citation could hide its definition.

Reason codes, stable for tests and reports: readme-unreadable, map-missing, map-duplicate, malformed-table and
malformed-row for the map as a whole; malformed-citation, missing-file, not-a-file, path-escapes, unreadable-file,
start-after-end, end-beyond-file and range-missing for a citation; malformed-symbol, no-code-citation,
unparsable-source, symbol-outside-range and symbol-not-defined for the key symbol. verify() returns the problems of a
README path, and read_map() and parse_citations() parse map text without touching files.

Exit status: 0 when every row passes; 1 when a problem is found, with one line per problem on standard output that
names the row (counted from 1 below the delimiter row, or "map" for the table as a whole), the README line, the
reason code and a detail; 2 when the arguments are wrong.

Usage: python3 scripts/verify_map.py [README]   (default: README.md of the assignment directory)
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

ASSIGNMENT = Path(__file__).resolve().parent.parent
MAP_HEADING = "Capability-to-Code Map"
SOURCE_COLUMN = "Source File(s) & Line Numbers"
SYMBOL_COLUMN = "Key Class / Function"

# Reason codes. Tests and reports rely on these strings; never rename one.
READ_ERROR = "readme-unreadable"
MAP_MISSING = "map-missing"
MAP_DUPLICATE = "map-duplicate"
MALFORMED_TABLE = "malformed-table"
MALFORMED_ROW = "malformed-row"
MALFORMED_CITATION = "malformed-citation"
MISSING_FILE = "missing-file"
NOT_A_FILE = "not-a-file"
PATH_ESCAPES = "path-escapes"
UNREADABLE_FILE = "unreadable-file"
START_AFTER_END = "start-after-end"
END_BEYOND_FILE = "end-beyond-file"
RANGE_MISSING = "range-missing"
MALFORMED_SYMBOL = "malformed-symbol"
NO_CODE_CITATION = "no-code-citation"
UNPARSABLE_SOURCE = "unparsable-source"
SYMBOL_OUTSIDE_RANGE = "symbol-outside-range"
SYMBOL_NOT_DEFINED = "symbol-not-defined"
REASONS = (
    READ_ERROR,
    MAP_MISSING,
    MAP_DUPLICATE,
    MALFORMED_TABLE,
    MALFORMED_ROW,
    MALFORMED_CITATION,
    MISSING_FILE,
    NOT_A_FILE,
    PATH_ESCAPES,
    UNREADABLE_FILE,
    START_AFTER_END,
    END_BEYOND_FILE,
    RANGE_MISSING,
    MALFORMED_SYMBOL,
    NO_CODE_CITATION,
    UNPARSABLE_SOURCE,
    SYMBOL_OUTSIDE_RANGE,
    SYMBOL_NOT_DEFINED,
)

ATX_HEADING = re.compile(r" {0,3}#{1,6}(?:[ \t]+(.*))?", re.ASCII)
ATX_CLOSING = re.compile(r"(?:^|[ \t]+)#+[ \t]*$", re.ASCII)
SETEXT_UNDERLINE = re.compile(r" {0,3}(?:=+|-+)[ \t]*", re.ASCII)
FENCE = re.compile(r" {0,3}(`{3,}|~{3,})", re.ASCII)
TABLE_LINE = re.compile(r" {0,3}\|", re.ASCII)
DELIMITER_CELL = re.compile(r":?-+:?", re.ASCII)
CITATION = re.compile(r"(?P<path>[^\s()]+)(?:[ \t]+\((?P<range>[^()]*)\))?", re.ASCII)
LINE_RANGE = re.compile(r"L(?P<start>[0-9]+)-L(?P<end>[0-9]+)", re.ASCII)
PATH_PART = re.compile(r"[A-Za-z0-9_.@+-]+", re.ASCII)
NAME = r"[A-Za-z_][A-Za-z0-9_]*"
SYMBOL = re.compile(rf"{NAME}(?:\.{NAME})*", re.ASCII)
CITATION_FORM = "expected 'path' or 'path (Lstart-Lend)', as in 'src/memory/store.py (L45-L92)'"
SYMBOL_FORM = "a class or function name such as Name, Name() or Class.method"
DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
Definition = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef


class CitationError(ValueError):
    """A citation that does not have the sample form; the message says why."""


@dataclass(frozen=True)
class Citation:
    """One cited path, relative to the README's directory, with its line range when the citation has one."""

    path: str
    start: int | None = None
    end: int | None = None

    def __str__(self) -> str:
        return self.path if self.start is None else f"{self.path} (L{self.start}-L{self.end})"

    @property
    def is_python(self) -> bool:
        return self.path.lower().endswith(".py")


@dataclass(frozen=True)
class Problem:
    """One reason why the map is false. row counts data rows from 1; 0 stands for the map as a whole."""

    row: int
    line: int
    code: str
    detail: str

    def __str__(self) -> str:
        where = f"row {self.row}" if self.row else "map"
        if self.line:
            where = f"{where}, line {self.line}"
        return f"{where}: {self.code}: {self.detail}"


@dataclass(frozen=True)
class Row:
    """One data row of the map: its number, its README line, its well-formed citations and its key cell."""

    number: int
    line: int
    citations: tuple[Citation, ...]
    symbol: str
    problems: tuple[Problem, ...]


@dataclass(frozen=True)
class MapTable:
    """The rows of the map and the problems of the table as a whole."""

    rows: tuple[Row, ...]
    problems: tuple[Problem, ...]


def unwrap_backticks(text: str) -> str:
    """The text without one pair of backticks around all of it."""
    if len(text) >= 2 and text.startswith("`") and text.endswith("`") and text.count("`") == 2:
        return text[1:-1].strip()
    return text


def check_relative_path(path: str) -> None:
    """Raise CitationError unless the path is a normalized relative POSIX path that stays inside its base."""
    if not path:
        raise CitationError("an empty path")
    if path.startswith(("/", "\\")) or re.match(r"[A-Za-z]:", path):
        raise CitationError(f"{path!r} is an absolute path; cite it relative to the README's directory")
    if "\\" in path:
        raise CitationError(f"{path!r} uses a backslash; separate the parts with forward slashes")
    parts = path.split("/")
    if ".." in parts:
        raise CitationError(f"{path!r} escapes the README's directory through '..'")
    if any(part in ("", ".") for part in parts):
        raise CitationError(f"{path!r} is not a normalized relative path (an empty or '.' part)")
    for part in parts:
        if not PATH_PART.fullmatch(part):
            raise CitationError(f"{path!r} has a character outside letters, digits and ._@+-")


def parse_citation(text: str) -> Citation:
    """One citation of a source cell; raises CitationError when it does not have the sample form."""
    stripped = unwrap_backticks(text.strip())
    if not stripped:
        raise CitationError("an empty citation: a path is missing")
    match = CITATION.fullmatch(stripped)
    if match is None:
        raise CitationError(f"{stripped!r}: {CITATION_FORM}")
    path = unwrap_backticks(match.group("path"))
    check_relative_path(path)
    written = match.group("range")
    if written is None:
        return Citation(path)
    found = LINE_RANGE.fullmatch(written)
    if found is None:
        raise CitationError(f"{stripped!r}: the range {written!r} is not of the form Lstart-Lend")
    start, end = int(found.group("start")), int(found.group("end"))
    if start < 1 or end < 1:
        raise CitationError(f"{stripped!r}: line numbers start at L1")
    return Citation(path, start, end)


def split_citations(cell: str) -> list[str]:
    """The citations of a source cell: its pieces between commas outside parentheses."""
    pieces: list[str] = []
    current: list[str] = []
    depth = 0
    for character in cell:
        if character == "(":
            depth += 1
        elif character == ")":
            depth = max(depth - 1, 0)
        if character == "," and depth == 0:
            pieces.append("".join(current))
            current = []
        else:
            current.append(character)
    pieces.append("".join(current))
    return [piece.strip() for piece in pieces]


def parse_citations(cell: str) -> tuple[list[Citation], list[str]]:
    """The well-formed citations of a source cell, and a message for each malformed one."""
    citations: list[Citation] = []
    errors: list[str] = []
    for piece in split_citations(cell):
        try:
            citations.append(parse_citation(piece))
        except CitationError as error:
            errors.append(str(error))
    return citations, errors


def parse_symbol(cell: str) -> str | None:
    """The dotted name of a key cell without backticks and a trailing (), or None when it names no symbol."""
    text = unwrap_backticks(cell.strip()).removesuffix("()")
    return text if SYMBOL.fullmatch(text) else None


def split_cells(line: str) -> list[str]:
    """The stripped cells of a table line; a backslash before a pipe keeps the pipe inside its cell."""
    text = line.strip()
    cells: list[str] = []
    current: list[str] = []
    index = 0
    closed = False
    while index < len(text):
        character = text[index]
        if character == "\\" and text[index + 1 : index + 2] == "|":
            current.append("|")
            index += 2
            closed = False
            continue
        if character == "|":
            cells.append("".join(current))
            current = []
            closed = index == len(text) - 1
        else:
            current.append(character)
        index += 1
    cells.append("".join(current))
    if text.startswith("|"):
        cells = cells[1:]
    if closed:
        cells = cells[:-1]
    return [cell.strip() for cell in cells]


def normalized(text: str) -> str:
    return " ".join(text.split()).casefold()


def outside_fences(lines: Sequence[str]) -> list[bool]:
    """For each line, True when it is neither a fence line nor inside a fenced code block."""
    flags: list[bool] = []
    fence: str | None = None
    for line in lines:
        match = FENCE.match(line)
        if fence is None:
            fence = match.group(1) if match is not None else None
            flags.append(fence is None)
            continue
        flags.append(False)
        if match is None or line[match.end() :].strip():
            continue
        if match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence):
            fence = None
    return flags


def headings(lines: Sequence[str], flags: Sequence[bool]) -> Iterator[tuple[int, int, str]]:
    """Each heading as the index of its first line, the index of the line after it, and its text."""
    for index, line in enumerate(lines):
        if not flags[index]:
            continue
        match = ATX_HEADING.fullmatch(line)
        if match is not None:
            yield index, index + 1, ATX_CLOSING.sub("", match.group(1) or "").strip()
            continue
        following = index + 1
        if (
            following < len(lines)
            and flags[following]
            and line.strip()
            and not TABLE_LINE.match(line)
            and not line.startswith(("    ", "\t"))
            and SETEXT_UNDERLINE.fullmatch(lines[following])
        ):
            yield index, following + 1, line.strip()


def read_map(text: str) -> MapTable:
    """The map table of README text: its rows and the problems of the table as a whole."""
    lines = text.splitlines()
    flags = outside_fences(lines)
    found = list(headings(lines, flags))
    maps = [(first, after) for first, after, title in found if normalized(title) == normalized(MAP_HEADING)]
    if not maps:
        return MapTable((), (Problem(0, 0, MAP_MISSING, f"no heading reads {MAP_HEADING!r}"),))
    problems = [
        Problem(0, first + 1, MAP_DUPLICATE, f"a second heading reads {MAP_HEADING!r}; only the first counts")
        for first, _ in maps[1:]
    ]
    heading_line, start = maps[0]
    later = [first for first, _, _ in found if first >= start]
    stop = later[0] if later else len(lines)
    table_start = next((index for index in range(start, stop) if flags[index] and TABLE_LINE.match(lines[index])), None)
    if table_start is None:
        detail = f"the heading on line {heading_line + 1} has no table before the next heading"
        return MapTable((), (*problems, Problem(0, heading_line + 1, MAP_MISSING, detail)))
    table_end = table_start
    while table_end < len(lines) and flags[table_end] and TABLE_LINE.match(lines[table_end]):
        table_end += 1
    header = split_cells(lines[table_start])
    delimiter = split_cells(lines[table_start + 1]) if table_start + 1 < table_end else []
    if len(delimiter) != len(header) or not all(DELIMITER_CELL.fullmatch(cell) for cell in delimiter):
        detail = "the header line is not followed by a delimiter row with one cell per column, such as | --- |"
        return MapTable((), (*problems, Problem(0, table_start + 1, MALFORMED_TABLE, detail)))
    names = [normalized(cell) for cell in header]
    missing = [column for column in (SOURCE_COLUMN, SYMBOL_COLUMN) if normalized(column) not in names]
    if missing:
        detail = "the table has no column " + " and no column ".join(repr(column) for column in missing)
        return MapTable((), (*problems, Problem(0, table_start + 1, MALFORMED_TABLE, detail)))
    source, symbol = names.index(normalized(SOURCE_COLUMN)), names.index(normalized(SYMBOL_COLUMN))
    rows: list[Row] = []
    for number, index in enumerate(range(table_start + 2, table_end), start=1):
        cells = split_cells(lines[index])
        if len(cells) != len(header):
            detail = f"the row has {len(cells)} cells and the header has {len(header)}"
            problems.append(Problem(number, index + 1, MALFORMED_ROW, detail))
            continue
        citations, errors = parse_citations(cells[source])
        row_problems = tuple(Problem(number, index + 1, MALFORMED_CITATION, error) for error in errors)
        rows.append(Row(number, index + 1, tuple(citations), cells[symbol], row_problems))
    if not rows and not problems:
        problems.append(Problem(0, table_start + 1, MAP_MISSING, "the table has no data row"))
    return MapTable(tuple(rows), tuple(problems))


def exact_path(base: Path, parts: Sequence[str]) -> Path | None:
    """The path below base whose every part exists with exactly this letter case, or None."""
    current = base
    for part in parts:
        try:
            names = {entry.name for entry in current.iterdir()}
        except OSError:
            return None
        if part not in names:
            return None
        current = current / part
    return current


def line_count(data: bytes) -> int:
    """The number of lines as Python's tokenizer and ast count them: a final line without a newline counts."""
    return len(data.splitlines())


def check_citation(citation: Citation, base: Path) -> tuple[Path | None, list[tuple[str, str]]]:
    """The file a citation names when it passes, or None with the reasons why it does not."""
    target = exact_path(base, citation.path.split("/"))
    if target is None:
        return None, [(MISSING_FILE, f"{citation.path} does not exist (letter case counts)")]
    try:
        resolved = target.resolve(strict=True)
    except (OSError, RuntimeError):
        return None, [(MISSING_FILE, f"{citation.path} cannot be resolved to a file")]
    if not resolved.is_relative_to(base):
        return None, [(PATH_ESCAPES, f"{citation.path} leads outside the README's directory")]
    if not resolved.is_file():
        return None, [(NOT_A_FILE, f"{citation.path} is not a regular file")]
    if citation.start is None or citation.end is None:
        if citation.is_python:
            return None, [(RANGE_MISSING, f"{citation.path} is source code; cite it as 'path (Lstart-Lend)'")]
        return resolved, []
    if citation.start > citation.end:
        return None, [(START_AFTER_END, f"{citation}: the range starts after it ends")]
    try:
        count = line_count(resolved.read_bytes())
    except OSError as error:
        return None, [(UNREADABLE_FILE, f"{citation.path} cannot be read: {error.__class__.__name__}")]
    if citation.end > count:
        return None, [(END_BEYOND_FILE, f"{citation}: the file has {count} lines")]
    return resolved, []


def members(body: Sequence[ast.stmt]) -> Iterator[ast.stmt]:
    """The statements of a class body, with those of its if, try and with blocks in their place."""
    for statement in body:
        if isinstance(statement, ast.If):
            yield from members(statement.body)
            yield from members(statement.orelse)
        elif isinstance(statement, (ast.Try, ast.TryStar)):
            yield from members(statement.body)
            for handler in statement.handlers:
                yield from members(handler.body)
            yield from members(statement.orelse)
            yield from members(statement.finalbody)
        elif isinstance(statement, (ast.With, ast.AsyncWith)):
            yield from members(statement.body)
        else:
            yield statement


def descend(node: Definition, rest: Sequence[str]) -> list[int]:
    """The keyword lines of the definitions that the rest of a dotted name reaches from node."""
    if not rest:
        return [node.lineno]
    if not isinstance(node, ast.ClassDef):
        return []
    lines: list[int] = []
    for statement in members(node.body):
        if isinstance(statement, DEFINITIONS) and statement.name == rest[0]:
            lines.extend(descend(statement, rest[1:]))
    return lines


def definition_lines(module: ast.Module, symbol: str) -> list[int]:
    """The line of the def or class keyword of every statement in the module that defines the dotted symbol."""
    first, *rest = symbol.split(".")
    lines: list[int] = []
    for node in ast.walk(module):
        if isinstance(node, DEFINITIONS) and node.name == first:
            lines.extend(descend(node, rest))
    return sorted(lines)


def named_in_range(data: bytes, citation: Citation, name: str) -> bool:
    """True when the name appears as a word on a line of the citation's range."""
    if citation.start is None or citation.end is None:
        return False
    word = re.compile(rf"\b{re.escape(name)}\b")
    lines = data.splitlines()[citation.start - 1 : citation.end]
    return any(word.search(line.decode("utf-8", errors="replace")) for line in lines)


def check_symbol(row: Row, symbol: str, code: Sequence[tuple[Citation, Path]]) -> list[Problem]:
    """The problems of a row's key symbol against the row's ranged Python citations, which all passed."""
    if not code:
        detail = f"the row cites no Python file with a line range in which {symbol} could be defined"
        return [Problem(row.number, row.line, NO_CODE_CITATION, detail)]
    problems: list[Problem] = []
    outside: set[tuple[str, int]] = set()
    named = False
    for citation, path in code:
        if citation.start is None or citation.end is None:
            continue
        try:
            data = path.read_bytes()
        except OSError as error:
            detail = f"{citation.path} cannot be read: {error.__class__.__name__}"
            problems.append(Problem(row.number, row.line, UNREADABLE_FILE, detail))
            continue
        try:
            module = ast.parse(data, filename=citation.path)
        except (SyntaxError, ValueError, RecursionError) as error:
            detail = f"{citation.path} is not valid Python: {error.__class__.__name__}"
            problems.append(Problem(row.number, row.line, UNPARSABLE_SOURCE, detail))
            continue
        lines = definition_lines(module, symbol)
        if any(citation.start <= line <= citation.end for line in lines):
            return []
        outside.update((citation.path, line) for line in lines)
        named = named or named_in_range(data, citation, symbol.rsplit(".", 1)[-1])
    if problems:
        return problems
    if outside:
        places = ", ".join(f"{path} L{line}" for path, line in sorted(outside))
        detail = f"{symbol} is defined at {places}, outside every cited range of that file"
        return [Problem(row.number, row.line, SYMBOL_OUTSIDE_RANGE, detail)]
    detail = f"no def, async def or class statement in the cited Python files defines {symbol}"
    if named:
        detail += "; a cited range names it only in a comment, a string or another expression"
    return [Problem(row.number, row.line, SYMBOL_NOT_DEFINED, detail)]


def check_row(row: Row, base: Path) -> list[Problem]:
    """The problems of one row: its malformed citations, each failing citation and then its key symbol."""
    problems = list(row.problems)
    symbol = parse_symbol(row.symbol)
    if symbol is None:
        detail = f"{row.symbol!r} is not {SYMBOL_FORM}"
        problems.append(Problem(row.number, row.line, MALFORMED_SYMBOL, detail))
    code: list[tuple[Citation, Path]] = []
    blocked = bool(row.problems) or not row.citations
    for citation in row.citations:
        path, failures = check_citation(citation, base)
        problems.extend(Problem(row.number, row.line, reason, detail) for reason, detail in failures)
        if path is None:
            blocked = True
        elif citation.is_python and citation.start is not None:
            code.append((citation, path))
    if symbol is not None and not blocked:
        problems.extend(check_symbol(row, symbol, code))
    return problems


def check(readme: Path) -> tuple[int, list[Problem]]:
    """The number of map rows of a README file and every problem found in its map."""
    try:
        text = readme.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        return 0, [Problem(0, 0, READ_ERROR, f"{readme.name} cannot be read as UTF-8: {error.__class__.__name__}")]
    table = read_map(text)
    base = readme.resolve().parent
    problems = list(table.problems)
    for row in table.rows:
        problems.extend(check_row(row, base))
    problems.sort(key=lambda problem: (problem.row, problem.line))
    return len(table.rows), problems


def verify(readme: Path) -> list[Problem]:
    """Every problem of the map in a README file; an empty list when every row passes."""
    return check(readme)[1]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Verify the Capability-to-Code Map of a README.")
    parser.add_argument(
        "readme",
        nargs="?",
        type=Path,
        default=ASSIGNMENT / "README.md",
        help="the README to verify (default: README.md of the assignment directory)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    readme: Path = arguments.readme
    rows, problems = check(readme)
    if problems:
        for problem in problems:
            print(problem)
        print(f"{readme.name}: {len(problems)} problem(s) in the {MAP_HEADING}", file=sys.stderr)
        return 1
    print(f"{readme.name}: the {MAP_HEADING} passes: {rows} row(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
