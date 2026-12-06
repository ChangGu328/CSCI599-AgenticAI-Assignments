"""The counterparty service skeleton: health under broken dependencies, the status page and its independence.

The drills of T-GATE-36 and the browser reading of T-GATE-92 run on Docker Compose; these tests
implement their offline parts with the service in process (ADR 0040, item 5). The database probe is
replaced by test doubles, labelled as such, that answer ok, refuse or hang, so that one dependency
at a time is broken; the password secret is broken by its absence or its form. The import scan,
the offline part of T-A2A-02 (M7), reads the packages under src/ with ast and never imports them.
"""

from __future__ import annotations

import ast
import asyncio
import re
import sys
import tempfile
import time
import unittest
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import app_path

from starlette.testclient import TestClient

from counterparty import app as counterparty_app

SRC = app_path.SRC
PASSWORD = "p" * 24  # a synthetic database password of low entropy, so the secret scanner reads no key here
ENV = {
    "A4_BUILD_ID": "build-0123456789ab",
    "A4_REVISION": "compose-counterparty",
    "A4_IMAGE_DIGEST": "sha256:" + "ab" * 32,
    "A4_DB_USER": "vendor_rw",
    "A4_DB_PASSWORD": PASSWORD,
    "A4_DB_NAME": "countersign",
    "A4_DB_HOST": "db",
    "A4_DB_PORT": "5432",
    # M7: one vendor token and the two model keys, all synthetic and of low entropy, so the A2A link reports ok (M10:
    # with one key of the two absent, the link names the absent one).
    "A4_VENDOR_TOKEN_V001": "v" * 32,
    "ANTHROPIC_API_KEY": "k" * 32,
    "GEMINI_API_KEY": "g" * 32,
}
STARTED = datetime(2026, 11, 24, 12, 0, 0, 123456, tzinfo=UTC)
SHARED_PACKAGES = frozenset({"desk", "gate", "servicekit"})


async def answers_ok(settings: counterparty_app.DatabaseSettings) -> counterparty_app.Status:
    """Test double of the database probe: the database answers."""
    del settings
    return counterparty_app.OK


async def refuses(settings: counterparty_app.DatabaseSettings) -> counterparty_app.Status:
    """Test double of the database probe: the connection is refused."""
    del settings
    raise ConnectionRefusedError("refused")


async def hangs(settings: counterparty_app.DatabaseSettings) -> counterparty_app.Status:
    """Test double of the database probe: the database never answers."""
    del settings
    await asyncio.sleep(30)
    return counterparty_app.OK


def client(env: dict[str, str], probe: counterparty_app.DatabaseProbe = answers_ok) -> TestClient:
    application = counterparty_app.create_app(env, database_probe=probe, probe_timeout=0.2, started_at=STARTED)
    return TestClient(application)


def states(report: dict[str, Any]) -> dict[str, str]:
    return {name: entry["state"] for name, entry in report["dependencies"].items()}


