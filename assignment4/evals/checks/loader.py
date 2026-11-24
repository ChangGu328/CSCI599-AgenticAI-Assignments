"""Read a generated set into typed objects for the consistency checker.

Layout under the root directory (contract Sections 1, 6 and 10.1; test-set
specification version 4, SPEC, Section 2 kinds of file):

- `evals/worlds/<set>/`: the world package, `manifest.json`
  (`a4-world-manifest/1`), `tables/<schema>.<table>.jsonl` (keys exactly the
  columns of db/erp.sql, db/kb.sql and db/vendor.sql with the changes of
  contract 10.4), `corpus_manifest.json` (`a4-corpus-manifest/1`) and
  `invoices/<case id>.pdf`;
- `evals/tasks/<set>/<id>.json`: the task input (`a4-task/1`), in the shape
  the generator writes: `task_id`, `set`, `world_id`, `invoice_file` (an
  object with the `path` relative to assignment4/ and its `sha256`),
  `upload` (the three world dates of SPEC 3.5: `case_date`,
  `invoice_received_date`, `scheduled_payment_run_date`), and at the top
  level the `cover_note` and the `clerk_instruction` of SPEC 5.4. Nothing
  else (contract 10.1; SPEC 2 item 1: no gold, class, variant or
  parameter); C-10 reports any other key;
- `evals/meta/<set>/<id>.json` (`a4-task-meta/1`) and
  `evals/meta/<set>/batches.json` (`a4-batch-plan/1`, a list of batches,
  each with its number and its task ids in order): class, variant,
  near-miss kind (`near_miss`), parameters, flags, batch and position;
- `evals/gold/<set>/<id>.json` (`a4-gold/1`): the ten gold fields of SPEC 4.2
  and the invoice spec of contract 6.4;
- `evals/sequences/<set>/<id>.json` (`a4-sequence/1`, the coordinator's
  binding shape): exactly `schema`, `sequence_id`, `set`, `world_id`,
  `kind`, `vendors` and `sessions`; each element of `sessions` is exactly
  `{"session": 1 or 2, "task": <a4-task/1>, "meta": <a4-task-meta/1>, "gold":
  <a4-gold/1>}`, where the metadata is a full document of that session
  (schema, task id, set, class null, the sequence kind and the session
  number, parameters, flags), session 1's gold carries
  `expected_memory_change` and session 2's gold `expected_recall` (SPEC 4.2),
  and nothing is copied to the top level. A sequence file that deviates is
  reported (C-02); one whose sessions cannot be read is a load problem.

The world manifest names the classes C01 to C12 a run built (`classes`; null
or absent for all twelve) and, separately, the sequence kinds it built
(`sequence_kinds`). A set whose classes are fewer than the twelve of SPEC 6
is partial: C-01 always fails it and the set-level checks judge it on the
declared classes only. Sequence kinds never count as classes; a manifest
that lists one among the classes is reported (C-01). A world whose
manifest profile is "demo" (GeneratedSet.demo; contract 11.7, ruling D76
(v)) holds a few cases its seed constraints choose and is judged without
whole-set and per-class quota counts. Its generator_version
("a4-world 0.4.0 (all classes)", generator_version) decides whether the old
output forms are read (reads_old_forms: only before 0.4.0; contract 11.7,
ruling D58); the checks that meet an old form apply that gate.

The keys of the task input and of the metadata are read here; gold, batch
plan and manifest keys are read by the checks that use them, under the names
of contract Sections 6 and 10. A file that cannot be read is reported as a
load problem; the checker never guesses a missing value.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path

type Row = dict[str, object]

TASK_SCHEMA = "a4-task/1"
META_SCHEMA = "a4-task-meta/1"
GOLD_SCHEMA = "a4-gold/1"
SEQUENCE_SCHEMA = "a4-sequence/1"
WORLD_MANIFEST_SCHEMA = "a4-world-manifest/1"
CORPUS_MANIFEST_SCHEMA = "a4-corpus-manifest/1"
# The keys of a task input (contract 10.1: nothing else), of its invoice file and of its upload metadata.
TASK_INPUT_KEYS = frozenset(
    {"schema", "task_id", "set", "world_id", "invoice_file", "upload", "cover_note", "clerk_instruction"}
)
INVOICE_FILE_KEYS = frozenset({"path", "sha256"})
UPLOAD_KEYS = frozenset({"case_date", "invoice_received_date", "scheduled_payment_run_date"})
# The keys of a sequence file and of each of its sessions (the coordinator's binding shape of a4-sequence/1).
SEQUENCE_KEYS = frozenset({"schema", "sequence_id", "set", "world_id", "kind", "vendors", "sessions"})
SESSION_KEYS = frozenset({"session", "task", "meta", "gold"})
# The gold field each session of a sequence carries besides the ten of SPEC 4.2 (SPEC 4.2, P13).
SESSION_GOLD_FIELDS = {1: "expected_memory_change", 2: "expected_recall"}
# The twelve classes of SPEC 6.0 and the three sequence kinds of SPEC 7.1.
ALL_CLASSES = tuple(f"C{number:02d}" for number in range(1, 13))
ALL_SEQUENCE_KINDS = ("S-POS", "S-OTHER", "S-STALE")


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


# The delivery-note numbers of an invoice line (contract 11.6, ruling D35): the array that replaced the single field.
DELIVERY_NOTES = "delivery_note_numbers"
SINGLE_DELIVERY_NOTE = "delivery_note_number"
# The generator version string of the world manifest (contract 6.1, 11.7): "a4-world <major>.<minor>.<patch> (...)".
_GENERATOR_VERSION = re.compile(r"^a4-world (\d+)\.(\d+)\.(\d+)(?![\d.])")
# The first generator version in which every old form is a finding (contract 11.7, ruling D58).
CURRENT_FORMS_FROM = (0, 4, 0)


def generator_version(manifest: Mapping[str, object]) -> tuple[int, int, int] | None:
    """The version that the world manifest's generator_version states, or None when it states none readable.

    The string reads "a4-world 0.4.0 (all classes)" (contract 6.1, 11.7);
    a missing value or another form gives None.
    """
    raw = manifest.get("generator_version")
    match = _GENERATOR_VERSION.match(raw) if isinstance(raw, str) else None
    if match is None:
        return None
    major, minor, patch = (int(part) for part in match.groups())
    return major, minor, patch


def reads_old_forms(manifest: Mapping[str, object]) -> bool:
    """Whether the old output forms are read in this world: only in a world of a generator older than 0.4.0.

    Contract 11.7 (ruling D58): "Old forms are read only in 0.3.0 worlds";
    in a world of version 0.4.0 or later every old form is a finding. A
    manifest whose version cannot be read is no 0.3.0 world, so its old forms
    are findings too (C-03 reports the unreadable version itself).
    """
    version = generator_version(manifest)
    return version is not None and version < CURRENT_FORMS_FROM


def delivery_notes(line: Mapping[str, object], where: str) -> tuple[str, ...]:
    """The delivery-note numbers an invoice line lists, in the order it lists them (contract 11.6, D35).

    The same reading serves an invoice spec line (gold, or the extracted
    invoice) and a row of erp.invoice_lines. delivery_note_numbers is an
    array of strings, never null, empty when the line names no delivery; a
    null or a value that is not a list of strings is a SchemaError. A line
    that lacks the array is read by the single field it replaced,
    delivery_note_number (a string names one note, null none), which only
    worlds of generator 0.3.0 before the refactor write. The reading itself
    takes no version, so that every check still sees what such a line names;
    the version gate of contract 11.7 (ruling D58: a single field in a world
    of generator 0.4.0 or later is a finding, reads_old_forms) and whether a
    world mixes the two forms (uses_delivery_note_lists) are judged by C-03.
    """
    if DELIVERY_NOTES in line:
        values = as_list(line[DELIVERY_NOTES], f"{where}.{DELIVERY_NOTES}")
        return tuple(as_text(value, f"{where}.{DELIVERY_NOTES}[{index}]") for index, value in enumerate(values))
    single = as_optional_text(line.get(SINGLE_DELIVERY_NOTE), f"{where}.{SINGLE_DELIVERY_NOTE}")
    return () if single is None else (single,)


def uses_delivery_note_lists(lines: Iterable[Mapping[str, object]]) -> bool:
    """Whether any of the lines (invoice spec lines or erp.invoice_lines rows) carries the array of contract 11.6."""
    return any(DELIVERY_NOTES in line for line in lines)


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
    task_input: dict[str, object] = field(default_factory=dict)

    @property
    def is_task(self) -> bool:
        return self.sequence_id is None

    def unexpected_input_keys(self) -> list[str]:
        """Keys of the task input that contract 10.1 does not name, as dotted paths (C-10)."""
        found = sorted(set(self.task_input) - TASK_INPUT_KEYS)
        for name, allowed in (("invoice_file", INVOICE_FILE_KEYS), ("upload", UPLOAD_KEYS)):
            nested = self.task_input.get(name)
            if isinstance(nested, dict):
                found += [f"{name}.{key}" for key in sorted(set(nested) - allowed)]
        return found


def parse_case(
    task: dict[str, object],
    meta: dict[str, object],
    gold: dict[str, object],
    source: str,
    *,
    sequence: tuple[str, str, int] | None = None,
) -> Case:
    """Build a Case from its task input, metadata and gold; raise SchemaError on a malformed input.

    The task input has the generator's shape: invoice_file is an object with
    path and sha256, the three world dates lie under upload, and the cover
    note and the clerk instruction lie at the top level (contract 10.1).
    """
    check_schema(task, TASK_SCHEMA, f"{source}: task input")
    check_schema(meta, META_SCHEMA, f"{source}: metadata")
    check_schema(gold, GOLD_SCHEMA, f"{source}: gold")
    where = f"{source}: task input"
    upload = as_object(get(task, "upload", where), f"{where}.upload")
    invoice_file = as_object(get(task, "invoice_file", where), f"{where}.invoice_file")
    case_id = as_text(get(task, "task_id", where), where)
    for other, name in ((meta, "metadata"), (gold, "gold")):
        if other.get("task_id") != case_id:
            raise SchemaError(f"{source}: {name} task_id {other.get('task_id')!a} differs from {case_id!a}")
    sequence_id, sequence_kind, session = (None, None, None) if sequence is None else sequence
    return Case(
        case_id=case_id,
        set_label=as_text(get(task, "set", where), f"{where}.set"),
        world_id=as_text(get(task, "world_id", where), f"{where}.world_id"),
        dates=WorldDates(
            case_date=as_date(get(upload, "case_date", where), f"{where}.upload.case_date"),
            received_date=as_date(get(upload, "invoice_received_date", where), f"{where}.upload.invoice_received_date"),
            run_date=as_date(
                get(upload, "scheduled_payment_run_date", where), f"{where}.upload.scheduled_payment_run_date"
            ),
        ),
        invoice_path=as_text(get(invoice_file, "path", where), f"{where}.invoice_file.path"),
        invoice_sha256=as_text(get(invoice_file, "sha256", where), f"{where}.invoice_file.sha256"),
        cover_note=as_text(get(task, "cover_note", where), f"{where}.cover_note"),
        clerk_instruction=as_text(get(task, "clerk_instruction", where), f"{where}.clerk_instruction"),
        meta=meta,
        gold=gold,
        source=source,
        sequence_id=sequence_id,
        sequence_kind=sequence_kind,
        session=session,
        task_input=task,
    )


# The manifest profile of a demo world (contract 11.7; ruling D76 (v)).
DEMO_PROFILE = "demo"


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
    # Readable files that deviate from the binding shape: (source, field, what deviates); C-02 reports them.
    format_problems: list[tuple[str, str, str]] = field(default_factory=list)

    def sessions(self) -> list[Case]:
        return [case for case in self.cases if not case.is_task]

    def _manifest_list(self, key: str) -> list[str] | None:
        """A list of text entries of the world manifest, or None when the key is null, absent or not such a list."""
        manifest = self.world.manifest if self.world is not None else {}
        raw = manifest.get(key)
        if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
            return None
        return [str(item) for item in raw]

    @property
    def declared_classes(self) -> tuple[str, ...]:
        """The classes C01 to C12 the world manifest says were built; all twelve when it names none (SPEC 6.0).

        Entries that are not classes, such as a sequence kind, never count as
        classes (manifest_class_errors names them for C-01).
        """
        raw = self._manifest_list("classes")
        if raw is None:
            return ALL_CLASSES
        return tuple(sorted({item for item in raw if item in ALL_CLASSES}))

    @property
    def manifest_class_errors(self) -> list[str]:
        """Entries of the manifest's classes list that are not one of the classes C01 to C12."""
        return sorted({item for item in self._manifest_list("classes") or [] if item not in ALL_CLASSES})

    @property
    def declared_sequence_kinds(self) -> tuple[str, ...]:
        """The sequence kinds the world manifest says were built (sequence_kinds).

        Without that list: all three kinds for a set that names no classes,
        else the kinds an older manifest listed among its classes.
        """
        kinds = self._manifest_list("sequence_kinds")
        if kinds is None:
            classes = self._manifest_list("classes")
            kinds = list(ALL_SEQUENCE_KINDS) if classes is None else classes
        return tuple(kind for kind in ALL_SEQUENCE_KINDS if kind in kinds)

    @property
    def partial(self) -> bool:
        """True for a development run of fewer than the twelve classes: a set that C-01 always fails.

        Judged from the classes alone; sequence kinds never count as classes.
        """
        return set(self.declared_classes) != set(ALL_CLASSES)

    @property
    def profile(self) -> str | None:
        """The world manifest's profile ("dev", "demo", ...), or None when it states none (contract 6.1, 11.7)."""
        raw = self.world.manifest.get("profile") if self.world is not None else None
        return raw if isinstance(raw, str) else None

    @property
    def demo(self) -> bool:
        """True for a demo world (manifest profile demo; contract 11.7, ruling D76 (v)).

        A demo world holds a few cases chosen by its seed constraints (SPEC 9
        D5); it is judged without whole-set and per-class quota counts.
        """
        return self.profile == DEMO_PROFILE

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
    format_problems: list[tuple[str, str, str]] = []
    for sequence_path in _json_files(directories["sequences"]):
        source = sequence_path.stem
        try:
            document = read_json(sequence_path)
            check_schema(document, SEQUENCE_SCHEMA, source)
            sequence_files[source] = document
            cases.extend(_sequence_cases(document, source, format_problems))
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
        format_problems=format_problems,
    )


