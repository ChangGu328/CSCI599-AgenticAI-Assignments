"""The migration job of the deploy (deploy/migrate.py) on a fresh database of the test server.

The job runs as it runs in the migrate container, with the administrator of A4_TEST_DATABASE_URL:
it creates a uniquely named database, bootstraps it, sets the five roles' passwords, seals the
other databases, applies the schema files with the checkpointer's setup, the grants, a world (the
fixture world, for speed), the embeddings of its chunks (with the labelled test embedder; the pinned
model's weights are not needed here) and the fixture sign-in users of
deploy/compose/fixture-users.json. Then: the catalog equals the privilege model of db/grants.py (0
differences); a second run, as on a kept Compose volume, keeps the schema, the world and the
embeddings and refreshes the users; an embedder that cannot be loaded is reported and the job goes
on; a database that lacks a
table of the schema files stops the job with a message that names the table; the JSON line that
main() prints holds no password.

The role passwords are synthetic unless A4_TEST_ROLE_PASSWORD_DIR names the local secrets of the
server's own stack, whose passwords the job then sets again unchanged; locally and in CI the roles
authenticate by trust, so the passwords the job sets change nothing there. The database is dropped
at the end, also when a step fails. Skipped without A4_TEST_DATABASE_URL, psycopg or the
checkpointer; with A4_REQUIRE_DATABASE=1 that is a failure, as in tests/test_db_live.py.

Checks: T-DEP-09, T-SAFE-22
"""

from __future__ import annotations

import contextlib
import dataclasses
import importlib
import io
import json
import os
import secrets
import sys
import unittest
import urllib.parse
from pathlib import Path
from typing import Any, ClassVar, NoReturn
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))
sys.path.insert(0, str(ASSIGNMENT_ROOT / "src"))

from db import apply, catalog, grants  # noqa: E402
from deploy import migrate, seed_users  # noqa: E402
from desk.embedding.testing import TEST_LABEL, HashingTestEmbedder  # noqa: E402

URL_VARIABLE = "A4_TEST_DATABASE_URL"
REQUIRE_VARIABLE = "A4_REQUIRE_DATABASE"
PASSWORD_DIR_VARIABLE = "A4_TEST_ROLE_PASSWORD_DIR"
FIXTURE_WORLD = ASSIGNMENT_ROOT / "tests" / "fixtures" / "db_world"
FIXTURE_USERS = ASSIGNMENT_ROOT / "deploy" / "compose" / "fixture-users.json"


def unavailable(reason: str) -> NoReturn:
    if os.environ.get(REQUIRE_VARIABLE) == "1":
        raise AssertionError(f"{reason}; {REQUIRE_VARIABLE} is 1, so the database test may not be skipped")
    raise unittest.SkipTest(reason)


def role_passwords() -> dict[str, str]:
    directory = os.environ.get(PASSWORD_DIR_VARIABLE, "")
    if directory:
        return {
            role: (Path(directory) / f"db_{role}_password").read_text(encoding="ascii").strip()
            for role in migrate.ROLE_PASSWORDS
        }
    return {role: f"synthetic-{role}-password" for role in migrate.ROLE_PASSWORDS}


def settings_for(url: str, database: str) -> migrate.Settings:
    """The job's settings for the server of url: its administrator, host and port, and a new database."""
    parts = urllib.parse.urlsplit(url)
    return migrate.Settings(
        admin_user=apply.user_name(url),
        admin_password=urllib.parse.unquote(parts.password or "") or "trust-authentication-unused",
        database=database,
        host=parts.hostname or "127.0.0.1",
        port=parts.port or migrate.DEFAULT_PORT,
        role_passwords=role_passwords(),
        world="fixture",
        users=FIXTURE_USERS.read_text(encoding="ascii"),
    )


