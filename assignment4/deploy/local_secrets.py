"""Writes the random values of the local Docker Compose secrets, one file per secret.

The files live in deploy/compose/local-secrets/, which deploy/.gitignore keeps out of Git; the
compose file reads them through its top-level `secrets:` section. They are local test values for
the containers on this machine, never the values of a deployed service. An existing file is kept,
because the database volume holds the passwords it was created with; to start again, remove the
directory and the volume together (`docker compose -f deploy/compose/compose.yaml down -v`).

The directory is created with mode 0700, so no other account on the machine can open it; each file
has mode 0644, because inside a container the non-root service user (and the database's own user)
must read the file that Compose mounts. No value is printed. The model key file is not written
here: it is the owner's own file (see the compose file). The local secrets of an earlier stack
(db_migrate_password, from before the migration role became migrator) are no longer read; the
volume of that stack belongs to its administrator `migrate` and is rebuilt with `down -v`.

Usage, from the assignment directory: python3 -m deploy.local_secrets
"""

from __future__ import annotations

import os
import secrets
import sys
from collections.abc import Sequence
from pathlib import Path

ASSIGNMENT_DIR = Path(__file__).resolve().parent.parent
DIRECTORY = ASSIGNMENT_DIR / "deploy" / "compose" / "local-secrets"
# The secrets of the compose file, other than the owner's model key file and the committed fixture
# users: the database administrator's password (the image superuser), the passwords of the five
# roles of db/bootstrap.sql, the two session secrets and the two edge secrets.
SECRET_NAMES = (
    "db_admin_password",
    "db_migrator_password",
    "db_desk_rw_password",
    "db_gate_rw_password",
    "db_vendor_rw_password",
    "db_eval_ro_password",
    "desk_session_secret",
    "gate_session_secret",
    "edge_secret_resume",
    "edge_secret_tick",
)
DIRECTORY_MODE = 0o700
FILE_MODE = 0o644


def generate() -> str:
    """43 URL-safe characters: no quote, space or newline that a reader could mangle."""
    return secrets.token_urlsafe(32)


def ensure(directory: Path = DIRECTORY, names: Sequence[str] = SECRET_NAMES) -> list[tuple[str, str]]:
    """Creates each missing secret file; returns (name, "created" or "kept") per secret."""
    directory.mkdir(parents=True, exist_ok=True)
    directory.chmod(DIRECTORY_MODE)
    outcomes = []
    for name in names:
        path = directory / name
        try:
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, FILE_MODE)
        except FileExistsError:
            outcomes.append((name, "kept"))
            continue
        with os.fdopen(descriptor, "w", encoding="ascii") as handle:
            handle.write(generate())
        path.chmod(FILE_MODE)
        outcomes.append((name, "created"))
    return outcomes


# M7: the bearer token of each vendor agent (ADR 0014), one A4_VENDOR_TOKEN_<vendor code>=<value> line per
# vendor of the dev world, in one dotenv-format file that desk and counterparty read through
# A4_VENDOR_TOKEN_FILE (the local .env form of ADR 0014; on Cloud Run one Secret Manager secret of the same
# format, made by the deploy with tokens of its own, ADR 0067).
VENDOR_TOKENS = "vendor_tokens"
VENDORS_TABLE = ASSIGNMENT_DIR / "evals" / "worlds" / "dev" / "tables" / "erp.vendors.jsonl"


def vendor_codes(table: Path = VENDORS_TABLE) -> list[str]:
    """The vendor codes of the dev world, sorted."""
    import json

    return sorted(
        str(json.loads(line)["vendor_code"]) for line in table.read_text(encoding="utf-8").splitlines() if line.strip()
    )


def ensure_vendor_tokens(directory: Path = DIRECTORY, table: Path = VENDORS_TABLE) -> tuple[str, str]:
    """Creates the vendor token file when it is missing; an existing file is kept. No value is printed."""
    directory.mkdir(parents=True, exist_ok=True)
    directory.chmod(DIRECTORY_MODE)
    path = directory / VENDOR_TOKENS
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, FILE_MODE)
    except FileExistsError:
        return VENDOR_TOKENS, "kept"
    with os.fdopen(descriptor, "w", encoding="ascii") as handle:
        handle.write("".join(f"A4_VENDOR_TOKEN_{code}={generate()}\n" for code in vendor_codes(table)))
    path.chmod(FILE_MODE)
    return VENDOR_TOKENS, "created"


def main(argv: Sequence[str] | None = None) -> int:
    del argv
    try:
        outcomes = [*ensure(), ensure_vendor_tokens()]
    except OSError as error:
        print(f"the local secrets could not be written: {type(error).__name__}", file=sys.stderr)
        return 1
    for name, outcome in outcomes:
        print(f"{outcome}: deploy/compose/local-secrets/{name}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
