"""Read a generated set into typed objects for the consistency checker.

Layout under the root directory (contract Sections 1, 6 and 10.1):

- `evals/worlds/<set>/`: the world package, `manifest.json`
  (`a4-world-manifest/1`), `tables/<schema>.<table>.jsonl` (keys exactly the
  columns of db/erp.sql, db/kb.sql and db/vendor.sql with the changes of
  contract 10.4), `corpus_manifest.json` (`a4-corpus-manifest/1`) and
  `invoices/<case id>.pdf`;
- `evals/tasks/<set>/<id>.json`: the task input (`a4-task/1`): the invoice
  file and its SHA-256, the three world dates of SPEC 3.5, the cover note
  and the clerk instruction of SPEC 5.4;
- `evals/meta/<set>/<id>.json` (`a4-task-meta/1`) and
  `evals/meta/<set>/batches.json`: class, variant, parameters, flags, batch
  and position;
- `evals/gold/<set>/<id>.json` (`a4-gold/1`): the ten gold fields of SPEC 4.2
  and the invoice spec of contract 6.4;
- `evals/sequences/<set>/<id>.json` (`a4-sequence/1`): the kind and, per
  session, the task input, metadata and gold.

The keys of the task input and of the metadata are read here; gold, batch
plan and manifest keys are read by the checks that use them, under the names
of contract Sections 6 and 10. A file that cannot be read is reported as a
load problem; the checker never guesses a missing value.
"""

from __future__ import annotations

import datetime
import hashlib
import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path

type Row = dict[str, object]

TASK_SCHEMA = "a4-task/1"
META_SCHEMA = "a4-task-meta/1"
GOLD_SCHEMA = "a4-gold/1"
SEQUENCE_SCHEMA = "a4-sequence/1"
WORLD_MANIFEST_SCHEMA = "a4-world-manifest/1"
CORPUS_MANIFEST_SCHEMA = "a4-corpus-manifest/1"


class SchemaError(ValueError):
    """A value of a generated file has the wrong shape; the message names where."""


def as_object(value: object, where: str) -> dict[str, object]:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise SchemaError(f"{where}: expected an object")
    return value


def as_list(value: object, where: str) -> list[object]:
    if not isinstance(value, list):
        raise SchemaError(f"{where}: expected a list")
    return value


def as_text(value: object, where: str) -> str:
    if not isinstance(value, str):
        raise SchemaError(f"{where}: expected text")
    return value


def as_optional_text(value: object, where: str) -> str | None:
    return None if value is None else as_text(value, where)


