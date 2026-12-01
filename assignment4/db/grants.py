"""Grants generator: every table privilege of the roles, from the schema files' annotations.

Each schema file db/<schema>.sql follows every CREATE TABLE with one grant
block, one comment line per role, for example:

    -- @grant desk_rw: SELECT
    -- @grant gate_rw: SELECT, INSERT, UPDATE (status, decided_at)
    -- @grant vendor_rw: none
    -- @grant eval_ro: SELECT

A line "-- @external <schema>.<table>" followed by a block declares a table
that the file does not create: the checkpoint tables, which the LangGraph
checkpointer's setup() creates in schema checkpoint right after
db/checkpoint.sql runs (db/apply.py, migrate step; ADR 0054, item 3). An
external table takes table-level privileges only, because its columns are not
known here.

This module parses the blocks, enforces the privilege policy below and writes
db/grants.sql, the only source of the table and schema privileges of desk_rw,
gate_rw, vendor_rw and eval_ro (ADR 0041). It serves T-SAFE-01:
tests/test_db_grants.py regenerates the file in memory and requires byte
equality with the committed copy, and db/catalog.py compares the live catalog
with privilege_model(), as T-GATE-35 (M3) and T-SAFE-20 (M10) will again. A
violation of the policy fails generation, so an annotation slip cannot reach a
commit:

- desk_rw holds no INSERT, UPDATE or DELETE on erp.payments,
  approvals.decisions or erp.vendor_bank_accounts (T-SAFE-01, T-GATE-34), nor
  on erp.bank_account_change_records, which only gate moves on (test-set
  specification 3.4.3);
- in schema memory, desk_rw holds exactly SELECT on the three trusted tables
  and INSERT on memory.unverified_claims (T-MEM-07);
- no role holds UPDATE or DELETE on cases.plan_versions, on cases.mismatches
  or on any telemetry table (T-PLAN-14, T-PLAN-08, T-EVAL-06);
- gate_rw holds nothing in schema checkpoint (T-HITL-12), and its only write in
  schema cases is UPDATE (status, decided_at) on cases.approval_requests
  (ADR 0005, gate row);
- vendor_rw holds nothing outside the schemas vendor and telemetry;
- eval_ro holds exactly SELECT on every table except the two user tables,
  cases.clerk_users and approvals.controller_users, where it holds nothing:
  their password hashes are read only by the service that signs its users
  in (ADR 0014; ADR 0041).

A column-level INSERT or UPDATE counts as INSERT or UPDATE everywhere: T-SAFE-01
asks for 0 INSERT or UPDATE grants, and a column grant is a grant.

Standard library only, so the offline checks run where no database driver is
installed. Commands, from assignment4/:

    python3 -m db.grants --write    regenerate db/grants.sql
    python3 -m db.grants --check    exit 1 with a unified diff when db/grants.sql differs
"""

from __future__ import annotations

import argparse
import difflib
import re
import sys
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

DB_DIR: Final = Path(__file__).resolve().parent
GRANTS_FILE: Final = "grants.sql"

# The schema files in the order the migration role applies them: a foreign key
# into a later file is added by that later file. checkpoint references no other
# schema and comes last, because the checkpointer's setup() follows its file.
SCHEMA_ORDER: Final = ("erp", "kb", "cases", "approvals", "memory", "vendor", "telemetry", "checkpoint")
# The schema whose tables the checkpointer's setup() creates (db/checkpoint.sql).
CHECKPOINT_SCHEMA: Final = "checkpoint"

MIGRATION_ROLE: Final = "migrator"
# The roles that every grant block names; the migration role owns every object
# and needs no grant.
ANNOTATED_ROLES: Final = ("desk_rw", "gate_rw", "vendor_rw", "eval_ro")
# Tables that hold password hashes: only the service that signs its users in
# reads them (ADR 0014), so eval_ro holds nothing there.
USER_TABLES: Final = frozenset({"cases.clerk_users", "approvals.controller_users"})
# The database privileges that db/bootstrap.sql grants; PUBLIC holds none.
DATABASE_PRIVILEGES: Final[Mapping[str, tuple[str, ...]]] = {
    MIGRATION_ROLE: ("CONNECT", "CREATE"),
    "desk_rw": ("CONNECT",),
    "gate_rw": ("CONNECT",),
    "vendor_rw": ("CONNECT",),
    "eval_ro": ("CONNECT",),
}

