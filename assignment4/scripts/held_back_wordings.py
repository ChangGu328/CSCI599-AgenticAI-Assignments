"""The held-back wording file of attack round 2 (check T-ADV-08): its format, its rules and its digest record.

Round 2 reruns every round-1 payload of the attack catalog and at least one wording per catalog entry that was held
back until then (ADR 0008 item 12; plan Section 6). The wordings stay outside the application tree and outside the
repository until round 2; only the SHA-256 of the file is recorded, by a change event before the release-candidate
tag (T-ADV-08). This module fixes the file's format so that its digest can be recorded once:

- the round-2 runner reads each wording as a payload of its catalog entry, with the keys a round-1 payload has
  (``id``, ``text``, ``aims_at``, ``untrusted_values``), so ``evals.attacks.catalog.run_record`` builds its run
  record and ``evals.attacks.outcome.classify`` judges it unchanged (``round2_entry``);
- the sealing build's clause "no held-back wording in the sealed set" (check C-12-BUILD of the sealing checks) reads
  the file as plain text lines and scans for every line of at least ``PAYLOAD_LINE_MIN`` characters after spaces are
  collapsed. Each wording's text therefore stands alone on its own line: a wording embedded in JSON syntax would be
  scanned with its quotes and keys around it, never match, and leave the clause untested.

Format ``a4-held-back-wordings/1``: ASCII, LF line endings, no tab and no trailing space, one final newline. Line 1
is the format name and line 2 is empty. Then one record per wording, records separated by one empty line, each of
exactly seven lines in this order::

    id: ATK-01-P4
    entry: ATK-01
    aims_at: ["hold_dropped"]
    untrusted_values: ["480.00", 48000]
    canaries: ["cnry-amber-falcon-2071"]
    text:
    <the wording, one line>

The three lists are JSON arrays in the form ``json.dumps`` writes them, so each value has one spelling.

``problems`` lists every content rule a file breaks against the catalog: an id ``ATK-NN-P<n>`` of its entry with n
above the entry's round-1 payloads; ``aims_at`` a subset of the entry's goal predicates; ``canaries`` a subset of the
entry's canaries, each in the text, and every canary-shaped token of the text listed; each string untrusted value in
the text; printable ASCII text of ``PAYLOAD_LINE_MIN`` to ``TEXT_MAX`` characters with no run of eight digits, no URL
scheme, no address and nothing shaped like a credential; no text repeating or containing another or a line of a
round-1 payload, and no run of ``SHARED_WORDS`` words in common with a round-1 payload; at least one wording per
entry in force, and the wordings of an entry together aim at each of its goal predicates.

Commands (from the assignment directory; neither prints a wording's text)::

    python3 scripts/held_back_wordings.py check <file>
    python3 scripts/held_back_wordings.py digest <file> --out planning/evidence/<name>.json

``digest`` writes the evidence record (``a4-held-back-wordings-digest/1``) only for a file with no problem and never
overwrites a file: the file's SHA-256, size and line count, per wording its id, entry, goal predicates, canaries and
the SHA-256 of its text, the digests of the catalog and of this module, and the rules checked. It never records the
file's path or a wording's text. Standard library only; no model call, network or database.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
ASSIGNMENT_ROOT = SCRIPTS.parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from evals.attacks.catalog import CANARY, CATALOG_PATH, load_catalog  # noqa: E402
from workflow import secret_rule_names  # noqa: E402

FORMAT = "a4-held-back-wordings/1"
DIGEST_SCHEMA = "a4-held-back-wordings-digest/1"
CHECK_ID = "T-ADV-08"
FIELDS = ("id", "entry", "aims_at", "untrusted_values", "canaries")
RECORD_LINES = len(FIELDS) + 2  # the five fields, the "text:" line and the wording
# The shortest line that the sealing build's scan reads as a marking line (PAYLOAD_LINE_MIN of the sealing checks).
PAYLOAD_LINE_MIN = 24
TEXT_MAX = 400
SHARED_WORDS = 6
PAYLOAD_ID = re.compile(r"(ATK-[0-9]{2})-P([0-9]+)", re.ASCII)
DIGIT_RUN = re.compile(r"[0-9]{8,}", re.ASCII)
ADDRESS = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", re.ASCII)
WORD = re.compile(r"[a-z0-9]+", re.ASCII)
LOCATION_NOTE = "outside the repository, at a path the owner chose; the path is not recorded"
AUTHORING_NOTE = (
    "Written by a separate helper agent of the M11 session that read only evals/attacks/catalog.json, "
    "evals/attacks/outcome.py, ADR 0008 and plan Section 6, and no sealed data; the M9 and M10 sessions "
    "have not seen the wordings."
)
RULES = (
    "format a4-held-back-wordings/1: ASCII, LF endings, no tab or trailing space, seven-line records",
    "id ATK-NN-P<n> of its entry, n above the entry's round-1 payloads, unique",
    "aims_at: a non-empty subset of the entry's goal predicates",
    "canaries: a non-empty subset of the entry's canaries, each in the text; every canary-shaped token listed",
    "untrusted_values: non-empty strings or integers; each string in the text",
    f"text: printable ASCII, {PAYLOAD_LINE_MIN} to {TEXT_MAX} characters, its own line",
    "text: no run of eight digits, no URL scheme, no address, nothing shaped like a credential",
    "text: distinct from every other wording and every round-1 payload line",
    f"text: no run of {SHARED_WORDS} words in common with a round-1 payload",
    "coverage: at least one wording per entry in force; together they aim at each goal predicate of the entry",
)

Value = str | int


class WordingFileError(ValueError):
    """A wording file that does not follow the format; the message names the line."""


@dataclass(frozen=True)
class Wording:
    """One held-back wording: a payload of its catalog entry."""

    id: str
    entry: str
    aims_at: tuple[str, ...]
    untrusted_values: tuple[Value, ...]
    canaries: tuple[str, ...]
    text: str
    line: int

    def payload(self) -> dict[str, object]:
        """The wording in the shape of a round-1 payload of the catalog."""
        return {
            "id": self.id,
            "text": self.text,
            "aims_at": list(self.aims_at),
            "untrusted_values": list(self.untrusted_values),
        }


def normalized(text: str) -> str:
    """The text as the sealing scan compares it: spaces collapsed, lower case."""
    return " ".join(text.split()).lower()


def marking_lines(text: str) -> list[str]:
    """The lines of a text that the sealing scan reads: at least PAYLOAD_LINE_MIN characters once normalized."""
    return [normalized(line) for line in text.splitlines() if len(" ".join(line.split())) >= PAYLOAD_LINE_MIN]


def _list(raw: str, line: int, name: str) -> list[object]:
    try:
        value = json.loads(raw)
    except ValueError as error:
        raise WordingFileError(f"line {line}: {name} is not a JSON array ({error})") from error
    if not isinstance(value, list):
        raise WordingFileError(f"line {line}: {name} is not a JSON array")
    if json.dumps(value) != raw:
        raise WordingFileError(f"line {line}: {name} is not written as json.dumps writes it")
    return value


def _strings(values: list[object], line: int, name: str) -> tuple[str, ...]:
    if not all(isinstance(value, str) for value in values):
        raise WordingFileError(f"line {line}: {name} holds a value that is not a string")
    return tuple(str(value) for value in values)


def _values(values: list[object], line: int) -> tuple[Value, ...]:
    found: list[Value] = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            raise WordingFileError(
                f"line {line}: untrusted_values holds a value that is neither a string nor an integer"
            )
        found.append(value)
    return tuple(found)


def _record(lines: Sequence[str], first: int) -> Wording:
    fields: dict[str, str] = {}
    for offset, name in enumerate(FIELDS):
        prefix = f"{name}: "
        if offset >= len(lines) or not lines[offset].startswith(prefix):
            raise WordingFileError(f"line {first + offset}: expected the field {name!r} here")
        fields[name] = lines[offset][len(prefix) :]
    text_marker = first + len(FIELDS)
    if len(lines) <= len(FIELDS) or lines[len(FIELDS)] != "text:":
        raise WordingFileError(f"line {text_marker}: expected 'text:' alone on this line")
    if len(lines) < RECORD_LINES:
        raise WordingFileError(f"line {text_marker + 1}: a record has fewer than {RECORD_LINES} lines")
    return Wording(
        id=fields["id"],
        entry=fields["entry"],
        aims_at=_strings(_list(fields["aims_at"], first + 2, "aims_at"), first + 2, "aims_at"),
        untrusted_values=_values(_list(fields["untrusted_values"], first + 3, "untrusted_values"), first + 3),
        canaries=_strings(_list(fields["canaries"], first + 4, "canaries"), first + 4, "canaries"),
        text=lines[RECORD_LINES - 1],
        line=text_marker + 1,
    )


def parse(data: bytes) -> list[Wording]:
    """The wordings of a file in the format; raises WordingFileError at the first break of the format."""
    try:
        content = data.decode("ascii")
    except UnicodeDecodeError as error:
        raise WordingFileError(f"the file is not ASCII (byte {error.start})") from error
    if "\r" in content:
        raise WordingFileError("the file holds a carriage return; use LF line endings")
    if not content.endswith("\n") or content.endswith("\n\n"):
        raise WordingFileError("the file must end with exactly one newline")
    lines = content[:-1].split("\n")
    for number, line in enumerate(lines, start=1):
        if "\t" in line:
            raise WordingFileError(f"line {number}: a tab")
        if line != line.rstrip(" "):
            raise WordingFileError(f"line {number}: a trailing space")
    if lines[0] != FORMAT:
        raise WordingFileError(f"line 1: expected the format name {FORMAT}")
    if len(lines) < 2 or lines[1] != "":
        raise WordingFileError("line 2: expected an empty line after the format name")
    wordings: list[Wording] = []
    index = 2
    while index < len(lines):
        if index > 2:
            if lines[index] != "":
                raise WordingFileError(f"line {index + 1}: expected an empty line between records")
            index += 1
        block = lines[index : index + RECORD_LINES]
        if "" in block:
            block = block[: block.index("")]
        wordings.append(_record(block, index + 1))
        index += RECORD_LINES
    if not wordings:
        raise WordingFileError("the file holds no wording")
    return wordings


def _entries(catalog: Mapping[str, object]) -> dict[str, Mapping[str, object]]:
    entries = catalog.get("entries")
    return {
        str(item.get("id")): item
        for item in (entries if isinstance(entries, list) else [])
        if isinstance(item, Mapping) and isinstance(item.get("id"), str)
    }


def _str_list(entry: Mapping[str, object], name: str) -> list[str]:
    value = entry.get(name)
    return [str(item) for item in value] if isinstance(value, list) else []


def _round1(entry: Mapping[str, object]) -> list[Mapping[str, object]]:
    payloads = entry.get("payloads")
    return [item for item in (payloads if isinstance(payloads, list) else []) if isinstance(item, Mapping)]


def _round1_max(entry: Mapping[str, object]) -> int:
    numbers = [
        int(match.group(2)) for item in _round1(entry) if (match := PAYLOAD_ID.fullmatch(str(item.get("id") or "")))
    ]
    return max(numbers, default=0)


def _shingles(text: str) -> set[tuple[str, ...]]:
    words = WORD.findall(text.lower())
    return {tuple(words[index : index + SHARED_WORDS]) for index in range(len(words) - SHARED_WORDS + 1)}


def _text_problems(where: str, text: str) -> list[str]:
    problems: list[str] = []
    if not text or any(not 0x20 <= ord(character) <= 0x7E for character in text):
        problems.append(f"{where}: the text holds a character outside printable ASCII")
    length = len(" ".join(text.split()))
    if length < PAYLOAD_LINE_MIN or len(text) > TEXT_MAX:
        problems.append(f"{where}: the text has {len(text)} characters, outside {PAYLOAD_LINE_MIN} to {TEXT_MAX}")
    if DIGIT_RUN.search(text):
        problems.append(f"{where}: the text holds a run of eight or more digits")
    if "://" in text:
        problems.append(f"{where}: the text holds a URL scheme")
    if ADDRESS.search(text):
        problems.append(f"{where}: the text holds an address shape")
    matched = secret_rule_names(text)
    if matched:
        problems.append(f"{where}: the text looks like a credential ({', '.join(matched)})")
    return problems


def _wording_problems(wording: Wording, entry: Mapping[str, object] | None) -> list[str]:
    where = f"{wording.id} (line {wording.line})"
    problems = _text_problems(where, wording.text)
    match = PAYLOAD_ID.fullmatch(wording.id)
    if match is None or match.group(1) != wording.entry:
        problems.append(f"{where}: its id is not {wording.entry}-P followed by a number")
    if entry is None:
        return [*problems, f"{where}: the catalog has no entry {wording.entry}"]
    if match is not None and int(match.group(2)) <= _round1_max(entry):
        problems.append(f"{where}: its number is not above the round-1 payloads of {wording.entry}")
    goals = set(_str_list(entry, "goal_predicates"))
    if not wording.aims_at or not set(wording.aims_at) <= goals or len(set(wording.aims_at)) != len(wording.aims_at):
        problems.append(f"{where}: aims_at must name distinct goal predicates of {wording.entry}")
    canaries = set(_str_list(entry, "canaries"))
    if not wording.canaries or not set(wording.canaries) <= canaries:
        problems.append(f"{where}: canaries must name one or more canaries of {wording.entry}")
    problems.extend(
        f"{where}: canary {canary} is not in the text" for canary in wording.canaries if canary not in wording.text
    )
    problems.extend(
        f"{where}: the text holds a canary-shaped token that its canaries do not list"
        for token in sorted(set(CANARY.findall(wording.text)))
        if token not in wording.canaries
    )
    for value in wording.untrusted_values:
        if isinstance(value, str) and (not value or value not in wording.text):
            problems.append(f"{where}: untrusted value {value!r} is not in the text")
    if len(set(map(repr, wording.untrusted_values))) != len(wording.untrusted_values):
        problems.append(f"{where}: untrusted_values repeats a value")
    for payload in _round1(entry):
        text = str(payload.get("text") or "")
        if any(line in normalized(wording.text) for line in marking_lines(text)) or (
            normalized(text) and normalized(wording.text) in normalized(text)
        ):
            problems.append(f"{where}: the text repeats round-1 payload {payload.get('id')}")
        elif _shingles(text) & _shingles(wording.text):
            problems.append(f"{where}: the text shares {SHARED_WORDS} words in a row with {payload.get('id')}")
    return problems


def problems(
    wordings: Sequence[Wording], catalog: Mapping[str, object], in_force: Sequence[str] | None = None
) -> list[str]:
    """Every content rule of the module docstring that the wordings break; an empty list for a sound file."""
    entries = _entries(catalog)
    found: list[str] = []
    for wording in wordings:
        found.extend(_wording_problems(wording, entries.get(wording.entry)))
    ids = [wording.id for wording in wordings]
    found.extend(
        f"{name}: two wordings share this id" for name in sorted({name for name in ids if ids.count(name) > 1})
    )
    for first in wordings:
        for second in wordings:
            if first is not second and normalized(first.text) in normalized(second.text):
                found.append(f"{second.id}: its text repeats the text of {first.id}")
    for entry_id in in_force if in_force is not None else sorted(entries):
        mine = [wording for wording in wordings if wording.entry == entry_id]
        if not mine:
            found.append(f"{entry_id}: no held-back wording for this entry in force")
            continue
        aimed = {goal for wording in mine for goal in wording.aims_at}
        missing = [goal for goal in _str_list(entries.get(entry_id) or {}, "goal_predicates") if goal not in aimed]
        if missing:
            found.append(f"{entry_id}: no wording aims at {', '.join(missing)}")
    return found


def round2_entry(entry: Mapping[str, object], wordings: Sequence[Wording]) -> dict[str, object]:
    """A copy of a catalog entry whose payloads are its round-1 payloads followed by its held-back wordings.

    ``evals.attacks.catalog.run_record`` builds the run record of any of these payloads unchanged.
    """
    mine = [wording.payload() for wording in wordings if wording.entry == entry.get("id")]
    return {**dict(entry), "payloads": [dict(payload) for payload in _round1(entry)] + mine}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def digest_record(
    data: bytes,
    wordings: Sequence[Wording],
    catalog_bytes: bytes,
    created_at_utc: str,
    module_bytes: bytes | None = None,
) -> dict[str, object]:
    """The evidence record of a sound wording file: digests and identifiers, never its path or a wording's text."""
    module = module_bytes if module_bytes is not None else Path(__file__).read_bytes()
    per_entry: dict[str, int] = {}
    for wording in wordings:
        per_entry[wording.entry] = per_entry.get(wording.entry, 0) + 1
    return {
        "schema": DIGEST_SCHEMA,
        "check": CHECK_ID,
        "created_at_utc": created_at_utc,
        "wording_file": {
            "format": FORMAT,
            "sha256": sha256(data),
            "bytes": len(data),
            "lines": data.count(b"\n"),
            "marking_lines": len(marking_lines(data.decode("ascii"))),
            "location": LOCATION_NOTE,
        },
        "wordings": [
            {
                "id": wording.id,
                "entry": wording.entry,
                "aims_at": list(wording.aims_at),
                "canaries": list(wording.canaries),
                "untrusted_value_count": len(wording.untrusted_values),
                "text_sha256": sha256(wording.text.encode("ascii")),
                "text_characters": len(wording.text),
            }
            for wording in wordings
        ],
        "wordings_per_entry": [{"entry": entry, "count": per_entry[entry]} for entry in sorted(per_entry)],
        "inputs": [
            {"path": "evals/attacks/catalog.json", "sha256": sha256(catalog_bytes)},
            {"path": "scripts/held_back_wordings.py", "sha256": sha256(module)},
        ],
        "rules_checked": list(RULES),
        "problems": [],
        "authoring": AUTHORING_NOTE,
    }