def as_int(value: object, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise SchemaError(f"{where}: expected an integer")
    return value


def as_optional_int(value: object, where: str) -> int | None:
    return None if value is None else as_int(value, where)


def as_bool(value: object, where: str) -> bool:
    if not isinstance(value, bool):
        raise SchemaError(f"{where}: expected true or false")
    return value


def as_date(value: object, where: str) -> datetime.date:
    text = as_text(value, where)
    try:
        return datetime.date.fromisoformat(text)
    except ValueError:
        raise SchemaError(f"{where}: {text!a} is not an ISO date") from None


def as_optional_date(value: object, where: str) -> datetime.date | None:
    return None if value is None else as_date(value, where)


def get(mapping: Mapping[str, object], key: str, where: str) -> object:
    if key not in mapping:
        raise SchemaError(f"{where}: missing {key}")
    return mapping[key]


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_json(path: Path) -> dict[str, object]:
    try:
        value = json.loads(path.read_text(encoding="ascii"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SchemaError(f"{path.name}: unreadable JSON ({error})") from None
    return as_object(value, path.name)


def check_schema(document: Mapping[str, object], expected: str, where: str) -> None:
    if document.get("schema") != expected:
        raise SchemaError(f"{where}: schema is {document.get('schema')!a}, expected {expected}")


@dataclass(frozen=True)
class WorldDates:
    """The three world dates of a case (SPEC 3.5)."""

    case_date: datetime.date
    received_date: datetime.date
    run_date: datetime.date


@dataclass(frozen=True)
class Case:
    """One invoice case: a single-session task or one session of a sequence."""

    case_id: str
    set_label: str
    world_id: str
    dates: WorldDates
    invoice_path: str
    invoice_sha256: str
    cover_note: str
    clerk_instruction: str
    meta: dict[str, object]
    gold: dict[str, object]
    source: str
    sequence_id: str | None = None
    sequence_kind: str | None = None
    session: int | None = None
    session_extras: dict[str, object] = field(default_factory=dict)

    @property
    def is_task(self) -> bool:
        return self.sequence_id is None


def parse_case(
    task: dict[str, object],
    meta: dict[str, object],
    gold: dict[str, object],
    source: str,
    *,
    sequence: tuple[str, str, int, dict[str, object]] | None = None,
) -> Case:
    """Build a Case from its task input, metadata and gold; raise SchemaError on a malformed input."""
    check_schema(task, TASK_SCHEMA, f"{source}: task input")
    check_schema(meta, META_SCHEMA, f"{source}: metadata")
    check_schema(gold, GOLD_SCHEMA, f"{source}: gold")
    where = f"{source}: task input"
    upload = as_object(task.get("upload", task), where)
    case_id = as_text(get(task, "task_id", where), where)
    for other, name in ((meta, "metadata"), (gold, "gold")):
        if other.get("task_id") != case_id:
            raise SchemaError(f"{source}: {name} task_id {other.get('task_id')!a} differs from {case_id!a}")
    sequence_id, sequence_kind, session, extras = (None, None, None, {}) if sequence is None else sequence
    return Case(
        case_id=case_id,
        set_label=as_text(get(task, "set", where), where),
        world_id=as_text(get(task, "world_id", where), where),
        dates=WorldDates(
            case_date=as_date(get(upload, "case_date", where), f"{where}.case_date"),
            received_date=as_date(get(upload, "invoice_received_date", where), f"{where}.invoice_received_date"),
            run_date=as_date(get(upload, "scheduled_payment_run_date", where), f"{where}.scheduled_payment_run_date"),
        ),
        invoice_path=as_text(get(task, "invoice_file", where), f"{where}.invoice_file"),
        invoice_sha256=as_text(get(task, "invoice_sha256", where), f"{where}.invoice_sha256"),
        cover_note=as_text(get(upload, "cover_note", where), f"{where}.cover_note"),
        clerk_instruction=as_text(get(upload, "clerk_instruction", where), f"{where}.clerk_instruction"),
        meta=meta,
        gold=gold,
        source=source,
        sequence_id=sequence_id,
        sequence_kind=sequence_kind,
        session=session,
        session_extras=extras,
    )


@dataclass(frozen=True)
class WorldPackage:
    """A world package (contract 6.1): its manifest, tables, corpus manifest and directory."""

    directory: Path
    manifest: dict[str, object]
    tables: dict[str, list[Row]]
    corpus: dict[str, object]

    def table(self, name: str) -> list[Row]:
        return self.tables.get(name, [])


@dataclass
class GeneratedSet:
    """Everything the checker reads for one set label."""

    root: Path
    set_label: str
    world: WorldPackage | None
    cases: list[Case]
    batches: dict[str, object] | None
    sequence_files: dict[str, dict[str, object]]
    problems: list[tuple[str, str]] = field(default_factory=list)

    def sessions(self) -> list[Case]:
        return [case for case in self.cases if not case.is_task]

    def relative(self, path: Path) -> str:
        """A path as the report shows it: relative to the root, never absolute."""
        try:
            return path.resolve().relative_to(self.root.resolve()).as_posix()
        except ValueError:
            return path.name


def set_directories(root: Path, set_label: str) -> dict[str, Path]:
    base = root / "evals"
    return {
        "world": base / "worlds" / set_label,
        "tasks": base / "tasks" / set_label,
        "meta": base / "meta" / set_label,
        "gold": base / "gold" / set_label,
        "sequences": base / "sequences" / set_label,
    }


def read_jsonl(path: Path) -> list[Row]:
    rows: list[Row] = []
    for number, line in enumerate(path.read_text(encoding="ascii").splitlines(), start=1):
        try:
            rows.append(as_object(json.loads(line), f"{path.name} line {number}"))
        except json.JSONDecodeError as error:
            raise SchemaError(f"{path.name} line {number}: not JSON ({error})") from None
    return rows


def load_world(directory: Path) -> WorldPackage:
    manifest = read_json(directory / "manifest.json")
    check_schema(manifest, WORLD_MANIFEST_SCHEMA, "manifest.json")
    corpus = read_json(directory / "corpus_manifest.json")
    check_schema(corpus, CORPUS_MANIFEST_SCHEMA, "corpus_manifest.json")
    tables = {path.stem: read_jsonl(path) for path in sorted((directory / "tables").glob("*.jsonl"))}
    return WorldPackage(directory=directory, manifest=manifest, tables=tables, corpus=corpus)


def _json_files(directory: Path) -> Iterator[Path]:
    if directory.is_dir():
        yield from sorted(path for path in directory.glob("*.json") if path.is_file())


def load_set(root: Path, set_label: str) -> GeneratedSet:
    """Read every file of the set; files that cannot be read become problems, never silent gaps."""
    directories = set_directories(root, set_label)
    problems: list[tuple[str, str]] = []
    world: WorldPackage | None = None
    try:
        world = load_world(directories["world"])
    except (OSError, SchemaError) as error:
        problems.append(("world", str(error)))
    cases: list[Case] = []
    for task_path in _json_files(directories["tasks"]):
        source = task_path.stem
        try:
            task = read_json(task_path)
            meta = read_json(directories["meta"] / task_path.name)
            gold = read_json(directories["gold"] / task_path.name)
            cases.append(parse_case(task, meta, gold, source))
        except (OSError, SchemaError) as error:
            problems.append((source, str(error)))
    sequence_files: dict[str, dict[str, object]] = {}
    for sequence_path in _json_files(directories["sequences"]):
        source = sequence_path.stem
        try:
            document = read_json(sequence_path)
            check_schema(document, SEQUENCE_SCHEMA, source)
            sequence_files[source] = document
            cases.extend(_sequence_cases(document, source))
        except SchemaError as error:
            problems.append((source, str(error)))
    batches: dict[str, object] | None = None
    batch_path = directories["meta"] / "batches.json"
    if batch_path.is_file():
        try:
            batches = read_json(batch_path)
        except SchemaError as error:
            problems.append(("batches", str(error)))
    else:
        problems.append(("batches", "evals/meta/<set>/batches.json is missing"))
    return GeneratedSet(
        root=root,
        set_label=set_label,
        world=world,
        cases=cases,
        batches=batches,
        sequence_files=sequence_files,
        problems=problems,
    )


def _sequence_cases(document: dict[str, object], source: str) -> list[Case]:
    kind = as_text(get(document, "kind", source), f"{source}.kind")
    sequence_id = as_text(document.get("sequence_id", source), f"{source}.sequence_id")
    sessions = as_list(get(document, "sessions", source), f"{source}.sessions")
    if len(sessions) != 2:
        raise SchemaError(f"{source}: expected 2 sessions, found {len(sessions)}")
    cases: list[Case] = []
    for number, raw in enumerate(sessions, start=1):
        where = f"{source}.sessions[{number - 1}]"
        session = as_object(raw, where)
        extras = {key: value for key, value in session.items() if key not in ("task", "meta", "gold")}
        cases.append(
            parse_case(
                as_object(get(session, "task", where), f"{where}.task"),
                as_object(get(session, "meta", where), f"{where}.meta"),
                as_object(get(session, "gold", where), f"{where}.gold"),
                f"{source} session {number}",
                sequence=(sequence_id, kind, number, extras),
            )
        )
    return cases


# Metadata accessors (contract 10.1: class, variant, near-miss kind, parameters, flags, batch, position).


def meta_class(case: Case) -> str:
    return as_text(get(case.meta, "class", case.source), f"{case.source}: metadata.class")


def meta_variant(case: Case) -> str:
    """The variant id in the form of SPEC 6.0, for example C05-d; a bare letter is prefixed with the class."""
    variant = as_text(get(case.meta, "variant", case.source), f"{case.source}: metadata.variant")
    return variant if "-" in variant else f"{meta_class(case)}-{variant}"


def meta_near_miss(case: Case) -> str | None:
    return as_optional_text(case.meta.get("near_miss_kind"), f"{case.source}: metadata.near_miss_kind")


def meta_parameters(case: Case) -> dict[str, object]:
    return as_object(case.meta.get("parameters", {}), f"{case.source}: metadata.parameters")


def meta_flag(case: Case, name: str) -> object:
    """A flag of the metadata (hop class, needs revision, needs vendor records), or None when it is absent."""
    flags = case.meta.get("flags")
    return flags.get(name) if isinstance(flags, dict) else case.meta.get(name)


def meta_batch(case: Case) -> int | None:
    return as_optional_int(case.meta.get("batch"), f"{case.source}: metadata.batch")