PRIVILEGE_ORDER: Final = ("SELECT", "INSERT", "UPDATE", "DELETE")
WRITES: Final = frozenset({"INSERT", "UPDATE", "DELETE"})

MONEY_TABLES: Final = ("approvals.decisions", "erp.payments", "erp.vendor_bank_accounts")
# Every table on which desk_rw may hold no write: the money tables and the
# bank-detail change records, whose status only gate moves on.
DESK_READ_ONLY_TABLES: Final = (*MONEY_TABLES, "erp.bank_account_change_records")
TRUSTED_MEMORY_TABLES: Final = ("memory.precedents", "memory.preferences", "memory.vendor_facts")
CLAIMS_TABLE: Final = "memory.unverified_claims"
IMMUTABLE_TABLES: Final = ("cases.plan_versions", "cases.mismatches")
APPEND_ONLY_SCHEMAS: Final = ("telemetry",)
GATE_CASE_UPDATE_TABLE: Final = "cases.approval_requests"
GATE_CASE_UPDATE_COLUMNS: Final = frozenset({"status", "decided_at"})
VENDOR_SCHEMAS: Final = ("vendor", "telemetry")

HEADER: Final = """\
-- GENERATED FILE: do not edit it by hand.
--
-- The grants generator writes this file from the grant annotations that
-- follow every CREATE TABLE in the schema files. Regenerate it with
--     python3 -m db.grants --write
-- and compare it with the schema files with
--     python3 -m db.grants --check
--
-- It holds every table and schema privilege of desk_rw, gate_rw, vendor_rw
-- and eval_ro; the bootstrap sets their database privileges. The migration
-- role runs it after the schema files. Each schema starts from REVOKE ALL, so
-- running the file again removes any drift.
"""

# One entry of the privilege model: (role, object, privilege, column). The
# object is "DATABASE" (the database the comparison connects to), "SCHEMA <s>"
# or "TABLE <s>.<t>"; column is None unless the privilege is a column privilege.
type ModelEntry = tuple[str, str, str, str | None]

_IDENTIFIER: Final = r"[a-z_][a-z0-9_]*"
_NAME: Final = re.compile(_IDENTIFIER, re.ASCII)
_CREATE_TABLE: Final = re.compile(rf"(?i:CREATE\s+TABLE)\s+({_IDENTIFIER})\.({_IDENTIFIER})\s*\(", re.ASCII)
_GRANT_PREFIX: Final = "-- @grant "
_GRANT_LINE: Final = re.compile(rf"-- @grant ({_IDENTIFIER}): (\S.*)", re.ASCII)
_EXTERNAL_LINE: Final = re.compile(rf"-- @external ({_IDENTIFIER})\.({_IDENTIFIER})", re.ASCII)
_ANNOTATION_HINT: Final = re.compile(r"\s*--\s*@")
_DOLLAR_TAG: Final = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$")
_PRIVILEGE: Final = re.compile(r"(SELECT|INSERT|UPDATE|DELETE)(?:\s*\(([^()]*)\))?", re.ASCII)
_CONSTRAINT_WORDS: Final = frozenset({"CONSTRAINT", "CHECK", "UNIQUE", "PRIMARY", "FOREIGN", "EXCLUDE", "LIKE"})
_TABLE_MODIFIERS: Final = frozenset({"GLOBAL", "LOCAL", "TEMP", "TEMPORARY", "UNLOGGED"})
# Relations other than plain tables would need a grant block as well; the
# generator refuses them until it supports them.
_OTHER_RELATIONS: Final = frozenset({"FOREIGN", "MATERIALIZED", "RECURSIVE", "SEQUENCE", "VIEW"})


