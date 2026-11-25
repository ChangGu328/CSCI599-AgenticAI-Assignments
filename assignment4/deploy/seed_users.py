"""Seeds the sign-in users, which no world package holds: cases.clerk_users and approvals.controller_users.

The input is a JSON list of objects {"table", "username", "password_hash"}, where table is
cases.clerk_users (desk's clerks) or approvals.controller_users (gate's controllers). The migration
job (deploy/migrate.py) runs the seed as the migration role after the world load. Each user is
inserted active; a user that exists gets the given hash and is made active again, so a rerun
keeps one row per user and a new hash from the owner replaces the old one.

Where the list comes from (ADR 0017, item 10; check T-SAFE-22):

- under Docker Compose, the committed file deploy/compose/fixture-users.json, whose fixture
  passwords the compose file's comments name: local values only;
- on Cloud Run, the Secret Manager secret csci599-a4-sign-in-users, which the deploy creates empty
  and the owner fills with hashes of passwords of the owner's choice; the deployed database
  therefore never holds a fixture hash, and the deployed services refuse the fixture passwords.

A hash has the format of servicekit.identity.hash_password: scrypt$N$r$p$salt$digest, with N 16384,
r 8, p 1, a 32-byte digest and urlsafe base64. deploy/ imports nothing from src/, so the format
is restated here; tests/test_deploy_seed_users.py checks that this module and servicekit agree.
No message of this module holds a hash or a password.

Write one entry offline (the password is read from standard input, never from the command line):

    python3 -m deploy.seed_users hash --table cases.clerk_users --username clerk.example
"""

from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import json
import re
import secrets
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import psycopg

USER_TABLES = ("cases.clerk_users", "approvals.controller_users")
SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
DIGEST_LENGTH = 32
SALT_LENGTH = 16
USERNAME = re.compile(r"[a-z][a-z0-9._-]{2,63}", re.ASCII)
_BASE64 = re.compile(r"[A-Za-z0-9_-]+={0,2}", re.ASCII)


class SeedError(ValueError):
    """The list of users is malformed; the message names the entry, never its hash."""


@dataclass(frozen=True)
class SeedUser:
    table: str
    username: str
    password_hash: str = field(repr=False)


def hash_password(password: str, *, salt: bytes | None = None) -> str:
    """A hash in the format of servicekit.identity.hash_password."""
    salt = salt if salt is not None else secrets.token_bytes(SALT_LENGTH)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=DIGEST_LENGTH)
    encode = base64.urlsafe_b64encode
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${encode(salt).decode()}${encode(digest).decode()}"


def well_formed(stored: str) -> bool:
    """Whether stored is a hash of the expected format and parameters (it checks no password)."""
    parts = stored.split("$")
    if len(parts) != 6 or parts[0] != "scrypt" or parts[1:4] != [str(SCRYPT_N), str(SCRYPT_R), str(SCRYPT_P)]:
        return False
    salt, digest = parts[4], parts[5]
    if not (_BASE64.fullmatch(salt) and _BASE64.fullmatch(digest)):
        return False
    try:
        return len(base64.urlsafe_b64decode(salt)) > 0 and len(base64.urlsafe_b64decode(digest)) == DIGEST_LENGTH
    except (binascii.Error, ValueError):
        return False


def parse_users(text: str) -> list[SeedUser]:
    """The users of a JSON list; SeedError names the first malformed entry by its position."""
    try:
        data = json.loads(text)
    except ValueError as error:
        raise SeedError(f"the list of users is not JSON (line {getattr(error, 'lineno', '?')})") from None
    if not isinstance(data, list):
        raise SeedError("the list of users is not a JSON list")
    users: list[SeedUser] = []
    seen: set[tuple[str, str]] = set()
    for number, entry in enumerate(data, 1):
        if not isinstance(entry, dict) or set(entry) != {"table", "username", "password_hash"}:
            raise SeedError(f"entry {number} must hold exactly table, username and password_hash")
        table, username, stored = entry["table"], entry["username"], entry["password_hash"]
        if table not in USER_TABLES:
            raise SeedError(f"entry {number}: the table must be one of {', '.join(USER_TABLES)}")
        if not isinstance(username, str) or not USERNAME.fullmatch(username):
            raise SeedError(f"entry {number}: the username must be 3 to 64 lowercase letters, digits, '.', '_', '-'")
        if not isinstance(stored, str) or not well_formed(stored):
            raise SeedError(f"entry {number} ({username}): the password hash is not of the scrypt format")
        if (table, username) in seen:
            raise SeedError(f"entry {number} ({username}): the user is listed twice for {table}")
        seen.add((table, username))
        users.append(SeedUser(table, username, stored))
    return users


def seed(conn: psycopg.Connection[Any], users: Sequence[SeedUser]) -> dict[str, int]:
    """Insert or refresh every user in one transaction; the number of users per table."""
    from psycopg import sql

    counts = dict.fromkeys(USER_TABLES, 0)
    with conn.transaction():
        for user in users:
            schema, table = user.table.split(".")
            conn.execute(
                sql.SQL(
                    "INSERT INTO {} (username, password_hash, active) VALUES (%s, %s, true) "
                    "ON CONFLICT (username) DO UPDATE SET password_hash = EXCLUDED.password_hash, active = true"
                ).format(sql.Identifier(schema, table)),
                (user.username, user.password_hash),
            )
            counts[user.table] += 1
    return counts


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m deploy.seed_users", description="Sign-in users.")
    commands = parser.add_subparsers(dest="command", required=True)
    entry = commands.add_parser("hash", help="print one entry; the password is read from standard input")
    entry.add_argument("--table", choices=USER_TABLES, required=True)
    entry.add_argument("--username", required=True)
    arguments = parser.parse_args(argv)
    if not USERNAME.fullmatch(arguments.username):
        parser.error("the username must be 3 to 64 lowercase letters, digits, '.', '_', '-'")
    password = sys.stdin.readline().rstrip("\n")
    if not password:
        print("no password on standard input", file=sys.stderr)
        return 2
    record = {"password_hash": hash_password(password), "table": arguments.table, "username": arguments.username}
    print(json.dumps(record, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
