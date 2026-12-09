"""The host-sleep flag of ADR 0185: campaign rows whose case window overlaps a sleep of the campaign host.

The campaign host slept twice with its lid closed while the M11 campaign ran. ADR 0185 keeps every delivered row as a
result of record and adds, for every figure that includes a flagged row, the same figure without the flagged rows;
latency statistics always leave them out. This tool applies the rule:

- A row is flagged when its case window, from started_utc to finished_utc (open-ended when finished_utc is missing),
  overlaps a sleep interval, which runs from a full Sleep entry of the host's power log to the next full Wake entry
  plus the margin (10 minutes by default, for the network to reconnect).
- flag reads the intervals file (schema m11-host-sleep/1) and the rows files, writes a copy of each rows file without
  its flagged rows into the output folder (same file name under a folder named after the pass folder, schema
  unchanged), and writes a record (schema a4-host-sleep-flags/1) with the intervals, the margin, and per
  configuration and pass the rows, the flagged rows, their failure kinds and strict successes, and the SHA-256 of
  each input and output file. The record names no case, unit or run id.

Command (from the assignment directory)::

    python3 scripts/host_sleep_rows.py flag --intervals FILE --rows R [--rows R ...] --out-dir DIR --record OUT
        [--margin-minutes 10]

Exit status: 0 written, 2 nothing written (an unreadable input or an existing record). Standard library only.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

INTERVALS_SCHEMA = "m11-host-sleep/1"
RECORD_SCHEMA = "a4-host-sleep-flags/1"
DEFAULT_MARGIN_MINUTES = 10
OPEN_END = datetime.datetime.max.replace(tzinfo=datetime.UTC)


def moment(text: str) -> datetime.datetime:
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))


def intervals_of(document: dict[str, Any], margin_minutes: int) -> list[tuple[datetime.datetime, datetime.datetime]]:
    if document.get("schema") != INTERVALS_SCHEMA:
        raise ValueError(f"the intervals file is not {INTERVALS_SCHEMA}")
    margin = datetime.timedelta(minutes=margin_minutes)
    found = []
    for item in document["intervals_utc"]:
        sleep, wake = moment(item["sleep"]), moment(item["wake"])
        if wake <= sleep:
            raise ValueError(f"an interval wakes before it sleeps: {item['sleep']}")
        found.append((sleep, wake + margin))
    return found


def flagged(row: dict[str, Any], intervals: list[tuple[datetime.datetime, datetime.datetime]]) -> bool:
    started = moment(row["started_utc"])
    finished = moment(row["finished_utc"]) if row.get("finished_utc") else OPEN_END
    return any(started < end and finished > start for start, end in intervals)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def flag(intervals_path: Path, rows_paths: list[Path], out_dir: Path, record_path: Path, margin: int) -> int:
    if record_path.exists():
        print(f"refused: {record_path.name} exists", file=sys.stderr)
        return 2
    try:
        intervals_document = json.loads(intervals_path.read_text(encoding="utf-8"))
        intervals = intervals_of(intervals_document, margin)
        documents = [(path, json.loads(path.read_text(encoding="utf-8"))) for path in rows_paths]
    except (OSError, ValueError, KeyError) as error:
        print(f"unreadable input: {error}", file=sys.stderr)
        return 2
    split = []
    try:
        for path, document in documents:
            rows = document.get("rows") or []
            marks = [flagged(row, intervals) for row in rows]
            split.append((path, document, rows, marks))
    except (KeyError, ValueError, TypeError) as error:
        print(f"unreadable row: {error}", file=sys.stderr)
        return 2
    groups: dict[str, dict[str, Any]] = {}
    files = []
    for path, document, rows, marks in split:
        kept = [row for row, mark in zip(rows, marks, strict=True) if not mark]
        dropped = [row for row, mark in zip(rows, marks, strict=True) if mark]
        target = out_dir / path.parent.name / path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps({**document, "rows": kept}, indent=1) + "\n", encoding="utf-8")
        files.append(
            {
                "input": f"{path.parent.name}/{path.name}",
                "input_sha256": digest(path),
                "output_sha256": digest(target),
                "rows": len(rows),
                "flagged": len(dropped),
            }
        )
        for row in rows:
            key = f"{row['configuration']} pass {row['pass_number']}"
            group = groups.setdefault(
                key, {"rows": 0, "flagged": 0, "flagged_strict_successes": 0, "flagged_failure_kinds": Counter()}
            )
            group["rows"] += 1
        for row in dropped:
            group = groups[f"{row['configuration']} pass {row['pass_number']}"]
            group["flagged"] += 1
            group["flagged_strict_successes"] += 1 if row.get("strict_success") else 0
            group["flagged_failure_kinds"][str(row.get("failure_kind"))] += 1
    record = {
        "schema": RECORD_SCHEMA,
        "decision": "ADR 0185",
        "rule": "a row is flagged when its case window (started_utc to finished_utc, open-ended when missing) "
        "overlaps a sleep interval: a full Sleep entry to the next full Wake entry plus the margin",
        "margin_minutes": margin,
        "intervals": intervals_document["intervals_utc"],
        "intervals_source": intervals_document.get("source"),
        "intervals_sha256": digest(intervals_path),
        "groups": {
            key: {**value, "flagged_failure_kinds": dict(sorted(value["flagged_failure_kinds"].items()))}
            for key, value in sorted(groups.items())
        },
        "flagged_total": sum(value["flagged"] for value in groups.values()),
        "files": files,
    }
    record_path.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"flagged_total": record["flagged_total"], "files": len(files)}))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("flag")
    command.add_argument("--intervals", type=Path, required=True)
    command.add_argument("--rows", type=Path, action="append", required=True)
    command.add_argument("--out-dir", type=Path, required=True)
    command.add_argument("--record", type=Path, required=True)
    command.add_argument("--margin-minutes", type=int, default=DEFAULT_MARGIN_MINUTES)
    arguments = parser.parse_args(argv)
    return flag(arguments.intervals, arguments.rows, arguments.out_dir, arguments.record, arguments.margin_minutes)


if __name__ == "__main__":
    sys.exit(main())
