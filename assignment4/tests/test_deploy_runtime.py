"""Tests of the two programs that deploy/ bakes into images: the Compose tick driver (deploy/tick.py)
and the migration job (deploy/migrate.py). Standard library only: the tick driver sends to a
recording fake sender, and the migration job's tests stop before it would import psycopg or open a
connection.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.parse
from collections.abc import Mapping
from pathlib import Path
from typing import ClassVar
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import migrate, tick  # noqa: E402

SECRET = "t" * 40  # a synthetic tick secret of low entropy, so the secret scanner reads no key here


class RecordingSender:
    """A test double for the HTTP sender: answers from a script, raises for a refused target."""

    def __init__(self, answers: Mapping[str, int | None]) -> None:
        self.answers = dict(answers)
        self.calls: list[tuple[str, dict[str, str], bytes]] = []

    def __call__(self, url: str, headers: Mapping[str, str], body: bytes) -> int:
        self.calls.append((url, dict(headers), body))
        status = self.answers.get(url)
        if status is None:
            raise ConnectionRefusedError("refused")
        return status


class TickDriverTests(unittest.TestCase):
    """The tick driver's offline part: one POST per target with the edge secret, a failed target
    logged without the secret, and the rounds go on after failures.

    Checks: T-GATE-38
    """

    def settings(self, interval: int = 60) -> tick.TickSettings:
        return tick.TickSettings(("http://desk:8080", "http://gate:8080"), interval, SECRET, ())

    def test_the_settings_are_read_with_their_limits(self) -> None:
        settings = tick.read_settings(
            {
                "A4_TICK_TARGETS": " http://desk:8080/ , http://gate:8080 ",
                "A4_TICK_INTERVAL_SECONDS": "1",
                "A4_EDGE_SECRET_TICK": SECRET,
            }
        )
        self.assertEqual(settings.targets, ("http://desk:8080", "http://gate:8080"))
        self.assertEqual(settings.interval, tick.MIN_INTERVAL)
        self.assertEqual(settings.problems, ())
        broken = tick.read_settings({"A4_TICK_TARGETS": "desk:8080", "A4_TICK_INTERVAL_SECONDS": "often"})
        self.assertEqual(broken.targets, ())
        self.assertEqual(broken.interval, tick.DEFAULT_INTERVAL)
        self.assertEqual(len(broken.problems), 3)
        self.assertNotIn(SECRET, " ".join(broken.problems))

    def test_each_round_posts_to_every_tick_endpoint_with_the_edge_secret(self) -> None:
        sender = RecordingSender({"http://desk:8080/internal/tick": 200, "http://gate:8080/internal/tick": 200})
        records = tick.tick_once(self.settings(), sender)
        self.assertEqual([url for url, _, _ in sender.calls], [record["target"] for record in records])
        for _, headers, body in sender.calls:
            self.assertEqual(headers["x-a4-edge-token"], SECRET)
            self.assertNotIn("Authorization", headers)
            self.assertEqual(body, b"{}")
        self.assertEqual([record["status"] for record in records], [200, 200])

    def test_a_refused_or_failing_target_is_logged_and_the_other_is_still_ticked(self) -> None:
        sender = RecordingSender({"http://gate:8080/internal/tick": 503})
        records = tick.tick_once(self.settings(), sender)
        self.assertEqual(len(sender.calls), 2)
        self.assertEqual(records[0]["status"], None)
        self.assertEqual(records[0]["error"], "ConnectionRefusedError")
        self.assertEqual(records[1]["status"], 503)
        self.assertNotIn(SECRET, json.dumps(records))

    def test_the_rounds_go_on_after_a_round_that_failed_everywhere(self) -> None:
        stop = threading.Event()
        rounds: list[str] = []

        def sender(url: str, headers: Mapping[str, str], body: bytes) -> int:
            rounds.append(url)
            if len(rounds) <= 2:
                raise TimeoutError("hung")
            stop.set()
            return 200

        with contextlib.redirect_stdout(io.StringIO()) as printed:
            tick.run(self.settings(interval=0), stop, sender)
        self.assertEqual(len(rounds), 4)
        lines = [json.loads(line) for line in printed.getvalue().splitlines()]
        self.assertEqual([line.get("error") for line in lines[:2]], ["TimeoutError", "TimeoutError"])
        self.assertNotIn(SECRET, printed.getvalue())


class MigrationRunnerTests(unittest.TestCase):
    """The migration job reads its settings and finds its world package; no database is opened.

    tests/test_db_migration_job.py runs the job on a database.
    """

    ENV: ClassVar[dict[str, str]] = {
        "A4_DB_ADMIN_PASSWORD": "password-for-tests-0",
        "A4_DB_INSTANCE": "example-proj-123:us-central1:csci599-a4-sql",
        "A4_DB_MIGRATOR_PASSWORD": "password-for-tests-1",
        "A4_DB_DESK_RW_PASSWORD": "password-for-tests-2",
        "A4_DB_GATE_RW_PASSWORD": "password-for-tests-3",
        "A4_DB_VENDOR_RW_PASSWORD": "password-for-tests-4",
        "A4_DB_EVAL_RO_PASSWORD": "password-for-tests-5",
    }

    def test_the_settings_use_the_cloud_sql_socket_the_default_database_and_the_administrator(self) -> None:
        settings, problems = migrate.read_settings(self.ENV)
        self.assertEqual(problems, [])
        assert settings is not None
        self.assertEqual(settings.host, "/cloudsql/example-proj-123:us-central1:csci599-a4-sql")
        self.assertEqual((settings.admin_user, settings.database, settings.world), ("postgres", "countersign", "dev"))
        self.assertEqual(set(settings.role_passwords), {"migrator", "desk_rw", "gate_rw", "vendor_rw", "eval_ro"})
        self.assertIsNone(settings.users)
        self.assertNotIn("password-for-tests", repr(settings))
        url = urllib.parse.urlsplit(settings.admin_url("postgres"))
        self.assertEqual(
            (url.scheme, url.username, url.password), ("postgresql", "postgres", self.ENV["A4_DB_ADMIN_PASSWORD"])
        )
        self.assertEqual((url.hostname, url.path), (None, "/postgres"))
        self.assertEqual(urllib.parse.parse_qs(url.query), {"host": [settings.host]})

    def test_recreating_the_database_must_name_it_and_is_off_by_default(self) -> None:
        settings, _ = migrate.read_settings(self.ENV)
        assert settings is not None
        self.assertFalse(settings.recreate)
        settings, problems = migrate.read_settings({**self.ENV, "A4_RECREATE_DATABASE": "countersign"})
        assert settings is not None, problems
        self.assertTrue(settings.recreate)
        settings, problems = migrate.read_settings({**self.ENV, "A4_RECREATE_DATABASE": "postgres"})
        self.assertIsNone(settings)
        self.assertEqual(problems, ["A4_RECREATE_DATABASE must name the application database or be unset"])

    def test_the_compose_settings_use_host_and_port(self) -> None:
        env = {**self.ENV, "A4_DB_HOST": "db", "A4_DB_PORT": "5433", "A4_DB_NAME": "other", "A4_WORLD": "demo"}
        del env["A4_DB_INSTANCE"]
        settings, _ = migrate.read_settings(env)
        assert settings is not None
        self.assertEqual(
            (settings.host, settings.port, settings.database, settings.world), ("db", 5433, "other", "demo")
        )
        url = urllib.parse.urlsplit(settings.admin_url())
        self.assertEqual((url.username, url.password), ("postgres", self.ENV["A4_DB_ADMIN_PASSWORD"]))
        self.assertEqual((url.hostname, url.port, url.path, url.query), ("db", 5433, "/other", ""))

    def test_missing_settings_are_named_without_values_and_stop_the_job_before_any_connection(self) -> None:
        settings, problems = migrate.read_settings(
            {"A4_DB_ADMIN_PASSWORD": "password-for-tests-1", "A4_DB_DESK_RW_PASSWORD": "short", "A4_WORLD": "../x"}
        )
        self.assertIsNone(settings)
        self.assertIn("neither A4_DB_INSTANCE nor A4_DB_HOST is set", problems)
        self.assertIn("A4_DB_MIGRATOR_PASSWORD is absent", problems)
        self.assertIn("A4_DB_DESK_RW_PASSWORD is shorter than 12 characters", problems)
        self.assertIn("A4_WORLD is not a world package name", problems)
        only_password = {"A4_DB_ADMIN_PASSWORD": "password-for-tests-1"}
        with (
            mock.patch.dict("os.environ", only_password, clear=True),
            contextlib.redirect_stdout(io.StringIO()) as printed,
        ):
            status = migrate.main([])
        self.assertEqual(status, 2)
        line = json.loads(printed.getvalue())
        self.assertFalse(line["ok"])
        self.assertNotIn("password-for-tests", printed.getvalue())

    def test_the_world_package_is_found_in_the_image_or_in_the_assignment(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            module = base / "deploy" / "migrate.py"
            module.parent.mkdir()
            module.write_text("", encoding="ascii")
            self.assertIsNone(migrate.world_directory("dev", module))
            (base / "evals" / "worlds" / "dev").mkdir(parents=True)
            (base / "evals" / "worlds" / "dev" / "manifest.json").write_text("{}", encoding="ascii")
            self.assertEqual(migrate.world_directory("dev", module), (base / "evals" / "worlds" / "dev").resolve())
            image = base / "src"
            (image / "deploy").mkdir(parents=True)
            (image / "migrate" / "worlds" / "dev").mkdir(parents=True)
            (image / "migrate" / "worlds" / "dev" / "manifest.json").write_text("{}", encoding="ascii")
            found = migrate.world_directory("dev", image / "deploy" / "migrate.py")
            self.assertEqual(found, (image / "migrate" / "worlds" / "dev").resolve())
        self.assertEqual(migrate.world_directory("dev"), (ASSIGNMENT_ROOT / "evals" / "worlds" / "dev").resolve())

    def test_the_job_sets_a_password_for_each_role_of_the_bootstrap(self) -> None:
        bootstrap = (ASSIGNMENT_ROOT / "db" / "bootstrap.sql").read_text(encoding="ascii")
        for role in migrate.ROLE_PASSWORDS:
            with self.subTest(role=role):
                self.assertIn(f"'{role}'", bootstrap)
        self.assertEqual(len(migrate.ROLE_PASSWORDS), 5)


if __name__ == "__main__":
    unittest.main()