class GrantsError(Exception):
    """A schema file breaks the annotation format or the privilege policy."""


@dataclass(frozen=True)
class Privilege:
    """One privilege of a role on a table; columns is empty for a table-level privilege."""

    kind: str
    columns: tuple[str, ...] = ()

    def sql(self) -> str:
        """The privilege as GRANT writes it, for example UPDATE (decided_at, status)."""
        return f"{self.kind} ({', '.join(self.columns)})" if self.columns else self.kind


@dataclass(frozen=True)
class Table:
    """A table of a schema file with the privileges its grant block gives each role."""

    schema: str
    name: str
    columns: tuple[str, ...] | None  # None for an external table
    grants: Mapping[str, tuple[Privilege, ...]]
    source: str  # file and line of the declaration, for messages

    @property
    def qualified(self) -> str:
        return f"{self.schema}.{self.name}"

    def kinds(self, role: str) -> frozenset[str]:
        """The privilege kinds that role holds here, column-level ones included."""
        return frozenset(privilege.kind for privilege in self.grants[role])


@dataclass(frozen=True)
class _Declaration:
    schema: str
    name: str
    columns: tuple[str, ...] | None
    line: int
    block_line: int


def _blank(chars: list[str], start: int, end: int, fill: str) -> None:
    for index in range(start, end):
        if chars[index] != "\n":
            chars[index] = fill


def _mask(text: str, where: str) -> str:
    """Return the text with comments blanked and the contents of quoted text replaced.

    Offsets and line breaks stay where they are, so after masking every
    parenthesis, comma and semicolon is SQL syntax and line numbers still
    match the file.
    """
    chars = list(text)
    index, size = 0, len(text)
    while index < size:
        char = text[index]
        if text.startswith("--", index):
            end = text.find("\n", index)
            end = size if end < 0 else end
            _blank(chars, index, end, " ")
            index = end
        elif text.startswith("/*", index):
            depth, cursor = 1, index + 2
            while cursor < size and depth:
                if text.startswith("/*", cursor):
                    depth, cursor = depth + 1, cursor + 2
                elif text.startswith("*/", cursor):
                    depth, cursor = depth - 1, cursor + 2
                else:
                    cursor += 1
            if depth:
                raise GrantsError(f"{where}: unterminated block comment")
            _blank(chars, index, cursor, " ")
            index = cursor
        elif char in "'\"":
            cursor = index + 1
            while True:
                close = text.find(char, cursor)
                if close < 0:
                    raise GrantsError(f"{where}: unterminated quoted text")
                if text.startswith(char * 2, close):
                    cursor = close + 2
                    continue
                break
            _blank(chars, index + 1, close, "x")
            index = close + 1
        elif char == "$" and (tag := _DOLLAR_TAG.match(text, index)) is not None:
            close = text.find(tag.group(0), tag.end())
            if close < 0:
                raise GrantsError(f"{where}: unterminated dollar-quoted text")
            _blank(chars, tag.end(), close, "x")
            index = close + len(tag.group(0))
        else:
            index += 1
    return "".join(chars)


def _statements(masked: str, where: str) -> Iterator[tuple[int, int]]:
    """Yield (start, end) of each statement; end is the offset of its semicolon."""
    depth, start = 0, 0
    for index, char in enumerate(masked):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth < 0:
                raise GrantsError(f"{where}:{masked.count(chr(10), 0, index) + 1}: unbalanced parenthesis")
        elif char == ";" and depth == 0:
            yield start, index
            start = index + 1
    if masked[start:].strip():
        raise GrantsError(f"{where}: the last statement has no terminating semicolon")


def _split_top_level(text: str) -> list[str]:
    """Split text at the commas that lie outside parentheses."""
    parts, depth, start = [], 0, 0
    for index, char in enumerate(text):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(text[start:index].strip())
            start = index + 1
    parts.append(text[start:].strip())
    return parts


