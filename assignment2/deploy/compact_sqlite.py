"""Compact the generated SQLite files before they are copied into the image (M7 J1).

    python3 deploy/compact_sqlite.py --check   # exit 1 if a file has free pages
    python3 deploy/compact_sqlite.py           # VACUUM INTO a copy, verify, replace

Free pages can keep fragments of deleted rows that a scan of live values never reads,
and they make the image larger (the M7 gate measured 7,002 free pages of 39,383 in
`chroma.sqlite3`). For each file, `VACUUM INTO` writes a compacted copy; the copy
replaces the file only if `PRAGMA integrity_check` is `ok`, it has no free pages, and
every ordinary table holds exactly the same rows, rowids included (a digest of
`SELECT rowid, *` in rowid order per table; virtual tables are covered by their shadow
tables). Nothing else is changed. Standard library only, so `deploy.sh` can run it
before any dependency is installed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
FILES = ("chroma_index/chroma.sqlite3", "data/generated/peps.sqlite")
SIDECARS = ("-wal", "-shm", "-journal")


def connect(path: Path, *, read_only: bool) -> sqlite3.Connection:
    mode = "ro" if read_only else "rw"
    return sqlite3.connect(f"file:{quote(str(path.resolve()))}?mode={mode}", uri=True)


@dataclass(frozen=True)
class Facts:
    page_count: int
    freelist_count: int
    tables: dict[str, str]


def facts(path: Path) -> Facts:
    """Page counts and a per-table content digest, read-only."""
    connection = connect(path, read_only=True)
    try:
        pages = connection.execute("PRAGMA page_count").fetchone()[0]
        free = connection.execute("PRAGMA freelist_count").fetchone()[0]
        tables = connection.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'table' ORDER BY name"
        ).fetchall()
        digests: dict[str, str] = {}
        for name, sql in tables:
            if str(sql or "").upper().startswith("CREATE VIRTUAL TABLE"):
                continue
            quoted = '"' + str(name).replace('"', '""') + '"'
            without_rowid = "WITHOUT ROWID" in str(sql or "").upper()
            select = (
                f"SELECT * FROM {quoted}"
                if without_rowid
                else (f"SELECT rowid, * FROM {quoted} ORDER BY rowid")
            )
            rows = connection.execute(select).fetchall()
            if without_rowid:
                rows.sort(key=repr)
            digest = hashlib.sha256()
            for row in rows:
                digest.update(repr(row).encode("utf-8", "backslashreplace"))
            digests[str(name)] = f"{len(rows)}:{digest.hexdigest()}"
    finally:
        connection.close()
    return Facts(int(pages), int(free), digests)


def compact(path: Path, root: Path) -> dict[str, object]:
    """VACUUM INTO a sibling copy, verify it, then replace the file atomically."""
    before = facts(path)
    result: dict[str, object] = {
        "file": path.relative_to(root).as_posix(),
        "before_pages": before.page_count,
        "before_free": before.freelist_count,
    }
    if before.freelist_count == 0:
        return {**result, "action": "already compact"}
    for suffix in SIDECARS:
        if Path(str(path) + suffix).exists():
            return {
                **result,
                "action": "refused",
                "reason": f"{suffix} file present (database in use)",
            }
    target = path.with_name(path.name + ".compact")
    if target.exists():
        target.unlink()
    connection = connect(path, read_only=True)
    try:
        connection.execute("VACUUM INTO ?", (str(target),))
    finally:
        connection.close()
    check = connect(target, read_only=True)
    try:
        integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        check.close()
    after = facts(target)
    problems = []
    if integrity != "ok":
        problems.append("integrity_check failed")
    if after.freelist_count != 0:
        problems.append("the copy still has free pages")
    if after.tables != before.tables:
        problems.append("table contents differ")
    if problems:
        target.unlink()
        return {**result, "action": "refused", "reason": "; ".join(problems)}
    os.replace(target, path)
    return {
        **result,
        "action": "compacted",
        "after_pages": after.page_count,
        "after_free": 0,
        "tables_verified": len(after.tables),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="report only; exit 1 on free pages")
    parser.add_argument("--root", type=Path, default=ROOT, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    root = args.root.resolve()
    failed = False
    for name in FILES:
        path = root / name
        if not path.is_file():
            print(json.dumps({"file": name, "action": "missing"}))
            failed = True
            continue
        try:
            if args.check:
                found = facts(path)
                row = {
                    "file": name,
                    "page_count": found.page_count,
                    "freelist_count": found.freelist_count,
                }
                failed = failed or found.freelist_count != 0
            else:
                row = compact(path, root)
                failed = failed or row["action"] in ("refused",)
        except sqlite3.Error as error:
            row = {"file": name, "action": "error", "error": type(error).__name__}
            failed = True
        print(json.dumps(row))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
