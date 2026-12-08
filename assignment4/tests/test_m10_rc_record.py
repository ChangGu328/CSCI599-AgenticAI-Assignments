"""Tests of evals/release/rc_record.py: the release-candidate record and its comparison, offline.

Standard library only. The commit, the digests, the build id, the revisions and the health answers are synthetic:
the commit is the SHA-1 of a word and each digest the SHA-256 of a word, chosen so that no run of ten digits
appears. No gcloud command runs: the comparison reads observations in the shape the live reading produces, and the
live reading itself stays a live check of M10 whose evidence is the comparison file it writes, never these tests.

Checks: T-GATE-41, T-OBJ-02
"""

from __future__ import annotations

import copy
import hashlib
import io
import json
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

import app_path  # noqa: F401

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import m9_checks  # noqa: E402
from deploy.cloud import names  # noqa: E402
from evals.release import rc_record  # noqa: E402

COMMIT = hashlib.sha1(b"rc").hexdigest()
OTHER_COMMIT = hashlib.sha1(b"rc-other").hexdigest()
TAG = "a4-rc-1"
_LONG_DIGITS = re.compile(r"\d{10}")


def word_hex(word: str, length: int = 64) -> str:
    """The SHA-256 hex of the word, or of the word with a counter, whichever first has no run of ten digits."""
    counter = 0
    while True:
        text = hashlib.sha256(f"{word}{'-' + str(counter) if counter else ''}".encode()).hexdigest()[:length]
        if not _LONG_DIGITS.search(text):
            return text
        counter += 1


def digest(word: str) -> str:
    return "sha256:" + word_hex(word)


BUILD_ID = "build-" + word_hex("build", 12)
DIGESTS = {image: digest(image) for image in (*names.IMAGES, "desk-eval")}


def revision_of(service: str) -> str:
    return f"{service}-00007-abc"


def build_log(**changes: Any) -> dict[str, Any]:
    log: dict[str, Any] = {
        "schema": "a4-deploy-record/1",
        "kind": "deploy",
        "exit_status": 0,
        "complete": True,
        "failures": [],
        "source_commit": COMMIT,
        "source_commit_note": "the working tree equals its commit",
        "build_id": BUILD_ID,
        "images": {image: DIGESTS[image] for image in names.IMAGES},
        "image_references": {
            image: f"us-central1-docker.pkg.dev/<project>/csci599-a4/{image}@{DIGESTS[image]}" for image in names.IMAGES
        },
        "steps": [
            {"command": "gcloud builds submit build/deploy-images/desk", "status": "done", "step": "Build desk"},
            {
                "command": f"gcloud run jobs execute {names.MIGRATE} --wait --region=us-central1 --project=<project>",
                "status": "done",
                "step": "Run the migration job once and wait for it",
            },
        ],
    }
    log.update(changes)
    return log


def health_body(service: str, **changes: Any) -> dict[str, Any]:
    image = names.IMAGE_OF_SERVICE[service]
    body: dict[str, Any] = {
        "service": image,
        "build_id": BUILD_ID,
        "commit": COMMIT,
        "revision": revision_of(service),
        "image_digest_prefix": DIGESTS[image].removeprefix("sha256:")[:12],
        "process_started_at": "2026-12-05T01:00:00.000000Z",
        "status": "ok",
        "dependencies": {
            "database": {"state": "ok", "reason": None},
            "secret:database": {"state": "ok", "reason": None},
        },
        "configuration_problems": [],
    }
    body.update(changes)
    return body


