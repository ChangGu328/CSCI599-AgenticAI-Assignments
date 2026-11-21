"""Result files are safe to keep as evidence: identifiers redacted, also glued to other characters,
local paths relative or replaced, error text redacted before it is cut, credentials refused, no
overwrite."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from cloudspike.evidence import ASSIGNMENT_DIR, CredentialShapeError, Redactor, project_redactor, render, write_result

from .fakes import DESK_URL, GATE_URL, PROJECT, PROJECT_NUMBER, left_in_part, local_path

# The Cloud SQL service agent's address, which glues the project number to a letter (synthetic id).
SERVICE_AGENT = "p{number}-ab12cd@gcp-sa-cloud-sql.iam.gserviceaccount.com"


def redactor() -> Redactor:
    return Redactor(
        {PROJECT: "<project>", PROJECT_NUMBER: "<project-number>", DESK_URL: "<desk-url>", DESK_URL[8:]: "<desk-host>"}
    )


def jwt_shaped() -> str:
    """A sentinel shaped like an identity token, assembled at run time so that no file holds one."""
    return "ey" + "J" + "x" * 20 + "." + "ey" + "J" + "y" * 20 + "." + "z" * 20


class RedactionTests(unittest.TestCase):
    def test_project_number_and_urls_become_placeholders(self) -> None:
        record = {
            "image": f"us-central1-docker.pkg.dev/{PROJECT}/csci599-a4-spike/spike@sha256:{'0' * 64}",
            "url": f"{DESK_URL}/healthz",
            "nested": [{"secret": f"projects/{PROJECT_NUMBER}/secrets/csci599-a4-spike-db-migrate"}],
        }
        text = render(record, redactor())
        for literal in (PROJECT, PROJECT_NUMBER, DESK_URL):
            self.assertNotIn(literal, text)
        self.assertIn("<desk-url>/healthz", text)
        self.assertIn("projects/<project-number>/secrets", text)

    def test_personal_addresses_are_replaced_and_service_identities_kept(self) -> None:
        person = "someone" + "@" + "example.com"
        identity = f"csci599-a4-spike-sched@{PROJECT}.iam.gserviceaccount.com"
        text = render({"creator": person, "caller": identity}, redactor())
        self.assertNotIn(person, text)
        self.assertIn("<account>", text)
        self.assertIn("csci599-a4-spike-sched@<project>.iam.gserviceaccount.com", text)


class LocalPathTests(unittest.TestCase):
    """No absolute local path or home directory survives in a record."""

    def test_paths_under_the_assignment_become_relative_and_the_home_a_placeholder(self) -> None:
        output = f"{ASSIGNMENT_DIR}/spikes/x/requirements.txt"
        temporary = local_path("var", "folders", "ab", "T", "tmp1", "file.tgz")
        others = [
            local_path("private", "tmp", "scratch", "out.json"),
            local_path("Users", "someone", "file"),
            local_path("home", "someone", "file"),
        ]
        text = render(
            {
                "command": f"uv export --project {ASSIGNMENT_DIR} --output-file {output}",
                "error": f"see {Path.home()}/.config/gcloud/logs/run.log and {temporary}",
                "other": f"{others[0]}, {others[1]} and {others[2]}",
            },
            redactor(),
        )
        self.assertNotIn(str(ASSIGNMENT_DIR), text)
        self.assertNotIn(str(Path.home()), text)
        self.assertIn("--project . --output-file spikes/x/requirements.txt", text)
        self.assertIn("<home>/.config/gcloud/logs/run.log", text)
        for local in (temporary, *others):
            self.assertNotIn(local, text)

    def test_urls_bucket_paths_and_service_paths_are_not_local_paths(self) -> None:
        kept = "https://sqladmin.googleapis.com/v1/operations/op-1 gs://bucket/source/a.tgz POST /probe/db-hold"
        self.assertEqual(redactor().text(kept), kept)


class ProjectRedactorTests(unittest.TestCase):
    def test_the_shared_redactor_covers_project_number_urls_and_hosts(self) -> None:
        shared = project_redactor(PROJECT, PROJECT_NUMBER, {"desk": DESK_URL, "gate": GATE_URL})
        text = shared.text(f"{DESK_URL}/healthz {GATE_URL[8:]} {PROJECT} {PROJECT_NUMBER}")
        self.assertEqual(text, "<desk-url>/healthz <gate-host> <project> <project-number>")

    def test_without_the_project_number_every_long_run_of_digits_is_replaced(self) -> None:
        text = project_redactor(PROJECT, None).text(f"project {PROJECT_NUMBER} and {PROJECT_NUMBER}-compute@x")
        self.assertNotIn(PROJECT_NUMBER, text)
        self.assertIn("project <number>", text)
        plain = "exit status 1 after 12.5 s"
        self.assertEqual(project_redactor(PROJECT, PROJECT_NUMBER).text(plain), plain)

    def test_without_the_project_number_a_number_glued_to_other_characters_is_replaced(self) -> None:
        fallback = project_redactor(PROJECT, None)
        n = PROJECT_NUMBER
        build_agent = "service-{number}@gcp-sa-cloudbuild.iam.gserviceaccount.com"
        cases = {
            SERVICE_AGENT.format(number=n): SERVICE_AGENT.format(number="<number>"),
            build_agent.format(number=n): build_agent.format(number="<number>"),
            f"{n}-compute@developer.gserviceaccount.com": "<number>-compute@developer.gserviceaccount.com",
            f"projects/{n}/secrets/x": "projects/<number>/secrets/x",
            f"x{n}y": "x<number>y",
            f"_{n}_": "_<number>_",
            f"9{n}0": "<number>",  # glued to further digits: replaced with them
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(fallback.text(raw), expected)
        kept = "2026-11-20T18:05:00Z, 123456789 bytes, revision 00042-abc"  # no run of 10 digits
        self.assertEqual(fallback.text(kept), kept)

    def test_with_the_project_number_glued_forms_get_its_placeholder_and_other_numbers_stay(self) -> None:
        known = project_redactor(PROJECT, PROJECT_NUMBER)
        agent = known.text(SERVICE_AGENT.format(number=PROJECT_NUMBER))
        self.assertEqual(agent, SERVICE_AGENT.format(number="<project-number>"))
        other = "operation 987654321098 finished"  # not the project's number: no scrub when it is known
        self.assertEqual(known.text(other), other)


class ExcerptTests(unittest.TestCase):
    """Error text is redacted first and cut after, so a cut through an identifier leaves no part of it."""

    def test_an_identifier_across_the_cut_is_replaced_whole(self) -> None:
        shared = project_redactor(PROJECT, PROJECT_NUMBER, {"desk": DESK_URL})
        limit = 120
        for literal, before in ((PROJECT_NUMBER, 6), (PROJECT, 10), (DESK_URL, 20), (DESK_URL[8:], 12)):
            raw = "e" * (limit - before) + literal + " and the rest of the message"
            with self.subTest(literal=literal):
                cut = shared.excerpt(raw, limit)
                self.assertLessEqual(len(cut), limit)
                self.assertTrue(cut.startswith("e" * (limit - before)))
                self.assertNotIn(literal, cut)
                self.assertFalse(left_in_part(cut, literal), cut[-24:])

    def test_without_the_project_number_a_long_number_across_the_cut_is_replaced_whole(self) -> None:
        raw = "e" * 95 + SERVICE_AGENT.format(number=PROJECT_NUMBER)
        cut = project_redactor(PROJECT, None).excerpt(raw, 100)
        self.assertEqual(cut, "e" * 95 + "p<num")

    def test_a_value_shaped_like_a_credential_is_never_cut_so_the_record_is_refused(self) -> None:
        raw = "e" * 30 + f"Bearer {jwt_shaped()}"
        kept = redactor().excerpt(raw, 40)  # a cut at 40 would leave a stub that no shape matches
        self.assertEqual(kept, raw)
        with self.assertRaises(CredentialShapeError):
            render({"error": kept}, redactor())


class GuardTests(unittest.TestCase):
    def test_a_credential_shape_is_refused(self) -> None:
        for sentinel in (jwt_shaped(), "ya" + "29." + "a" * 30):
            with self.subTest(sentinel=sentinel[:4]), self.assertRaises(CredentialShapeError):
                render({"leak": f"Bearer {sentinel}"}, redactor())

    def test_writes_ascii_once_and_never_overwrites(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "results" / "a4.json"
            write_result(path, {"spike": "A-4", "note": "caf" + chr(0xE9)}, redactor())
            self.assertTrue(path.read_bytes().isascii())
            with self.assertRaises(FileExistsError):
                write_result(path, {"spike": "A-4"}, redactor())

    def test_nothing_is_written_when_the_guard_refuses(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "a1.json"
            with self.assertRaises(CredentialShapeError):
                write_result(path, {"leak": jwt_shaped()}, redactor())
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
