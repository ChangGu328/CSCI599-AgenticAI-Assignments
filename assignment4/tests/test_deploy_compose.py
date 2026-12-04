"""Tests of the local Docker Compose stack: deploy/compose/compose.yaml, the parser of its YAML subset
and the writer of its local secrets. Standard library only; nothing here runs Docker.

The compose file must keep long-term state on the database's named volume only: every application
container runs on a read-only root file system with a tmpfs for /tmp and no volume, reads no
environment file and receives only its own variables, its secrets through Compose secrets. Every
role authenticates with scram-sha-256 over the network (deploy/compose/pg_hba.conf), so a
container holds the password of its own role only, and the five roles may enter the application
database only (ADR 0054, item 9; ADR 0037).

Checks: T-DEP-08
"""

from __future__ import annotations

import re
import stat
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from typing import cast

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import local_secrets  # noqa: E402
from deploy.compose_subset import ComposeSyntaxError, Node, parse  # noqa: E402

COMPOSE_PATH = ASSIGNMENT_ROOT / "deploy" / "compose" / "compose.yaml"
HBA_PATH = ASSIGNMENT_ROOT / "deploy" / "compose" / "pg_hba.conf"
APPLICATION_SERVICES = ("migrate", "desk", "gate", "counterparty", "tick")
ROLES = ("migrator", "desk_rw", "gate_rw", "vendor_rw", "eval_ro")
DIGEST_PIN = re.compile(r"^[a-z0-9./-]+:[a-z0-9.-]+@sha256:[0-9a-f]{64}$")


def mapping(node: Node | None) -> dict[str, Node]:
    if not isinstance(node, dict):
        raise AssertionError(f"expected a mapping, got {node!r}")
    return node


def strings(node: Node | None) -> list[str]:
    if not isinstance(node, list) or not all(isinstance(item, str) for item in node):
        raise AssertionError(f"expected a list of strings, got {node!r}")
    return cast(list[str], node)


class ComposeFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.document = parse(COMPOSE_PATH.read_text(encoding="utf-8"))
        self.services = mapping(self.document["services"])

    def service(self, name: str) -> dict[str, Node]:
        return mapping(self.services[name])

    def environment(self, name: str) -> dict[str, Node]:
        return mapping(self.service(name).get("environment", {}))

    def secret_targets(self, name: str) -> dict[str, str]:
        targets = {}
        entries = self.service(name).get("secrets", [])
        for entry in entries if isinstance(entries, list) else []:
            item = mapping(entry)
            targets[str(item["target"])] = str(item["source"])
        return targets

    def test_the_stack_has_the_database_and_the_five_application_services(self) -> None:
        self.assertEqual(set(self.services), {"db", *APPLICATION_SERVICES})

    def test_every_application_service_has_a_read_only_root_and_a_tmpfs_and_no_volume(self) -> None:
        for name in APPLICATION_SERVICES:
            with self.subTest(service=name):
                service = self.service(name)
                self.assertEqual(service.get("read_only"), "true")
                self.assertEqual(strings(service.get("tmpfs")), ["/tmp"])
                self.assertNotIn("volumes", service)
                self.assertIn("build", service)

    def test_no_service_reads_an_environment_file(self) -> None:
        for name in self.services:
            with self.subTest(service=name):
                self.assertNotIn("env_file", self.service(name))

    def test_the_database_keeps_its_data_on_the_declared_named_volume(self) -> None:
        database = self.service("db")
        self.assertEqual(strings(database.get("volumes")), ["db-data:/var/lib/postgresql/data"])
        self.assertIn("db-data", mapping(self.document["volumes"]))
        self.assertEqual(mapping(mapping(self.document["volumes"])["db-data"])["labels"], {"app": "csci599-a4"})

    def test_the_database_image_is_the_pgvector_image_pinned_by_digest(self) -> None:
        image = str(self.service("db")["image"])
        self.assertTrue(image.startswith("pgvector/pgvector:pg17@sha256:"))
        self.assertRegex(image, DIGEST_PIN)

    def test_every_application_image_is_built_from_its_staged_context_with_its_service_argument(self) -> None:
        for name in APPLICATION_SERVICES:
            with self.subTest(service=name):
                build = mapping(self.service(name)["build"])
                self.assertEqual(build["context"], f"../../build/deploy-images/{name}")
                arguments = mapping(build["args"])
                self.assertEqual(arguments["SERVICE"], name)
                self.assertEqual(arguments["BUILD_ID"], "${A4_BUILD_ID:-local}")

    def test_each_service_receives_only_its_own_variables(self) -> None:
        expected = {
            "migrate": {"A4_DB_ADMIN_USER", "A4_DB_NAME", "A4_DB_HOST", "A4_DB_PORT", "A4_WORLD"},
            "desk": {
                "PORT",
                "A4_REVISION",
                "A4_SELF_URL",
                "A4_COOKIE_SECURE",
                "A4_DB_USER",
                "A4_DB_NAME",
                "A4_DB_HOST",
                "A4_DB_PORT",
                "A4_IDENTITY_MODE",
                "A4_GATE_URL",
                "A4_CASE_WIRING",
                "A4_READER",
                "A4_MODEL_KEY_FILE",
                "A4_IMAGE_DIGEST",
                "A4_BUILD_COMMIT",
                "A4_FAULTS",
                "A4_VENDOR_BASE_URL",
                "A4_VENDOR_TOKEN_FILE",
                "A4_VENDOR_CONTACT",
                "A4_PLANNER_DOUBLE",
                "A4_A2A_KILL_POINT",
                "A4_MEMORY_ABLATION",
            },
            "gate": {
                "PORT",
                "A4_REVISION",
                "A4_SELF_URL",
                "A4_COOKIE_SECURE",
                "A4_DB_USER",
                "A4_DB_NAME",
                "A4_DB_HOST",
                "A4_DB_PORT",
                "A4_IDENTITY_MODE",
                "A4_DESK_URL",
                "A4_IMAGE_DIGEST",
                "A4_BUILD_COMMIT",
                "A4_FAULTS",
            },
            "counterparty": {
                "PORT",
                "A4_REVISION",
                "A4_DB_USER",
                "A4_DB_NAME",
                "A4_DB_HOST",
                "A4_DB_PORT",
                "A4_IMAGE_DIGEST",
                "A4_BUILD_COMMIT",
                "A4_VENDOR_TOKEN_FILE",
                "A4_MODEL_KEY_FILE",
            },
            "tick": {"A4_TICK_TARGETS", "A4_TICK_INTERVAL_SECONDS"},
        }
        for name, variables in expected.items():
            with self.subTest(service=name):
                self.assertEqual(set(self.environment(name)), variables)

    def test_the_image_digest_and_the_failure_plan_come_from_per_service_variables_that_default_to_empty(self) -> None:
        for name in ("desk", "gate", "counterparty"):
            with self.subTest(service=name):
                self.assertEqual(self.environment(name)["A4_IMAGE_DIGEST"], f"${{A4_IMAGE_DIGEST_{name.upper()}:-}}")
                self.assertEqual(self.environment(name)["A4_BUILD_COMMIT"], "${A4_BUILD_COMMIT:-}")
        for name in ("desk", "gate"):
            with self.subTest(service=name):
                self.assertEqual(self.environment(name)["A4_FAULTS"], f"${{A4_FAULTS_{name.upper()}:-}}")
        self.assertNotIn("A4_FAULTS", self.environment("counterparty"), "counterparty reads no failure plan")

    def test_each_service_receives_only_its_own_secrets(self) -> None:
        expected = {
            "migrate": {
                "A4_DB_ADMIN_PASSWORD": "db_admin_password",
                **{f"A4_DB_{role.upper()}_PASSWORD": f"db_{role}_password" for role in ROLES},
                "A4_SEED_USERS": "fixture_users",
            },
            "desk": {
                "A4_DB_PASSWORD": "db_desk_rw_password",
                "A4_SESSION_SECRET": "desk_session_secret",
                "A4_EDGE_SECRET_RESUME": "edge_secret_resume",
                "A4_EDGE_SECRET_TICK": "edge_secret_tick",
                "model-keys.env": "model_keys",
                "vendor-tokens.env": "vendor_tokens",
            },
            "gate": {
                "A4_DB_PASSWORD": "db_gate_rw_password",
                "A4_SESSION_SECRET": "gate_session_secret",
                "A4_EDGE_SECRET_RESUME": "edge_secret_resume",
                "A4_EDGE_SECRET_TICK": "edge_secret_tick",
            },
            "counterparty": {
                "A4_DB_PASSWORD": "db_vendor_rw_password",
                "vendor-tokens.env": "vendor_tokens",
                "model-keys.env": "model_keys",
            },
            "tick": {"A4_EDGE_SECRET_TICK": "edge_secret_tick"},
        }
        for name, targets in expected.items():
            with self.subTest(service=name):
                self.assertEqual(self.secret_targets(name), targets)
        self.assertEqual(strings(self.service("db")["secrets"]), ["db_admin_password"])

    def test_each_database_password_reaches_the_migration_job_and_its_own_service_only(self) -> None:
        owners = {"db_desk_rw_password": "desk", "db_gate_rw_password": "gate", "db_vendor_rw_password": "counterparty"}
        for secret in (f"db_{role}_password" for role in ("admin", *ROLES)):
            holders = {name for name in APPLICATION_SERVICES if secret in self.secret_targets(name).values()}
            with self.subTest(secret=secret):
                self.assertEqual(holders, {"migrate", *([owners[secret]] if secret in owners else [])})

    def test_the_database_roles_and_the_identity_mode_match_the_service_contract(self) -> None:
        self.assertEqual(self.environment("migrate")["A4_DB_ADMIN_USER"], "postgres")
        self.assertEqual(self.environment("migrate")["A4_WORLD"], "dev")
        self.assertEqual(self.environment("desk")["A4_DB_USER"], "desk_rw")
        self.assertEqual(self.environment("gate")["A4_DB_USER"], "gate_rw")
        self.assertEqual(self.environment("counterparty")["A4_DB_USER"], "vendor_rw")
        database = mapping(self.service("db")["environment"])
        self.assertEqual(database["POSTGRES_USER"], "postgres")
        self.assertEqual(database["POSTGRES_PASSWORD_FILE"], "/run/secrets/db_admin_password")
        self.assertNotIn("POSTGRES_HOST_AUTH_METHOD", database)
        for name in ("desk", "gate"):
            with self.subTest(service=name):
                environment = self.environment(name)
                self.assertEqual(environment["A4_IDENTITY_MODE"], "shared-secret")
                self.assertEqual(environment["A4_COOKIE_SECURE"], "0")
                self.assertEqual(environment["A4_SELF_URL"], f"http://{name}:8080")
                self.assertEqual(environment["A4_DB_NAME"], "countersign")
        self.assertEqual(self.environment("desk")["A4_MODEL_KEY_FILE"], "/run/secrets/model-keys.env")
        self.assertEqual(self.environment("gate")["A4_DESK_URL"], "http://desk:8080")

    def test_the_local_secrets_are_the_files_that_the_generator_writes(self) -> None:
        declared = mapping(self.document["secrets"])
        generated = {name: mapping(declared[name])["file"] for name in local_secrets.SECRET_NAMES}
        self.assertEqual(generated, {name: f"./local-secrets/{name}" for name in local_secrets.SECRET_NAMES})
        self.assertEqual(
            set(declared), {*local_secrets.SECRET_NAMES, local_secrets.VENDOR_TOKENS, "model_keys", "fixture_users"}
        )
        self.assertEqual(mapping(declared[local_secrets.VENDOR_TOKENS])["file"], "./local-secrets/vendor_tokens")
        self.assertEqual(mapping(declared["fixture_users"])["file"], "./fixture-users.json")
        self.assertTrue((COMPOSE_PATH.parent / "fixture-users.json").is_file())
        self.assertNotIn("db_migrate_password", local_secrets.SECRET_NAMES)

    def test_the_database_reads_the_committed_client_authentication_file(self) -> None:
        database = self.service("db")
        self.assertEqual(strings(database["command"]), ["postgres", "-c", "hba_file=/etc/countersign/pg_hba.conf"])
        self.assertEqual(database["configs"], [{"source": "pg_hba", "target": "/etc/countersign/pg_hba.conf"}])
        self.assertEqual(mapping(mapping(self.document["configs"])["pg_hba"])["file"], "./pg_hba.conf")

    def test_every_network_login_needs_a_password_and_the_roles_enter_only_the_application_database(self) -> None:
        rules = [
            line.split() for line in HBA_PATH.read_text(encoding="ascii").splitlines() if line[:1] not in ("", "#")
        ]
        self.assertEqual(
            rules,
            [
                ["local", "all", "postgres", "trust"],
                ["host", "countersign", ",".join(ROLES), "all", "scram-sha-256"],
                ["host", "all", "postgres", "all", "scram-sha-256"],
                ["local", "all", "all", "reject"],
                ["host", "all", "all", "all", "reject"],
            ],
        )
        trusted = [rule for rule in rules if rule[-1] == "trust"]
        self.assertEqual(trusted, [["local", "all", "postgres", "trust"]], "trust only on the container's own socket")

    def test_the_model_key_file_defaults_to_the_assignment_key_file_and_can_be_overridden(self) -> None:
        source = mapping(mapping(self.document["secrets"])["model_keys"])["file"]
        self.assertEqual(source, "${A4_MODEL_KEY_FILE_HOST:-../../.env}")
        self.assertEqual((COMPOSE_PATH.parent / "../../.env").resolve().parent, ASSIGNMENT_ROOT)

    def test_the_services_start_in_order_and_publish_ports_on_localhost_only(self) -> None:
        self.assertEqual(mapping(self.service("migrate")["depends_on"]), {"db": {"condition": "service_healthy"}})
        for name in ("desk", "gate", "counterparty"):
            depends = mapping(self.service(name)["depends_on"])
            self.assertEqual(depends, {"migrate": {"condition": "service_completed_successfully"}})
            for port in strings(self.service(name)["ports"]):
                self.assertTrue(port.startswith("127.0.0.1:"), port)
        self.assertNotIn("ports", self.service("db"))

    def test_the_local_secrets_directory_is_ignored_by_git(self) -> None:
        rules = (ASSIGNMENT_ROOT / "deploy" / ".gitignore").read_text(encoding="ascii").splitlines()
        self.assertIn("compose/local-secrets/", rules)