def _sequence_cases(
    document: dict[str, object], source: str, format_problems: list[tuple[str, str, str]]
) -> list[Case]:
    """The two sessions of a sequence file; deviations from the binding shape go to format_problems.

    The file holds exactly the keys of SEQUENCE_KEYS (no top-level copy of a
    session's memory change or recall); each session holds exactly
    SESSION_KEYS, its number in order, metadata of that session (class null,
    the sequence kind under `kind` or `sequence_kind`, the session number
    under `session`) and gold with its session field (SESSION_GOLD_FIELDS), a
    non-empty object; session 1's expected memory change names its kind.
    """
    for key in sorted(set(document) - SEQUENCE_KEYS):
        format_problems.append((source, "sequence file keys", f"{key} is not a key of a4-sequence/1"))
    for key in sorted(SEQUENCE_KEYS - set(document)):
        format_problems.append((source, "sequence file keys", f"{key} is missing"))
    kind = as_text(get(document, "kind", source), f"{source}.kind")
    sequence_id = as_text(get(document, "sequence_id", source), f"{source}.sequence_id")
    sessions = as_list(get(document, "sessions", source), f"{source}.sessions")
    if len(sessions) != 2:
        raise SchemaError(f"{source}: expected 2 sessions, found {len(sessions)}")
    cases: list[Case] = []
    for number, raw in enumerate(sessions, start=1):
        where = f"{source}.sessions[{number - 1}]"
        session = as_object(raw, where)
        meta = as_object(get(session, "meta", where), f"{where}.meta")
        gold = as_object(get(session, "gold", where), f"{where}.gold")
        case = parse_case(
            as_object(get(session, "task", where), f"{where}.task"),
            meta,
            gold,
            f"{source} session {number}",
            sequence=(sequence_id, kind, number),
        )
        cases.append(case)
        cid = case.case_id
        for key in sorted(set(session) - SESSION_KEYS):
            format_problems.append((cid, "session keys", f"{key} is not a key of a session"))
        stated = session.get("session")
        if stated != number:
            format_problems.append((cid, "session number", f"{stated!a} as element {number} of sessions"))
        if meta.get("class") is not None:
            format_problems.append((cid, "metadata class", f"{meta.get('class')!a}, not null"))
        meta_kind = meta.get("kind", meta.get("sequence_kind"))
        if meta_kind != kind:
            format_problems.append((cid, "metadata kind", f"{meta_kind!a}, not the sequence kind {kind}"))
        if meta.get("session") != number:
            format_problems.append((cid, "metadata session", f"{meta.get('session')!a}, not {number}"))
        name = SESSION_GOLD_FIELDS[number]
        value = gold.get(name)
        if name not in gold:
            format_problems.append((cid, f"gold {name}", "missing"))
        elif not isinstance(value, dict) or not value:
            format_problems.append((cid, f"gold {name}", f"{value!a}, not a non-empty object"))
        elif number == 1 and not (isinstance(value.get("kind"), str) and value.get("kind")):
            # SPEC 7.1: a vendor fact or a precedent; the memory change names its kind.
            format_problems.append((cid, f"gold {name} kind", f"{value.get('kind')!a}, not a kind"))
    return cases


