"""Tests of the sign-in seed (deploy/seed_users.py) and of the fixture accounts of the Compose stack.

Standard library only, apart from the one test that compares the hash format with servicekit's,
which imports the application packages through tests/app_path.py and is skipped without them (a
failure with A4_REQUIRE_APP_PACKAGES=1). Nothing here opens a database: tests/test_db_migration_job.py
runs the seed on a fresh database.

Checks: T-SAFE-22
"""

from __future__ import annotations

import base64
import contextlib
import io
import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import seed_users  # noqa: E402
from deploy.cloud import commands, names  # noqa: E402

FIXTURE_FILE = ASSIGNMENT_ROOT / "deploy" / "compose" / "fixture-users.json"
COMPOSE_FILE = ASSIGNMENT_ROOT / "deploy" / "compose" / "compose.yaml"
SAMPLE = "sample-password-for-tests"  # a synthetic value of low entropy


class HashFormatTests(unittest.TestCase):
    def test_a_hash_has_the_scrypt_format_and_parameters(self) -> None:
        stored = seed_users.hash_password(SAMPLE, salt=b"sixteen-byte-sal")
        self.assertTrue(stored.startswith("scrypt$16384$8$1$"))
        self.assertTrue(seed_users.well_formed(stored))
        self.assertEqual(stored, seed_users.hash_password(SAMPLE, salt=b"sixteen-byte-sal"))
        self.assertNotEqual(seed_users.hash_password(SAMPLE), seed_users.hash_password(SAMPLE), "a random salt")

    def test_malformed_hashes_are_refused(self) -> None:
        good = seed_users.hash_password(SAMPLE, salt=b"sixteen-byte-sal")
        parts = good.split("$")
        for bad in (
            "",
            "plain",
            good.replace("scrypt", "bcrypt", 1),
            "$".join([*parts[:1], "1024", *parts[2:]]),
            "$".join([*parts[:5], "c2hvcnQ="]),
            "$".join([*parts[:4], "not base64!", parts[5]]),
            good + "$extra",
        ):
            with self.subTest(value=bad[:20]):
                self.assertFalse(seed_users.well_formed(bad))

    def test_the_format_agrees_with_servicekit_both_ways(self) -> None:
        if str(ASSIGNMENT_ROOT / "tests") not in sys.path:
            sys.path.insert(0, str(ASSIGNMENT_ROOT / "tests"))
        import app_path  # noqa: F401  (puts src/ on the path, or skips this test)

        from servicekit import identity

        salt = b"0123456789abcdef"
        self.assertEqual(seed_users.hash_password(SAMPLE, salt=salt), identity.hash_password(SAMPLE, salt=salt))
        self.assertTrue(identity.check_password(SAMPLE, seed_users.hash_password(SAMPLE)))
        self.assertFalse(identity.check_password("another-value", seed_users.hash_password(SAMPLE)))
        self.assertTrue(seed_users.well_formed(identity.hash_password(SAMPLE)))
        self.assertEqual(
            (seed_users.SCRYPT_N, seed_users.SCRYPT_R, seed_users.SCRYPT_P),
            (identity.SCRYPT_N, identity.SCRYPT_R, identity.SCRYPT_P),
        )