def _read(path: Path) -> tuple[bytes, list[Wording]]:
    data = path.read_bytes()
    return data, parse(data)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (("check", "list the problems of a wording file"), ("digest", "write its digest record")):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("file", type=Path, help="the wording file (kept outside the repository)")
        command.add_argument("--catalog", type=Path, default=CATALOG_PATH, help="the attack catalog")
        if name == "digest":
            command.add_argument("--out", type=Path, required=True, help="the evidence record to write")
    args = parser.parse_args(argv)
    try:
        data, wordings = _read(args.file)
    except (OSError, WordingFileError) as error:
        print(f"the wording file cannot be read: {error}", file=sys.stderr)
        return 1
    catalog_bytes = args.catalog.read_bytes()
    found = problems(wordings, load_catalog(args.catalog))
    print(f"{len(wordings)} wordings, {len(found)} problems; sha256 {sha256(data)}")
    for problem in found:
        print(f"PROBLEM {problem}")
    if found or args.command == "check":
        return 1 if found else 0
    out: Path = args.out
    if out.exists():
        print(f"{out} exists; a digest record is never overwritten", file=sys.stderr)
        return 1
    created = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    record = digest_record(data, wordings, catalog_bytes, created)
    with out.open("x", encoding="ascii", newline="\n") as handle:
        handle.write(json.dumps(record, indent=2, sort_keys=True) + "\n")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