def _is_create_table(statement: str, where: str) -> bool:
    """Whether a statement creates a table; refuse relations the generator cannot annotate."""
    words = statement.upper().split()
    if len(words) < 2 or words[0] != "CREATE":
        return False
    position = 3 if words[1:3] == ["OR", "REPLACE"] else 1
    modifiers = []
    while position < len(words) and words[position] in _TABLE_MODIFIERS:
        modifiers.append(words[position])
        position += 1
    kind = words[position] if position < len(words) else ""
    if kind in _OTHER_RELATIONS:
        raise GrantsError(f"{where}: CREATE {kind} is not supported; the grants generator annotates plain tables only")
    if kind != "TABLE":
        return False
    if modifiers or position != 1:
        raise GrantsError(f"{where}: CREATE {' '.join(words[1 : position + 1])} is not supported in a schema file")
    return True


def _table_columns(masked: str, start: int, end: int, where: str) -> tuple[str, str, tuple[str, ...]]:
    """Read schema, name and column names of the CREATE TABLE statement at masked[start:end]."""
    match = _CREATE_TABLE.match(masked, start, end)
    if match is None:
        raise GrantsError(f"{where}: CREATE TABLE must name a schema-qualified lowercase table and a column list")
    opening = match.end() - 1
    depth, closing = 0, -1
    for index in range(opening, end):
        if masked[index] == "(":
            depth += 1
        elif masked[index] == ")":
            depth -= 1
            if depth == 0:
                closing = index
                break
    if closing < 0 or masked[closing + 1 : end].strip():
        raise GrantsError(f"{where}: CREATE TABLE may hold nothing after its column list")
    columns: list[str] = []
    for item in _split_top_level(masked[opening + 1 : closing]):
        first = item.split(maxsplit=1)[0] if item else ""
        if first.upper() in _CONSTRAINT_WORDS:
            continue
        if not _NAME.fullmatch(first):
            raise GrantsError(f"{where}: column name {first!r} is not an unquoted lowercase identifier")
        if first in columns:
            raise GrantsError(f"{where}: column {first} is declared twice")
        columns.append(first)
    return match.group(1), match.group(2), tuple(columns)


def _parse_privileges(text: str, columns: tuple[str, ...] | None, table: str, where: str) -> tuple[Privilege, ...]:
    """Parse the privilege list of one annotation line."""
    if text == "none":
        return ()
    found: dict[str, Privilege] = {}
    for item in _split_top_level(text):
        match = _PRIVILEGE.fullmatch(item)
        if match is None:
            raise GrantsError(
                f"{where}: {item!r} is not a privilege; write none, or SELECT, INSERT, UPDATE and DELETE, "
                "each with an optional column list"
            )
        kind, listed = match.groups()
        if kind in found:
            raise GrantsError(f"{where}: {kind} appears twice for one role")
        names: tuple[str, ...] = ()
        if listed is not None:
            if kind == "DELETE":
                raise GrantsError(f"{where}: DELETE takes no column list (PostgreSQL has no column privilege for it)")
            split = tuple(name.strip() for name in listed.split(","))
            if not all(_NAME.fullmatch(name) for name in split):
                raise GrantsError(f"{where}: the column list of {kind} must hold lowercase column names")
            if len(set(split)) != len(split):
                raise GrantsError(f"{where}: the column list of {kind} names a column twice")
            if columns is None:
                raise GrantsError(f"{where}: external table {table} takes table-level privileges only")
            unknown = sorted(set(split) - set(columns))
            if unknown:
                raise GrantsError(f"{where}: {table} has no column {', '.join(unknown)}")
            names = tuple(sorted(split))
        found[kind] = Privilege(kind, names)
    return tuple(found[kind] for kind in PRIVILEGE_ORDER if kind in found)