class ComposeSubsetTests(unittest.TestCase):
    def test_a_list_of_mappings_and_flow_sequences_parse(self) -> None:
        text = textwrap.dedent(
            """\
            # comment
            services:
              app:
                command: ["python", "-c", "print('a: b')"]
                secrets:
                  - source: one
                    target: A4_ONE
                  - two
            """
        )
        self.assertEqual(
            parse(text),
            {
                "services": {
                    "app": {
                        "command": ["python", "-c", "print('a: b')"],
                        "secrets": [{"source": "one", "target": "A4_ONE"}, "two"],
                    }
                }
            },
        )

    def test_everything_outside_the_subset_is_refused_with_its_line(self) -> None:
        refused = {
            "anchor": "a: &x b\n",
            "alias": "a: *x\n",
            "flow mapping": "a: {b: c}\n",
            "block scalar": "a: |\n  b\n",
            "single quotes": "a: 'b'\n",
            "inline comment": "a: b # c\n",
            "backslash": 'a: "b\\n"\n',
            "tab": "a:\n\tb: c\n",
            "duplicate key": "a: b\na: c\n",
            "key without value": "a:\nb: c\n",
            "document marker": "---\na: b\n",
            "flow sequence of numbers": "a: [1, 2]\n",
            "colon in plain scalar": "a: b: c\n",
            "bad indentation": "a:\n  b: c\n c: d\n",
        }
        for label, text in refused.items():
            with self.subTest(case=label), self.assertRaises(ComposeSyntaxError) as raised:
                parse(text)
            self.assertRegex(str(raised.exception), r"line \d+|document")


class LocalSecretsTests(unittest.TestCase):
    def test_the_generator_writes_each_missing_secret_and_keeps_an_existing_one(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "local-secrets"
            first = local_secrets.ensure(directory)
            self.assertEqual(first, [(name, "created") for name in local_secrets.SECRET_NAMES])
            values = {name: (directory / name).read_text(encoding="ascii") for name in local_secrets.SECRET_NAMES}
            for name, value in values.items():
                with self.subTest(secret=name):
                    self.assertRegex(value, r"^[A-Za-z0-9_-]{43}$")
                    self.assertEqual(stat.S_IMODE((directory / name).stat().st_mode), local_secrets.FILE_MODE)
            self.assertEqual(len(set(values.values())), len(values))
            self.assertEqual(stat.S_IMODE(directory.stat().st_mode), local_secrets.DIRECTORY_MODE)
            second = local_secrets.ensure(directory)
            self.assertEqual(second, [(name, "kept") for name in local_secrets.SECRET_NAMES])
            again = {name: (directory / name).read_text(encoding="ascii") for name in local_secrets.SECRET_NAMES}
            self.assertEqual(again, values)


if __name__ == "__main__":
    unittest.main()