class MigrationJobTests(unittest.TestCase):
    admin_url: ClassVar[str]
    name: ClassVar[str]
    settings: ClassVar[migrate.Settings]
    first: ClassVar[dict[str, Any]]
    second: ClassVar[dict[str, Any]]

    @classmethod
    def setUpClass(cls) -> None:
        url = os.environ.get(URL_VARIABLE, "")
        if not url:
            unavailable(f"{URL_VARIABLE} is not set")
        for module in ("psycopg", "langgraph.checkpoint.postgres"):
            try:
                importlib.import_module(module)
            except ImportError as error:
                unavailable(f"{module} cannot be imported ({error})")
        cls.admin_url = url
        cls.name = apply.FRESH_PREFIX + secrets.token_hex(6)
        cls.addClassCleanup(apply.drop_database, url, cls.name)
        cls.settings = settings_for(url, cls.name)
        cls.first = migrate.run_migration(cls.settings, FIXTURE_WORLD, load_embedder=HashingTestEmbedder)
        cls.second = migrate.run_migration(cls.settings, FIXTURE_WORLD, load_embedder=HashingTestEmbedder)

    def database_url(self) -> str:
        return apply.database_url(self.admin_url, self.name)

    def test_the_first_run_builds_the_database_with_every_step(self) -> None:
        first = self.first
        self.assertEqual((first["database"], first["schema"]), ("created", "created"))
        self.assertEqual(first["passwords_set"], list(migrate.ROLE_PASSWORDS))
        self.assertEqual(first["checkpointer"]["tables"], apply.checkpoint_tables())
        self.assertEqual(first["checkpointer"]["role"], grants.MIGRATION_ROLE)
        lines = {
            path.name.removesuffix(".jsonl"): path.read_bytes().count(b"\n")
            for path in (FIXTURE_WORLD / "tables").glob("*.jsonl")
        }
        self.assertEqual(first["world"]["load"], lines)
        self.assertEqual(first["users"], {"cases.clerk_users": 1, "approvals.controller_users": 1})
        self.assertIn("refused", first["seal"])

    def test_the_first_run_embeds_every_chunk_and_the_second_keeps_them(self) -> None:
        chunks = (FIXTURE_WORLD / "tables" / "kb.chunks.jsonl").read_bytes().count(b"\n")
        self.assertEqual(
            self.first["embeddings"],
            {
                "state": "embedded",
                "role": grants.MIGRATION_ROLE,
                "chunks": chunks,
                "dimension": HashingTestEmbedder().dimension,
                "embedding_model": TEST_LABEL,
            },
        )
        self.assertEqual(self.second["embeddings"], {"state": "kept", "chunks": chunks, "embedding_model": TEST_LABEL})
        with apply.connect(self.database_url()) as conn:
            row = conn.execute(
                "SELECT count(*) FILTER (WHERE embedding IS NULL), count(DISTINCT embedding_model) FROM kb.chunks"
            ).fetchone()
        self.assertEqual(tuple(row or ()), (0, 1))

    def test_an_embedder_that_cannot_be_loaded_is_reported_and_the_job_goes_on(self) -> None:
        def unavailable_embedder() -> HashingTestEmbedder:
            raise migrate.EmbedderUnavailableError("no directory holds the pinned weights")

        summary = migrate.run_migration(self.settings, FIXTURE_WORLD, load_embedder=unavailable_embedder)
        self.assertEqual(
            summary["embeddings"], {"state": "unavailable", "reason": "no directory holds the pinned weights"}
        )
        self.assertEqual(summary["users"], {"cases.clerk_users": 1, "approvals.controller_users": 1})

    def test_the_catalog_equals_the_privilege_model(self) -> None:
        with apply.connect(self.database_url()) as conn:
            report = catalog.compare(conn, administrator=apply.user_name(self.admin_url))
        self.assertEqual(report["differences"], 0, json.dumps(report, indent=2, sort_keys=True))

    def test_a_second_run_keeps_the_schema_and_the_world_and_refreshes_the_users(self) -> None:
        second = self.second
        self.assertEqual((second["database"], second["schema"]), ("kept", "kept"))
        self.assertEqual(second["world"]["load"], "kept")
        self.assertEqual(second["checkpointer"]["migrations_applied"], self.first["checkpointer"]["migrations_applied"])
        self.assertEqual(second["users"], {"cases.clerk_users": 1, "approvals.controller_users": 1})

    def test_the_fixture_users_hold_the_committed_hashes_and_only_their_service_reads_them(self) -> None:
        committed = {user.username: user.password_hash for user in seed_users.parse_users(FIXTURE_USERS.read_text())}
        with apply.connect(self.database_url()) as conn:
            rows = conn.execute(
                "SELECT username, password_hash, active FROM cases.clerk_users UNION ALL "
                "SELECT username, password_hash, active FROM approvals.controller_users"
            ).fetchall()
            readable = conn.execute(
                "SELECT pg_catalog.has_table_privilege('eval_ro', 'cases.clerk_users', 'SELECT'), "
                "pg_catalog.has_table_privilege('desk_rw', 'cases.clerk_users', 'SELECT'), "
                "pg_catalog.has_table_privilege('gate_rw', 'approvals.controller_users', 'SELECT')"
            ).fetchone()
        self.assertEqual(
            {str(name): (str(stored), bool(active)) for name, stored, active in rows},
            {name: (stored, True) for name, stored in committed.items()},
        )
        self.assertEqual(tuple(readable or ()), (False, True, True))

    def test_a_database_without_a_table_of_the_schema_files_stops_the_job(self) -> None:
        migrator = apply.login_url(self.database_url(), grants.MIGRATION_ROLE, self.settings.role_passwords)
        with apply.connect(migrator) as conn:
            conn.execute("ALTER TABLE cases.invoice_uploads RENAME TO invoice_uploads_old")
        try:
            with self.assertRaises(migrate.MigrationError) as raised:
                migrate.run_migration(self.settings, FIXTURE_WORLD)
            self.assertIn("cases.invoice_uploads", str(raised.exception))
        finally:
            with apply.connect(migrator) as conn:
                conn.execute("ALTER TABLE cases.invoice_uploads_old RENAME TO invoice_uploads")

    def test_a_recreating_run_drops_the_database_and_builds_it_again(self) -> None:
        name = apply.FRESH_PREFIX + secrets.token_hex(6)
        self.addCleanup(apply.drop_database, self.admin_url, name)
        settings = settings_for(self.admin_url, name)
        migrate.run_migration(settings, FIXTURE_WORLD, load_embedder=HashingTestEmbedder)
        url = apply.database_url(self.admin_url, name)
        with apply.connect(url) as conn:
            conn.execute("CREATE TABLE public.left_from_the_old_schema (x int)")
        held = apply.connect(url)
        self.addCleanup(held.close)
        recreated = dataclasses.replace(settings, recreate=True)
        summary = migrate.run_migration(recreated, FIXTURE_WORLD, load_embedder=HashingTestEmbedder)
        outcome = (summary["recreate"], summary["database"], summary["schema"])
        self.assertEqual(outcome, ("dropped", "created", "created"))
        self.assertEqual(summary["embeddings"]["state"], "embedded")
        with apply.connect(url) as conn:
            left = conn.execute("SELECT to_regclass('public.left_from_the_old_schema')").fetchone()
        self.assertEqual(tuple(left or ()), (None,))

    def test_the_printed_line_holds_no_password(self) -> None:
        settings = self.settings
        env = {
            "A4_DB_ADMIN_USER": settings.admin_user,
            "A4_DB_ADMIN_PASSWORD": settings.admin_password,
            "A4_DB_HOST": settings.host,
            "A4_DB_PORT": str(settings.port),
            "A4_DB_NAME": settings.database,
            "A4_WORLD": "dev",
            "A4_SEED_USERS": settings.users or "",
            **{migrate.ROLE_PASSWORDS[role]: value for role, value in settings.role_passwords.items()},
        }
        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(migrate, "load_pinned_embedder", HashingTestEmbedder),
            contextlib.redirect_stdout(io.StringIO()) as printed,
        ):
            status = migrate.main([])
        line = printed.getvalue()
        self.assertEqual(status, 0, line)
        record = json.loads(line)
        self.assertTrue(record["ok"])
        self.assertEqual(record["world"], {"name": "dev", "load": "kept"})
        for secret in (settings.admin_password, *settings.role_passwords.values()):
            self.assertNotIn(secret, line)
        self.assertNotIn("postgresql://", line)


if __name__ == "__main__":
    unittest.main()