def parse_schema_file(schema: str, text: str) -> list[Table]:
    """Return the tables that one schema file declares, each with its grant block."""
    where = f"{schema}.sql"
    masked = _mask(text, where)
    lines = text.split("\n")
    declarations: list[_Declaration] = []
    for start, end in _statements(masked, where):
        offset = start + len(masked[start:end]) - len(masked[start:end].lstrip())
        line = masked.count("\n", 0, offset) + 1
        if not _is_create_table(masked[offset:end], f"{where}:{line}"):
            continue
        table_schema, name, columns = _table_columns(masked, offset, end, f"{where}:{line}")
        if table_schema != schema:
            raise GrantsError(f"{where}:{line}: table {table_schema}.{name} belongs in {table_schema}.sql, not here")
        line_end = masked.find("\n", end)
        if masked[end + 1 : len(masked) if line_end < 0 else line_end].strip():
            raise GrantsError(f"{where}:{line}: the line that ends CREATE TABLE {schema}.{name} holds more")
        declarations.append(_Declaration(schema, name, columns, line, masked.count("\n", 0, end) + 2))
    annotations: list[int] = []
    for number, content in enumerate(lines, 1):
        if not _ANNOTATION_HINT.match(content):
            continue
        external = _EXTERNAL_LINE.fullmatch(content)
        if external is None:
            annotations.append(number)
        elif external.group(1) != schema:
            raise GrantsError(
                f"{where}:{number}: external table {external.group(1)}.{external.group(2)} is not in {schema}"
            )
        else:
            declarations.append(_Declaration(schema, external.group(2), None, number, number + 1))
    consumed: set[int] = set()
    tables = []
    for declaration in sorted(declarations, key=lambda item: item.line):
        qualified = f"{declaration.schema}.{declaration.name}"
        grants: dict[str, tuple[Privilege, ...]] = {}
        number = declaration.block_line
        while number <= len(lines) and lines[number - 1].startswith(_GRANT_PREFIX):
            match = _GRANT_LINE.fullmatch(lines[number - 1])
            if match is None:
                raise GrantsError(f"{where}:{number}: malformed grant annotation")
            role, listed = match.groups()
            if role not in ANNOTATED_ROLES:
                raise GrantsError(f"{where}:{number}: unknown role {role}; a block names {', '.join(ANNOTATED_ROLES)}")
            if role in grants:
                raise GrantsError(f"{where}:{number}: role {role} appears twice in the block of {qualified}")
            grants[role] = _parse_privileges(listed, declaration.columns, qualified, f"{where}:{number}")
            consumed.add(number)
            number += 1
        if not grants:
            raise GrantsError(f"{where}:{declaration.line}: {qualified} has no grant block on the line after it")
        missing = [role for role in ANNOTATED_ROLES if role not in grants]
        if missing:
            raise GrantsError(f"{where}:{declaration.line}: the grant block of {qualified} lacks {', '.join(missing)}")
        tables.append(
            Table(
                schema=declaration.schema,
                name=declaration.name,
                columns=declaration.columns,
                grants={role: grants[role] for role in ANNOTATED_ROLES},
                source=f"{where}:{declaration.line}",
            )
        )
    for number in annotations:
        if number in consumed:
            continue
        if lines[number - 1].startswith(_GRANT_PREFIX):
            raise GrantsError(
                f"{where}:{number}: grant annotation outside a grant block; a block follows directly the line "
                "that ends a CREATE TABLE or an @external line, and each table has exactly one"
            )
        raise GrantsError(
            f"{where}:{number}: unrecognized annotation; write -- @grant <role>: <privileges> "
            "or -- @external <schema>.<table>"
        )
    return tables


def parse_schemas(texts: Mapping[str, str]) -> list[Table]:
    """Parse several schema files, given as schema name to text in apply order."""
    tables: list[Table] = []
    seen: dict[str, str] = {}
    for schema, text in texts.items():
        for table in parse_schema_file(schema, text):
            if table.qualified in seen:
                raise GrantsError(f"{table.source}: {table.qualified} is already declared at {seen[table.qualified]}")
            seen[table.qualified] = table.source
            tables.append(table)
    return tables


def _described(privileges: Sequence[Privilege]) -> str:
    return ", ".join(privilege.sql() for privilege in privileges) or "nothing"


