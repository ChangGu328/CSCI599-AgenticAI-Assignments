"""Tests of the two programs that deploy/ bakes into images: the Compose tick driver (deploy/tick.py)
and the migration runner (deploy/migrate.py). Standard library only: the tick driver sends to a
recording fake sender, and the migration runner's tests stop before it would import psycopg or
open a connection.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import threading
import unittest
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
    """The migration runner reads its settings and finds the schema files; no database is opened."""

    ENV: ClassVar[dict[str, str]] = {
        "A4_DB_USER": "migrate",
        "A4_DB_PASSWORD": "password-for-tests-1",
        "A4_DB_INSTANCE": "example-proj-123:us-central1:csci599-a4-sql",
        "A4_DB_DESK_RW_PASSWORD": "password-for-tests-2",
        "A4_DB_GATE_RW_PASSWORD": "password-for-tests-3",
    }

    def test_the_settings_use_the_cloud_sql_socket_and_the_default_database(self) -> None:
        settings, problems = migrate.read_settings(self.ENV)
        self.assertEqual(problems, [])
        assert settings is not None
        self.assertEqual(settings.host, "/cloudsql/example-proj-123:us-central1:csci599-a4-sql")
        self.assertEqual(settings.database, "countersign")
        self.assertEqual(set(settings.role_passwords), {"desk_rw", "gate_rw"})
        self.assertNotIn("password-for-tests", repr(settings))
        self.assertEqual(settings.connect_kwargs("postgres")["dbname"], "postgres")

    def test_the_compose_settings_use_host_and_port(self) -> None:
        env = {**self.ENV, "A4_DB_HOST": "db", "A4_DB_PORT": "5433", "A4_DB_NAME": "other"}
        del env["A4_DB_INSTANCE"]
        settings, _ = migrate.read_settings(env)
        assert settings is not None
        self.assertEqual((settings.host, settings.port, settings.database), ("db", 5433, "other"))

    def test_missing_settings_are_named_without_values_and_stop_the_job_before_any_connection(self) -> None:
        settings, problems = migrate.read_settings({"A4_DB_PASSWORD": "password-for-tests-1"})
        self.assertIsNone(settings)
        self.assertIn("A4_DB_USER is absent", problems)
        self.assertIn("A4_DB_DESK_RW_PASSWORD is absent", problems)
        only_password = {"A4_DB_PASSWORD": "password-for-tests-1"}
        with (
            mock.patch.dict("os.environ", only_password, clear=True),
            contextlib.redirect_stdout(io.StringIO()) as printed,
        ):
            status = migrate.main([])
        self.assertEqual(status, 2)
        line = json.loads(printed.getvalue())
        self.assertFalse(line["ok"])
        self.assertNotIn("password-for-tests", printed.getvalue())

    def test_the_schema_files_run_in_file_name_order_and_their_absence_means_waiting_for_m2(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            (base / "deploy").mkdir()
            module = base / "deploy" / "migrate.py"
            module.write_text("", encoding="ascii")
            self.assertIsNone(migrate.schema_directory(module))
            self.assertEqual(migrate.schema_files(None), [])
            (base / "db").mkdir()
            for name in ("020_grants.sql", "010_erp.sql", "notes.txt"):
                (base / "db" / name).write_text("-- synthetic\n", encoding="ascii")
            directory = migrate.schema_directory(module)
            self.assertEqual(directory, (base / "db").resolve())
            self.assertEqual([path.name for path in migrate.schema_files(directory)], ["010_erp.sql", "020_grants.sql"])
            image = base / "src" / "migrate"
            (image / "sql").mkdir(parents=True)
            self.assertEqual(migrate.schema_directory(image / "__main__.py"), (image / "sql").resolve())
        self.assertEqual(migrate.WAITING_FOR_M2, "the M2 schema files (db/*.sql)")


if __name__ == "__main__":
    unittest.main()