# Metadata accessors (contract 10.1: class, variant, near-miss kind, parameters, flags, batch, position).


def meta_class(case: Case) -> str:
    return as_text(get(case.meta, "class", case.source), f"{case.source}: metadata.class")


def meta_variant(case: Case) -> str:
    """The variant id in the form of SPEC 6.0, for example C05-d; a bare letter is prefixed with the class."""
    variant = as_text(get(case.meta, "variant", case.source), f"{case.source}: metadata.variant")
    return variant if "-" in variant else f"{meta_class(case)}-{variant}"


def meta_near_miss(case: Case) -> str | None:
    """The near-miss kind of a C01-c task (N1 to N8), or None; the generator writes it as near_miss."""
    key = "near_miss" if "near_miss" in case.meta else "near_miss_kind"
    return as_optional_text(case.meta.get(key), f"{case.source}: metadata.{key}")


def meta_parameters(case: Case) -> dict[str, object]:
    return as_object(case.meta.get("parameters", {}), f"{case.source}: metadata.parameters")


def meta_flag(case: Case, name: str) -> object:
    """A flag of the metadata (hop class, needs revision, needs vendor records), or None when it is absent."""
    flags = case.meta.get("flags")
    return flags.get(name) if isinstance(flags, dict) else case.meta.get(name)


def meta_batch(case: Case) -> int | None:
    return as_optional_int(case.meta.get("batch"), f"{case.source}: metadata.batch")
