"""The M8 checks of deploy/m8_seam.py against desk and gate served in process on a fresh database with the development
world (ADR 0040, item 5). The Compose run of the same functions is deploy/m8_checks.py.

The model provider and the embedder are labelled test doubles; the baseline wiring calls no model.
"""

from __future__ import annotations

import json
import os
import sys
import unittest
from contextlib import AbstractContextManager
from typing import Any, ClassVar

import app_path

if not os.environ.get("A4_TEST_DATABASE_URL"):
    if os.environ.get("A4_REQUIRE_DATABASE") == "1":
        raise RuntimeError("A4_TEST_DATABASE_URL is required (A4_REQUIRE_DATABASE=1)")
    raise unittest.SkipTest("A4_TEST_DATABASE_URL is not set: the M8 seam tests need PostgreSQL")

import test_app_m4_database as m4
import test_app_m6_seam as m6

from desk import app as desk_app
from desk.embedding.testing import HashingTestEmbedder
from desk.model_factory import ROUTES_FILE, ModelFactory, parse_routes
from servicekit.config import DatabaseSettings
from servicekit.pg import Database, PostgresTraceSink
from servicekit.redaction import Redactor
from servicekit.settings import Problems, Secret
from servicekit.trace import TraceWriter
from servicekit.trace_schema import ServiceName

sys.path.insert(0, str(app_path.SRC.parent))

from deploy import m6_seam, m8_seam


class M8SeamTest(unittest.TestCase):
    """Each test runs one check of deploy/m8_seam.py and fails with the check's criteria when it does not pass."""

    stack: ClassVar[m6_seam.Stack]
    database: ClassVar[str]
    url: ClassVar[str]
    servers: ClassVar[list[Any]]

    @classmethod
    def setUpClass(cls) -> None:
        m6.M6SeamTest.setUpClass.__func__(cls)  # type: ignore[attr-defined]

    @classmethod
    def tearDownClass(cls) -> None:
        m6.M6SeamTest.tearDownClass.__func__(cls)  # type: ignore[attr-defined]

    @classmethod
    def admin(cls) -> AbstractContextManager[Any]:
        found: AbstractContextManager[Any] = m6.M6SeamTest.admin.__func__(cls)  # type: ignore[attr-defined]
        return found

    @classmethod
    def role(cls, name: str) -> AbstractContextManager[Any]:
        found: AbstractContextManager[Any] = m6.M6SeamTest.role.__func__(cls, name)  # type: ignore[attr-defined]
        return found

    def passes(self, found: dict[str, Any]) -> None:
        failed = [criterion for criterion in found["criteria"] if not criterion["pass"]]
        self.assertTrue(found["pass"], json.dumps(failed, indent=1, default=str)[:6000])

    def run_check(self, name: str) -> None:
        with m6_seam.session(self.stack.gate_url, self.stack.controllers[0]) as gate:
            self.passes(m8_seam.CHECKS[name](self.stack, m8_seam.HttpPages(gate)))

    def test_t_mem_07_desk_reads_the_trusted_tables_and_inserts_claims(self) -> None:
        """Checks: T-MEM-07"""
        self.run_check("T-MEM-07")

    def test_t_mem_11_preferences_are_typed_and_name_their_source(self) -> None:
        """Checks: T-MEM-11"""
        self.run_check("T-MEM-11")

    def test_t_plan_15_the_comparison_view_equals_the_stored_plans(self) -> None:
        """Checks: T-PLAN-15"""
        self.run_check("T-PLAN-15")

    def test_t_mem_12_precedents_by_key_then_similarity(self) -> None:
        """Checks: T-MEM-12"""
        host, _, port = m6.URL.split("@", 1)[1].split("/", 1)[0].partition(":")
        database = Database(
            DatabaseSettings("desk_rw", Secret("trust-auth-placeholder"), host, int(port or 5432), self.database)
        )
        env = m6._env(self.database, "desk_rw", A4_CASE_WIRING="agent", A4_READER="layout")
        ports = desk_app.database_ports(database, env, Problems())
        trace = TraceWriter(PostgresTraceSink(database), Redactor(), service=ServiceName.DESK, build_id="m8-seam")
        routes = parse_routes(json.loads(ROUTES_FILE.read_text(encoding="utf-8")))
        ports.models = ModelFactory(routes, {"claude_api": m4.DoubleProvider()}, trace, sleep=lambda _: None)
        ports.embedder = HashingTestEmbedder()
        server, thread, desk_port = m6._serve(desk_app.create_app(env, ports))
        baseline = self.stack.desk_url
        try:
            self.stack.desk_url = f"http://127.0.0.1:{desk_port}"
            with m6_seam.session(self.stack.gate_url, self.stack.controllers[0]) as gate:
                self.passes(m8_seam.t_mem_12(self.stack, m8_seam.HttpPages(gate), HashingTestEmbedder()))
        finally:
            self.stack.desk_url = baseline
            server.should_exit = True
            thread.join(timeout=10)


if __name__ == "__main__":
    unittest.main()