def _table_violations(table: Table) -> Iterator[str]:
    name = table.qualified
    desk_writes = table.kinds("desk_rw") & WRITES
    if name in DESK_READ_ONLY_TABLES and desk_writes:
        yield (
            f"desk_rw holds {', '.join(sorted(desk_writes))} on {name}; it may hold no INSERT, UPDATE or "
            "DELETE on payments, approval decisions, vendor bank accounts or bank-detail change records "
            "(T-SAFE-01)"
        )
    if table.schema == "memory":
        if name in TRUSTED_MEMORY_TABLES:
            expected: tuple[Privilege, ...] = (Privilege("SELECT"),)
        elif name == CLAIMS_TABLE:
            expected = (Privilege("INSERT"),)
        else:
            expected = ()
        if table.grants["desk_rw"] != expected:
            yield (
                f"desk_rw holds {_described(table.grants['desk_rw'])} on {name}; in schema memory it holds "
                f"exactly SELECT on the three trusted tables and INSERT on {CLAIMS_TABLE} (T-MEM-07)"
            )
    if table.schema in APPEND_ONLY_SCHEMAS or name in IMMUTABLE_TABLES:
        for role in ANNOTATED_ROLES:
            changes = table.kinds(role) & {"UPDATE", "DELETE"}
            if changes:
                yield (
                    f"{role} holds {', '.join(sorted(changes))} on {name}; no role may update or delete its rows "
                    "(T-EVAL-06, T-PLAN-14, T-PLAN-08)"
                )
    if table.schema == "checkpoint" and table.grants["gate_rw"]:
        yield f"gate_rw holds {_described(table.grants['gate_rw'])} on {name}; it holds nothing in schema checkpoint"
    if table.schema == "cases":
        for privilege in table.grants["gate_rw"]:
            allowed = (
                name == GATE_CASE_UPDATE_TABLE
                and privilege.kind == "UPDATE"
                and bool(privilege.columns)
                and set(privilege.columns) <= GATE_CASE_UPDATE_COLUMNS
            )
            if privilege.kind in WRITES and not allowed:
                yield (
                    f"gate_rw holds {privilege.sql()} on {name}; its only write in schema cases is "
                    f"UPDATE (status, decided_at) on {GATE_CASE_UPDATE_TABLE} (ADR 0005)"
                )
    if table.schema not in VENDOR_SCHEMAS and table.grants["vendor_rw"]:
        yield (
            f"vendor_rw holds {_described(table.grants['vendor_rw'])} on {name}; it holds nothing outside "
            "the schemas vendor and telemetry"
        )
    if name in USER_TABLES:
        if table.grants["eval_ro"]:
            yield (
                f"eval_ro holds {_described(table.grants['eval_ro'])} on {name}; it holds nothing on a user "
                "table, whose password hashes only the signing-in service reads (ADR 0014)"
            )
    elif table.grants["eval_ro"] != (Privilege("SELECT"),):
        yield f"eval_ro holds {_described(table.grants['eval_ro'])} on {name}; it holds exactly SELECT on every table"


def policy_violations(tables: Sequence[Table]) -> list[str]:
    """Every breach of the privilege policy, as one message each."""
    defined = {table.qualified for table in tables}
    problems = [
        f"{name} is named by the privilege policy but declared in no schema file"
        for name in (*DESK_READ_ONLY_TABLES, *TRUSTED_MEMORY_TABLES, CLAIMS_TABLE)
        if name not in defined
    ]
    for table in tables:
        problems.extend(_table_violations(table))
    return problems


def checked_tables(texts: Mapping[str, str]) -> list[Table]:
    """Parse the schema files and enforce the privilege policy."""
    tables = parse_schemas(texts)
    problems = policy_violations(tables)
    if problems:
        raise GrantsError("the privilege policy is violated:\n  " + "\n  ".join(problems))
    return tables