class ParseTests(unittest.TestCase):
    def entry(self, **changes: object) -> dict[str, object]:
        base: dict[str, object] = {
            "table": "cases.clerk_users",
            "username": "clerk.sample",
            "password_hash": seed_users.hash_password(SAMPLE, salt=b"sixteen-byte-sal"),
        }
        return {**base, **changes}

    def test_a_valid_list_parses_into_users_whose_repr_hides_the_hash(self) -> None:
        users = seed_users.parse_users(json.dumps([self.entry(), self.entry(table="approvals.controller_users")]))
        self.assertEqual([user.table for user in users], ["cases.clerk_users", "approvals.controller_users"])
        self.assertNotIn("scrypt", repr(users))

    def test_malformed_lists_are_refused_without_the_hash_in_the_message(self) -> None:
        hashed = str(self.entry()["password_hash"])
        cases = {
            "not json": ("[", "not JSON"),
            "not a list": ("{}", "not a JSON list"),
            "missing key": (json.dumps([{"table": "cases.clerk_users", "username": "clerk.a"}]), "exactly table"),
            "extra key": (json.dumps([self.entry(active=False)]), "exactly table"),
            "unknown table": (json.dumps([self.entry(table="erp.vendors")]), "the table must be one of"),
            "bad username": (json.dumps([self.entry(username="Clerk A")]), "the username"),
            "bad hash": (json.dumps([self.entry(password_hash="scrypt$1$2$3$x$y")]), "not of the scrypt format"),
            "listed twice": (json.dumps([self.entry(), self.entry()]), "listed twice"),
        }
        for label, (text, message) in cases.items():
            with self.subTest(case=label), self.assertRaises(seed_users.SeedError) as raised:
                seed_users.parse_users(text)
            self.assertIn(message, str(raised.exception))
            self.assertNotIn(hashed, str(raised.exception))

    def test_the_hash_command_reads_the_password_from_standard_input_only(self) -> None:
        with (
            mock.patch("sys.stdin", io.StringIO(SAMPLE + "\n")),
            contextlib.redirect_stdout(io.StringIO()) as printed,
        ):
            status = seed_users.main(["hash", "--table", "cases.clerk_users", "--username", "clerk.sample"])
        self.assertEqual(status, 0)
        [entry] = seed_users.parse_users("[" + printed.getvalue() + "]")
        self.assertEqual((entry.table, entry.username), ("cases.clerk_users", "clerk.sample"))
        self.assertNotIn(SAMPLE, printed.getvalue())


class FixtureAccountTests(unittest.TestCase):
    def fixture_passwords(self) -> dict[str, str]:
        """The fixture accounts and passwords that the compose file's comments name."""
        text = COMPOSE_FILE.read_text(encoding="ascii")
        found = re.findall(r"the (?:clerk|controller) ([a-z.]+) with the fixture\s+#?\s*password ([a-z-]+)", text)
        return dict(found)

    def test_the_fixture_file_holds_one_clerk_and_one_controller(self) -> None:
        users = seed_users.parse_users(FIXTURE_FILE.read_text(encoding="ascii"))
        self.assertEqual(
            {(user.table, user.username) for user in users},
            {("cases.clerk_users", "clerk.fixture"), ("approvals.controller_users", "controller.fixture")},
        )

    def test_the_fixture_passwords_in_the_compose_comments_match_the_committed_hashes(self) -> None:
        passwords = self.fixture_passwords()
        self.assertEqual(set(passwords), {"clerk.fixture", "controller.fixture"})
        for user in seed_users.parse_users(FIXTURE_FILE.read_text(encoding="ascii")):
            with self.subTest(user=user.username):
                salt = user.password_hash.split("$")[4]
                again = seed_users.hash_password(passwords[user.username], salt=base64.urlsafe_b64decode(salt))
                self.assertEqual(again, user.password_hash)
                self.assertIn("fixture", passwords[user.username], "a fixture password says what it is")

    def test_the_deployed_users_come_from_an_owner_secret_never_from_the_fixture_file(self) -> None:
        self.assertIn(names.SECRET_SIGN_IN_USERS, names.OWNER_SECRETS)
        self.assertNotIn(names.SECRET_SIGN_IN_USERS, names.GENERATED_SECRETS)
        self.assertEqual(commands.MIGRATE_SECRET_ENV["A4_SEED_USERS"], names.SECRET_SIGN_IN_USERS)
        argv = " ".join(commands.deploy_migrate_job("example-proj-123"))
        self.assertIn(f"A4_SEED_USERS={names.SECRET_SIGN_IN_USERS}:latest", argv)
        self.assertNotIn("fixture", argv)
        self.assertFalse([value for value in commands.MIGRATE_SECRET_ENV.values() if "fixture" in value])


if __name__ == "__main__":
    unittest.main()