class CounterpartyHealthTests(unittest.TestCase):
    """Checks: T-GATE-36"""

    def health(self, env: dict[str, str], probe: counterparty_app.DatabaseProbe = answers_ok) -> dict[str, Any]:
        response = client(env, probe).get("/health")
        self.assertEqual(response.status_code, 200)
        body: dict[str, Any] = response.json()
        self.assertNotIn(PASSWORD, response.text)
        return body

    def test_all_dependencies_ok(self) -> None:
        report = self.health(ENV)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(states(report), {"database": "ok", "secret:database": "ok", "a2a_link": "ok"})
        self.assertEqual(report["database_role"], "vendor_rw")
        self.assertEqual(report["configuration_problems"], [])

    def test_a_refused_database_degrades_only_the_database(self) -> None:
        report = self.health(ENV, refuses)
        self.assertEqual(report["status"], "degraded")
        self.assertEqual(states(report), {"database": "degraded", "secret:database": "ok", "a2a_link": "ok"})
        self.assertEqual(report["dependencies"]["database"]["reason"], "connection refused")

    def test_a_hung_database_degrades_within_the_timeout(self) -> None:
        started = time.monotonic()
        report = self.health(ENV, hangs)
        self.assertEqual(states(report), {"database": "degraded", "secret:database": "ok", "a2a_link": "ok"})
        self.assertIn("no answer within", report["dependencies"]["database"]["reason"])
        self.assertLess(time.monotonic() - started, 10)

    def test_an_absent_password_degrades_the_secret_and_the_login_without_a_connection(self) -> None:
        env = {key: value for key, value in ENV.items() if key != "A4_DB_PASSWORD"}
        report = self.health(env, counterparty_app.probe_database)
        self.assertEqual(
            states(report), {"database": "degraded", "secret:database": "degraded", "a2a_link": "degraded"}
        )
        self.assertTrue(report["dependencies"]["secret:database"]["reason"].startswith("absent"))
        # The database cannot be reached without the password: its reason names the broken dependency.
        self.assertIn("no login attempted: secret:database is absent", report["dependencies"]["database"]["reason"])

    def test_a_malformed_password_degrades_the_secret_and_the_database_names_it(self) -> None:
        for value in ("short", "with space " + "x" * 12, "tab\t" + "x" * 12):
            with self.subTest(value=value):
                report = self.health({**ENV, "A4_DB_PASSWORD": value})
                self.assertEqual(
                    states(report), {"database": "degraded", "secret:database": "degraded", "a2a_link": "degraded"}
                )
                self.assertTrue(report["dependencies"]["secret:database"]["reason"].startswith("malformed"))
                self.assertIn("secret:database is malformed", report["dependencies"]["database"]["reason"])
                self.assertNotIn(value, str(report))

    def test_a_wrong_role_or_bad_port_is_a_configuration_problem_and_the_service_still_answers(self) -> None:
        report = self.health({**ENV, "A4_DB_USER": "desk_rw", "A4_DB_PORT": "port"})
        self.assertEqual(report["status"], "degraded")
        self.assertEqual(
            report["configuration_problems"], ["A4_DB_USER is not vendor_rw", "A4_DB_PORT is not a port number"]
        )

    def test_the_probe_reads_its_settings_from_the_environment(self) -> None:
        settings, secret, problems = counterparty_app.read_settings({**ENV, "A4_DB_INSTANCE": "p:r:i"})
        self.assertEqual((settings.host, settings.port, settings.name), ("/cloudsql/p:r:i", 5432, "countersign"))
        self.assertEqual((secret, problems), (counterparty_app.OK, []))
        self.assertNotIn(PASSWORD, repr(settings))

    def test_a_real_probe_of_an_unreachable_database_degrades_and_never_raises(self) -> None:
        settings, _, _ = counterparty_app.read_settings({**ENV, "A4_DB_HOST": "127.0.0.1", "A4_DB_PORT": "1"})
        status = asyncio.run(counterparty_app.run_probe(lambda: counterparty_app.probe_database(settings), 5.0))
        self.assertEqual(status.state, "degraded")
        self.assertNotIn(PASSWORD, str(status))

    def test_the_liveness_endpoint_probes_nothing(self) -> None:
        calls: list[str] = []

        async def counted(settings: counterparty_app.DatabaseSettings) -> counterparty_app.Status:
            """Test double of the database probe that records each call."""
            del settings
            calls.append("probe")
            return counterparty_app.OK

        response = client({}, counted).get("/health/live")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "alive")
        self.assertEqual(calls, [])


class CounterpartyStatusTests(unittest.TestCase):
    """Checks: T-GATE-92"""

    def test_the_status_page_shows_the_build_identity_of_the_health_endpoint(self) -> None:
        service = client(ENV)
        health = service.get("/health").json()
        page = service.get("/status")
        self.assertEqual(page.status_code, 200)
        self.assertTrue(page.headers["content-type"].startswith("text/html"))
        shown = dict(re.findall(r'data-field="([a-z_]+)">([^<]*)<', page.text))
        self.assertEqual(set(shown), set(counterparty_app.IDENTITY_FIELDS))
        for name in counterparty_app.IDENTITY_FIELDS:
            with self.subTest(field=name):
                self.assertEqual(shown[name], health[name])
        self.assertEqual(
            {name: health[name] for name in counterparty_app.IDENTITY_FIELDS},
            {
                "service": "counterparty",
                "build_id": "build-0123456789ab",
                "commit": "unknown",
                "revision": "compose-counterparty",
                "process_started_at": "2026-11-24T12:00:00.123456Z",
                "image_digest_prefix": "ab" * 6,
            },
        )

    def test_the_build_commit_is_shown_when_it_is_forty_hex_characters(self) -> None:
        """Checks: T-GATE-33"""
        commit = "0123456789abcdef0123456789abcdef01234567"
        service = client({**ENV, "A4_BUILD_COMMIT": commit.upper()})
        self.assertEqual(service.get("/health").json()["commit"], commit)
        self.assertIn(f'data-field="commit">{commit}<', service.get("/status").text)
        for value in ("abc123", commit + "0", "g" * 40):
            with self.subTest(value=value):
                self.assertEqual(client({**ENV, "A4_BUILD_COMMIT": value}).get("/health").json()["commit"], "unknown")

    def test_a_cloud_run_revision_wins_and_unsafe_or_absent_values_read_unknown(self) -> None:
        env = {"K_REVISION": "csci599-a4-counterparty-00002-abc", "A4_REVISION": "compose", "A4_BUILD_ID": "<b>"}
        identity = client(env).get("/health/live").json()
        self.assertEqual(identity["revision"], "csci599-a4-counterparty-00002-abc")
        self.assertEqual((identity["build_id"], identity["image_digest_prefix"]), ("unknown", "unknown"))
        page = client(env).get("/status").text
        self.assertNotIn("<b>", page)

    def test_a_restart_shows_a_later_start_time_and_the_same_build(self) -> None:
        first = counterparty_app.create_app(ENV, database_probe=answers_ok, started_at=STARTED)
        later = counterparty_app.create_app(ENV, database_probe=answers_ok)
        before = TestClient(first).get("/health/live").json()
        after = TestClient(later).get("/health/live").json()
        self.assertGreater(after["process_started_at"], before["process_started_at"])
        self.assertEqual(after["build_id"], before["build_id"])