def observed() -> dict[str, Any]:
    services: dict[str, Any] = {}
    for service in names.SERVICES:
        image = names.IMAGE_OF_SERVICE[service]
        revision = revision_of(service)
        reference = f"us-central1-docker.pkg.dev/<project>/csci599-a4/{image}@{DIGESTS[image]}"
        services[service] = {
            "traffic": {
                "status": {
                    "traffic": [{"revisionName": revision, "percent": 100, "latestRevision": True}],
                    "latestReadyRevisionName": revision,
                    "latestCreatedRevisionName": revision,
                }
            },
            "revision": {
                "metadata": {"name": revision},
                "spec": {"containers": [{"image": reference}]},
                "status": {"imageDigest": reference},
            },
            "health": {"http_status": 200, "body": health_body(service)},
        }
    return {"services": services}


def criteria_of(document: dict[str, Any], check: str) -> dict[str, Any]:
    for entry in document["results"]:
        if entry["check"] == check:
            return {criterion["id"]: criterion for criterion in entry["criteria"]}
    raise AssertionError(f"no result of {check}")


class WriteTests(unittest.TestCase):
    def test_the_record_holds_the_commit_the_tag_and_three_digests_with_build_ids(self) -> None:
        record = rc_record.write(COMMIT, TAG, build_log(), sources=[{"path": "log.json", "sha256": word_hex("log")}])
        self.assertEqual(record["schema"], "a4-rc-record/1")
        self.assertEqual(record["commit"], COMMIT)
        self.assertEqual(record["tag"], TAG)
        self.assertEqual([entry["service"] for entry in record["images"]], list(names.SERVICES))
        for entry in record["images"]:
            self.assertEqual(entry["digest"], DIGESTS[entry["image"]])
            self.assertEqual(entry["build_id"], BUILD_ID)
        self.assertEqual(record["extra_images"], [])
        self.assertEqual(record["sources"], [{"path": "log.json", "sha256": word_hex("log")}])

    def test_a_build_id_per_image_is_read_as_given(self) -> None:
        per_image = {image: f"build-{word_hex(image, 12)}" for image in names.IMAGES}
        record = rc_record.write(COMMIT, TAG, build_log(build_ids=per_image))
        self.assertEqual(
            {entry["image"]: entry["build_id"] for entry in record["images"]},
            {image: per_image[image] for image in ("desk", "gate", "counterparty")},
        )

    def test_a_short_commit_is_refused(self) -> None:
        with self.assertRaisesRegex(rc_record.RecordError, "40 lowercase hexadecimal"):
            rc_record.write(COMMIT[:12], TAG, build_log(source_commit=COMMIT[:12]))

    def test_a_build_log_of_another_commit_is_refused(self) -> None:
        with self.assertRaisesRegex(rc_record.RecordError, "not from the commit"):
            rc_record.write(COMMIT, TAG, build_log(source_commit=OTHER_COMMIT))

    def test_a_missing_service_image_is_refused(self) -> None:
        log = build_log()
        del log["images"]["gate"]
        del log["image_references"]["gate"]
        with self.assertRaisesRegex(rc_record.RecordError, "no sha256 digest of the gate image"):
            rc_record.write(COMMIT, TAG, log)

    def test_a_labelled_extra_image_is_kept_apart_and_never_counts_toward_three(self) -> None:
        extra_log = build_log(images={"desk-eval": DIGESTS["desk-eval"]}, image_references={})
        record = rc_record.write(COMMIT, TAG, build_log(), extras=[("desk-eval", "desk-eval")], extra_log=extra_log)
        self.assertEqual(len(record["images"]), 3)
        self.assertEqual(
            record["extra_images"],
            [
                {
                    "label": "desk-eval",
                    "image": "desk-eval",
                    "digest": DIGESTS["desk-eval"],
                    "build_id": BUILD_ID,
                    "counts_toward_three": False,
                }
            ],
        )
        self.assertIn("O4", record["extra_images_note"])

    def test_an_extra_image_cannot_take_the_name_of_a_required_one(self) -> None:
        with self.assertRaisesRegex(rc_record.RecordError, "of its own"):
            rc_record.write(COMMIT, TAG, build_log(), extras=[("gate", "gate")])

    def test_a_bad_tag_is_refused(self) -> None:
        for tag in ("", "a..b", "-x", "rc.lock", "has space"):
            with self.subTest(tag=tag), self.assertRaisesRegex(rc_record.RecordError, "tag"):
                rc_record.write(COMMIT, tag, build_log())