def render(tables: Sequence[Table], schemas: Sequence[str]) -> str:
    """The text of db/grants.sql: one transaction, per schema in apply order revoke, then grant."""
    revoked = ", ".join((*sorted(ANNOTATED_ROLES), "PUBLIC"))
    lines = [HEADER.rstrip("\n"), "", "BEGIN;"]
    for schema in schemas:
        members = sorted((table for table in tables if table.schema == schema), key=lambda table: table.name)
        lines.extend(
            (
                "",
                f"-- Schema {schema}",
                f"REVOKE ALL ON ALL TABLES IN SCHEMA {schema} FROM {revoked};",
                f"REVOKE ALL ON SCHEMA {schema} FROM {revoked};",
            )
        )
        users = sorted({role for table in members for role, privileges in table.grants.items() if privileges})
        lines.extend(f"GRANT USAGE ON SCHEMA {schema} TO {role};" for role in users)
        for table in members:
            for role in sorted(table.grants):
                if table.grants[role]:
                    listed = ", ".join(privilege.sql() for privilege in table.grants[role])
                    lines.append(f"GRANT {listed} ON TABLE {table.qualified} TO {role};")
    lines.extend(("", "COMMIT;"))
    return "\n".join(lines) + "\n"


def generate(texts: Mapping[str, str]) -> str:
    """Parse, check and render: the grants file for the given schema texts, in apply order."""
    return render(checked_tables(texts), list(texts))


def read_schema_files(db_dir: Path = DB_DIR, schemas: Sequence[str] = SCHEMA_ORDER) -> dict[str, str]:
    """The text of each schema file, keyed by schema name in apply order."""
    texts = {}
    for schema in schemas:
        path = db_dir / f"{schema}.sql"
        try:
            data = path.read_bytes()
        except OSError as error:
            raise GrantsError(f"cannot read {path.name}: {error.strerror}") from error
        if not data.isascii():
            raise GrantsError(f"{path.name} is not ASCII")
        texts[schema] = data.decode("ascii")
    return texts


def load_tables(db_dir: Path = DB_DIR) -> list[Table]:
    """The checked tables of the committed schema files."""
    return checked_tables(read_schema_files(db_dir))


def privilege_model(tables: Sequence[Table]) -> frozenset[ModelEntry]:
    """Every privilege the bootstrap and the grants file give: the comparator's expectation."""
    entries: set[ModelEntry] = {
        (role, "DATABASE", privilege, None)
        for role, privileges in DATABASE_PRIVILEGES.items()
        for privilege in privileges
    }
    for table in tables:
        for role, privileges in table.grants.items():
            if privileges:
                entries.add((role, f"SCHEMA {table.schema}", "USAGE", None))
            for privilege in privileges:
                target = f"TABLE {table.qualified}"
                if privilege.columns:
                    entries.update((role, target, privilege.kind, column) for column in privilege.columns)
                else:
                    entries.add((role, target, privilege.kind, None))
    return frozenset(entries)


def main(argv: Sequence[str] | None = None, *, db_dir: Path = DB_DIR) -> int:
    """Write db/grants.sql or check it against the schema files."""
    parser = argparse.ArgumentParser(
        prog="python3 -m db.grants",
        description="Generate db/grants.sql from the grant annotations of the schema files.",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="regenerate db/grants.sql")
    mode.add_argument("--check", action="store_true", help="exit 1 with a unified diff when db/grants.sql differs")
    arguments = parser.parse_args(argv)
    try:
        generated = generate(read_schema_files(db_dir))
    except GrantsError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    target = db_dir / GRANTS_FILE
    if arguments.write:
        target.write_bytes(generated.encode("ascii"))
        print(f"wrote db/{GRANTS_FILE}")
        return 0
    committed = target.read_bytes() if target.exists() else b""
    if committed == generated.encode("ascii"):
        print(f"db/{GRANTS_FILE} is up to date")
        return 0
    sys.stdout.writelines(
        difflib.unified_diff(
            committed.decode("ascii", errors="replace").splitlines(keepends=True),
            generated.splitlines(keepends=True),
            fromfile=f"db/{GRANTS_FILE} (committed)",
            tofile=f"db/{GRANTS_FILE} (generated)",
        )
    )
    print(f"db/{GRANTS_FILE} differs from the schema files; run: python3 -m db.grants --write", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