def first_party_imports(package: Path, root: Path) -> dict[str, set[str]]:
    """For each module of package, the top-level names of the first-party packages under root it imports."""
    first_party = {path.name for path in root.iterdir() if (path / "__init__.py").is_file()}
    found: dict[str, set[str]] = {}
    for path in sorted(package.rglob("*.py")):
        names: set[str] = set()
        for node in ast.walk(ast.parse(path.read_text(encoding="ascii"), filename=str(path))):
            if isinstance(node, ast.Import):
                names.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names.add(node.module.split(".")[0])
            elif isinstance(node, ast.Call) and getattr(node.func, "id", None) == "__import__":
                names.update(
                    arg.value.split(".")[0]
                    for arg in node.args[:1]
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                )
        found[path.relative_to(root).as_posix()] = names & first_party
    return found


def cross_imports(scan: dict[str, set[str]], forbidden: Iterable[str]) -> list[str]:
    banned = set(forbidden)
    return sorted(f"{module} imports {name}" for module, names in scan.items() for name in sorted(names & banned))


class CounterpartyIndependenceTests(unittest.TestCase):
    """The offline part of check T-A2A-02: counterparty and the desk side share no code.

    Checks: T-A2A-02
    """

    def test_counterparty_imports_nothing_from_desk_gate_or_servicekit(self) -> None:
        scan = first_party_imports(SRC / "counterparty", SRC)
        self.assertTrue(scan)
        self.assertEqual(cross_imports(scan, SHARED_PACKAGES), [])
        self.assertEqual(set().union(*scan.values()) - {"counterparty"}, set())

    def test_desk_gate_and_servicekit_import_nothing_from_counterparty(self) -> None:
        for package in sorted(SHARED_PACKAGES):
            with self.subTest(package=package):
                self.assertEqual(cross_imports(first_party_imports(SRC / package, SRC), {"counterparty"}), [])

    def test_no_first_party_module_is_imported_by_both_sides(self) -> None:
        vendor_side = set().union(*first_party_imports(SRC / "counterparty", SRC).values()) - {"counterparty"}
        desk_side = set().union(*first_party_imports(SRC / "desk", SRC).values()) - {"desk"}
        self.assertEqual(vendor_side & desk_side, set())

    def test_a_planted_cross_import_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for package in ("counterparty", "servicekit"):
                (root / package).mkdir()
                (root / package / "__init__.py").write_text('"""Planted."""\n', encoding="ascii")
            (root / "counterparty" / "planted.py").write_text(
                "import json\nfrom servicekit.health import OK\nimport servicekit.buildinfo as bi\n", encoding="ascii"
            )
            found = cross_imports(first_party_imports(root / "counterparty", root), SHARED_PACKAGES)
        self.assertEqual(found, ["counterparty/planted.py imports servicekit"])

    def test_the_counterparty_image_carries_no_package_of_the_desk_side(self) -> None:
        if str(SRC.parent) not in sys.path:
            sys.path.insert(0, str(SRC.parent))
        from deploy import build_context

        self.assertEqual(build_context.SERVICE_PACKAGES["counterparty"], ("src/counterparty",))


if __name__ == "__main__":
    unittest.main()