class CompareTests(unittest.TestCase):
    def setUp(self) -> None:
        self.record = rc_record.write(COMMIT, TAG, build_log())

    def test_the_synthetic_release_candidate_passes_every_criterion(self) -> None:
        document = rc_record.compare(self.record, build_log(), observed())
        self.assertEqual(document["schema"], "a4-rc-comparison/1")
        self.assertTrue(document["passed"], json.dumps(document, indent=1)[:3000])
        for check in ("T-GATE-41", "T-OBJ-02"):
            criteria = criteria_of(document, check)
            self.assertTrue(all(item["passed"] is True for item in criteria.values()), check)
        self.assertEqual(
            set(criteria_of(document, "T-GATE-41")), {"rc-record", "built-from-commit", "serving", "health-build"}
        )

    def test_a_digest_mismatch_in_the_build_log_fails_the_built_from_commit_criterion(self) -> None:
        log = build_log()
        log["images"]["gate"] = digest("stale-gate")
        document = rc_record.compare(self.record, log, observed())
        criteria = criteria_of(document, "T-GATE-41")
        self.assertIs(criteria["built-from-commit"]["passed"], False)
        self.assertIs(criteria["serving"]["passed"], True)
        self.assertFalse(document["passed"])

    def test_a_serving_revision_below_100_percent_fails_the_serving_criteria(self) -> None:
        seen = observed()
        desk = seen["services"][names.DESK]["traffic"]["status"]
        desk["traffic"] = [
            {"revisionName": revision_of(names.DESK), "percent": 90},
            {"revisionName": f"{names.DESK}-00008-def", "percent": 10},
        ]
        document = rc_record.compare(self.record, build_log(), seen)
        self.assertIs(criteria_of(document, "T-GATE-41")["serving"]["passed"], False)
        self.assertIs(criteria_of(document, "T-OBJ-02")["serving-digests"]["passed"], False)
        measured = criteria_of(document, "T-GATE-41")["serving"]["measured"][names.DESK]
        self.assertIsNone(measured["serving_revision"])
        self.assertEqual([entry["percent"] for entry in measured["split"]], [90, 10])

    def test_a_serving_revision_with_another_image_fails(self) -> None:
        seen = observed()
        other = f"us-central1-docker.pkg.dev/<project>/csci599-a4/gate@{digest('other-gate')}"
        seen["services"][names.GATE]["revision"]["spec"]["containers"][0]["image"] = other
        seen["services"][names.GATE]["revision"]["status"]["imageDigest"] = other
        document = rc_record.compare(self.record, build_log(), seen)
        self.assertIs(criteria_of(document, "T-GATE-41")["serving"]["passed"], False)

    def test_a_health_answer_with_another_commit_fails_the_health_criterion(self) -> None:
        seen = observed()
        seen["services"][names.COUNTERPARTY]["health"]["body"]["commit"] = OTHER_COMMIT
        document = rc_record.compare(self.record, build_log(), seen)
        criteria = criteria_of(document, "T-GATE-41")
        self.assertIs(criteria["health-build"]["passed"], False)
        self.assertIs(criteria["health-build"]["measured"][names.COUNTERPARTY]["shows_build"], False)
        self.assertIs(criteria["health-build"]["measured"][names.DESK]["shows_build"], True)

    def test_a_short_commit_in_the_record_fails_the_record_criterion(self) -> None:
        record = copy.deepcopy(self.record)
        record["commit"] = COMMIT[:12]
        document = rc_record.compare(record, build_log(), observed())
        criteria = criteria_of(document, "T-GATE-41")
        self.assertIs(criteria["rc-record"]["passed"], False)
        self.assertIs(criteria["built-from-commit"]["passed"], False)
        self.assertIs(criteria["health-build"]["passed"], False)

    def test_a_missing_service_in_the_record_fails_the_record_criterion(self) -> None:
        record = copy.deepcopy(self.record)
        record["images"] = [entry for entry in record["images"] if entry["service"] != names.GATE]
        document = rc_record.compare(record, build_log(), observed())
        criterion = criteria_of(document, "T-GATE-41")["rc-record"]
        self.assertIs(criterion["passed"], False)
        self.assertIn(f"{names.GATE} has no image entry", criterion["measured"]["problems"])

    def test_a_labelled_extra_image_does_not_stand_in_for_a_required_one(self) -> None:
        record = copy.deepcopy(self.record)
        record["images"] = [entry for entry in record["images"] if entry["service"] != names.GATE]
        record["extra_images"] = [
            {"label": "desk-eval", "image": "desk-eval", "digest": DIGESTS["desk-eval"], "build_id": BUILD_ID}
        ]
        document = rc_record.compare(record, build_log(), observed())
        criterion = criteria_of(document, "T-GATE-41")["rc-record"]
        self.assertIs(criterion["passed"], False)
        self.assertEqual(criterion["measured"]["extra_images_not_counted"], ["desk-eval"])

    def test_an_extra_image_beside_the_three_leaves_the_comparison_passing(self) -> None:
        record = rc_record.write(
            COMMIT,
            TAG,
            build_log(images={**build_log()["images"], "desk-eval": DIGESTS["desk-eval"]}),
            extras=[("desk-eval", "desk-eval")],
        )
        document = rc_record.compare(record, build_log(), observed())
        self.assertTrue(document["passed"])

    def test_a_degraded_dependency_fails_the_dependency_criterion_only(self) -> None:
        seen = observed()
        body = seen["services"][names.DESK]["health"]["body"]
        body["status"] = "degraded"
        body["dependencies"]["database"] = {"state": "degraded", "reason": "connection refused"}
        document = rc_record.compare(self.record, build_log(), seen)
        objective = criteria_of(document, "T-OBJ-02")
        self.assertIs(objective["health-dependencies"]["passed"], False)
        self.assertEqual(objective["health-dependencies"]["measured"][names.DESK]["degraded"], ["database"])
        self.assertIs(objective["health-build-id"]["passed"], True)
        self.assertTrue(criteria_of(document, "T-GATE-41")["health-build"]["passed"])

    def test_an_unread_health_endpoint_leaves_the_criteria_unmeasured(self) -> None:
        seen = observed()
        seen["services"][names.GATE]["health"] = {"error": "the health request failed: KilledError"}
        document = rc_record.compare(self.record, build_log(), seen)
        self.assertIsNone(criteria_of(document, "T-GATE-41")["health-build"]["passed"])
        self.assertFalse(document["passed"])

    def test_a_failed_migration_step_fails_the_deploy_criterion(self) -> None:
        log = build_log()
        log["steps"][1]["status"] = "failed"
        log.update(exit_status=1, complete=False, failures=["Run the migration job once and wait for it"])
        document = rc_record.compare(self.record, log, observed())
        self.assertIs(criteria_of(document, "T-OBJ-02")["deploy-and-migrate"]["passed"], False)
        self.assertTrue(criteria_of(document, "T-GATE-41")["built-from-commit"]["passed"])

    def test_the_health_view_keeps_only_the_named_fields(self) -> None:
        body = health_body(names.DESK, database_role="desk_rw", extra_field="kept out")
        view = rc_record.health_view({"http_status": 200, "body": body})
        self.assertNotIn("extra_field", view)
        self.assertNotIn("database_role", view)
        self.assertEqual(
            set(view),
            {
                "http_status",
                "status",
                "build_id",
                "commit",
                "revision",
                "image_digest_prefix",
                "dependencies",
                "configuration_problems",
            },
        )


class LimitsTests(unittest.TestCase):
    """ADR 0127: the per-vendor rate and the other limits are set within range or not at all, and none is clamped.

    Checks: T-OBJ-02
    """

    def setUp(self) -> None:
        self.record = rc_record.write(COMMIT, TAG, build_log())

    def limits(self, seen: dict[str, Any]) -> dict[str, Any]:
        criterion: dict[str, Any] = criteria_of(rc_record.compare(self.record, build_log(), seen), "T-OBJ-02")[
            "configured-limits"
        ]
        return criterion

    def test_the_deploy_sets_no_limit_so_the_code_defaults_apply(self) -> None:
        self.assertEqual(rc_record.configured_limits(), {service: {} for service in names.SERVICES})
        criterion = self.limits(observed())
        self.assertIs(criterion["passed"], True)
        self.assertEqual(criterion["measured"]["vendor_rate_range"], [600, 10, 6000])

    def test_a_clamped_limit_on_a_health_answer_fails(self) -> None:
        seen = observed()
        problem = "A4_INGRESS_VENDOR_REQUESTS_PER_MINUTE is below 10; clamped to 10"
        seen["services"][names.COUNTERPARTY]["health"]["body"]["configuration_problems"] = [problem]
        criterion = self.limits(seen)
        self.assertIs(criterion["passed"], False)
        self.assertEqual(criterion["measured"]["clamped"][names.COUNTERPARTY], [problem])

    def test_a_configured_value_is_judged_against_its_range(self) -> None:
        rows = {service: {"health": {"configuration_problems": [], "http_status": 200}} for service in names.SERVICES}
        vendor = "A4_INGRESS_VENDOR_REQUESTS_PER_MINUTE"
        for value, passed in (("10", True), ("6000", True), ("600", True), ("9", False), ("6001", False), ("x", False)):
            configured = {names.COUNTERPARTY: {vendor: value}}
            criterion = rc_record.limits_criterion(rows, configured)
            self.assertIs(criterion.passed, passed, value)

    def test_the_world_constants_stay_at_their_defaults(self) -> None:
        criterion = criteria_of(rc_record.compare(self.record, build_log(), observed()), "T-OBJ-02")["world-constants"]
        self.assertIs(criterion["passed"], True)
        self.assertEqual(criterion["measured"]["defaults"]["A4_RETRIEVAL_ROUND_BUDGET"], 5)
        self.assertEqual(set(criterion["measured"]["defaults"]), set(rc_record.WORLD_CONSTANTS))
        for name in rc_record.WORLD_CONSTANTS:
            self.assertIn(name, m9_checks.LIMITS)

    def test_a_world_constant_set_by_the_deploy_fails_even_within_range(self) -> None:
        configured = {names.GATE: {"A4_DAILY_PAYMENT_COUNT_CAP": "5000"}}
        criterion = rc_record.world_constants_criterion(configured)
        self.assertIs(criterion.passed, False)
        self.assertIs(rc_record.world_constants_criterion({names.DESK: {"A4_CASE_MAX_STEPS": "30"}}).passed, True)

    def test_an_unread_health_endpoint_leaves_the_limits_unmeasured(self) -> None:
        seen = observed()
        seen["services"][names.GATE]["health"] = {"error": "the health request failed: KilledError"}
        self.assertIsNone(self.limits(seen)["passed"])


class CommandTests(unittest.TestCase):
    def test_the_reads_are_value_free_and_name_the_project_and_region(self) -> None:
        describe = rc_record.describe_service("example-proj", names.DESK)
        revision = rc_record.describe_revision("example-proj", revision_of(names.DESK))
        for argv in (describe, revision):
            self.assertEqual(argv[:3], ("gcloud", "run", argv[2]))
            self.assertIn("--project=example-proj", argv)
            self.assertIn(f"--region={names.REGION}", argv)
            formats = [part for part in argv if part.startswith("--format=")]
            self.assertEqual(len(formats), 1)
            self.assertTrue(formats[0].startswith("--format=json("), formats[0])
            self.assertNotIn("env", formats[0])
            self.assertNotIn("secret", " ".join(argv))

    def test_write_and_compare_from_files_and_refuse_to_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "log.json").write_text(json.dumps(build_log()), encoding="utf-8")
            (root / "observed.json").write_text(json.dumps(observed()), encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                written = rc_record.main(
                    [
                        "write",
                        "--commit",
                        COMMIT,
                        "--tag",
                        TAG,
                        "--build-log",
                        str(root / "log.json"),
                        "--out",
                        str(root / "rc.json"),
                    ]
                )
                compared = rc_record.main(
                    [
                        "compare",
                        "--record",
                        str(root / "rc.json"),
                        "--build-log",
                        str(root / "log.json"),
                        "--observed",
                        str(root / "observed.json"),
                        "--out",
                        str(root / "comparison.json"),
                    ]
                )
                again = rc_record.main(
                    [
                        "compare",
                        "--record",
                        str(root / "rc.json"),
                        "--build-log",
                        str(root / "log.json"),
                        "--observed",
                        str(root / "observed.json"),
                        "--out",
                        str(root / "comparison.json"),
                    ]
                )
            self.assertEqual((written, compared, again), (0, 0, 2))
            record = json.loads((root / "rc.json").read_text(encoding="ascii"))
            self.assertEqual(record["sources"][0]["path"], "log.json")
            self.assertEqual(
                record["sources"][0]["sha256"], hashlib.sha256((root / "log.json").read_bytes()).hexdigest()
            )
            comparison = json.loads((root / "comparison.json").read_text(encoding="ascii"))
            self.assertTrue(comparison["passed"])
            self.assertTrue((root / "comparison.json").read_bytes().isascii())

    def test_a_failing_comparison_exits_1_and_bad_input_exits_2(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            log = build_log()
            (root / "log.json").write_text(json.dumps(log), encoding="utf-8")
            record = rc_record.write(COMMIT, TAG, log)
            (root / "rc.json").write_text(json.dumps(record), encoding="utf-8")
            seen = observed()
            seen["services"][names.GATE]["health"]["body"]["commit"] = OTHER_COMMIT
            (root / "observed.json").write_text(json.dumps(seen), encoding="utf-8")
            (root / "broken.json").write_text("[1, 2]", encoding="utf-8")
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                failing = rc_record.main(
                    [
                        "compare",
                        "--record",
                        str(root / "rc.json"),
                        "--build-log",
                        str(root / "log.json"),
                        "--observed",
                        str(root / "observed.json"),
                        "--out",
                        str(root / "c1.json"),
                    ]
                )
                broken = rc_record.main(
                    [
                        "compare",
                        "--record",
                        str(root / "broken.json"),
                        "--build-log",
                        str(root / "log.json"),
                        "--observed",
                        str(root / "observed.json"),
                        "--out",
                        str(root / "c2.json"),
                    ]
                )
                short = rc_record.main(
                    [
                        "write",
                        "--commit",
                        COMMIT[:7],
                        "--tag",
                        TAG,
                        "--build-log",
                        str(root / "log.json"),
                        "--out",
                        str(root / "rc2.json"),
                    ]
                )
                unobserved = rc_record.main(
                    [
                        "compare",
                        "--record",
                        str(root / "rc.json"),
                        "--build-log",
                        str(root / "log.json"),
                        "--out",
                        str(root / "c3.json"),
                    ]
                )
            self.assertEqual((failing, broken, short, unobserved), (1, 2, 2, 2))
            self.assertFalse((root / "c2.json").exists())
            self.assertFalse((root / "rc2.json").exists())


if __name__ == "__main__":
    unittest.main()
