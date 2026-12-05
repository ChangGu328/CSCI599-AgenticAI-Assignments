"""Tests of scripts/freeze_gate.py: fixes after the release candidate, the freeze order and the claim list.

The check T-GATE-56 reads Git and the ledger from the release-candidate tag to the freeze event: every commit after
the tag that changes src/, db/ or deploy/ cites a decision record that names a recorded failure and has a rerun on a
fresh seed with its closing record; the freeze event follows every closing record; nothing in the guarded tree changes
after it and no claim is added. The gate is tested on a synthetic Git repository built in a temporary folder, with a
synthetic ledger, decision record, rerun manifest and closing records (ids ``syn-*``); it is never run on the
repository's own history here. The check T-FEAT-01 is tested on the real ledger, read-only: the five claims of ADR
0004 pass on the M4 to M8 acceptance reports, and each failing condition fails. Standard library only.

Checks: T-GATE-56, T-FEAT-01
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ASSIGNMENT_ROOT / "scripts"
for entry in (ASSIGNMENT_ROOT, SCRIPTS):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

import freeze_gate as fg  # noqa: E402

from evals.harness import campaign  # noqa: E402

TAG = "syn-rc-tag"
IMAGES = [{"service": "desk", "digest": "sha256:" + "a1" * 32}, {"service": "gate", "digest": "sha256:" + "b2" * 32}]
CLEAN_GIT = {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "syn",
    "GIT_AUTHOR_EMAIL": "syn@example.invalid",
    "GIT_COMMITTER_NAME": "syn",
    "GIT_COMMITTER_EMAIL": "syn@example.invalid",
}


@contextmanager
def clean_git() -> Iterator[None]:
    with mock.patch.dict(os.environ, CLEAN_GIT):
        yield


def event_id(second: int, kind: str) -> str:
    return f"20261210T0000{second:02d}000000Z-{kind}-{second:010x}"


class Repo:
    """A synthetic repository whose assignment folder is app/, with a ledger the gate reads from the work tree."""

    def __init__(self, base: Path) -> None:
        self.top = base / "repo"
        self.root = self.top / "app"
        self.second = 0
        for folder in ("src", "db", "deploy", "scripts", "evals/manifests", "planning/events", "planning/evidence"):
            (self.root / folder).mkdir(parents=True)
        (self.root / "planning" / "decisions").mkdir()
        shutil.copy(ASSIGNMENT_ROOT / "planning" / "milestones.json", self.root / "planning" / "milestones.json")
        self.git("init", "-q", "-b", "main")
        self.write("src/service.py", "VALUE = 1\n")
        self.write("db/schema.sql", "-- synthetic\n")
        self.write("scripts/tool.py", "TOOL = 1\n")
        self.commit("initial build")
        self.git("tag", TAG)

    def git(self, *arguments: str) -> str:
        completed = subprocess.run(
            ["git", "-C", str(self.top), *arguments], capture_output=True, text=True, check=True, env=os.environ
        )
        return completed.stdout.strip()

    def write(self, relative: str, text: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="ascii")
        return path

    def commit(self, message: str) -> str:
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    def head(self) -> str:
        return self.git("rev-parse", "HEAD")

    def event(self, kind: str, evidence: list[Path], revision: str | None = None) -> str:
        self.second += 1
        identifier = event_id(self.second, kind)
        document = {
            "id": identifier,
            "kind": kind,
            "evidence": [
                {"path": path.relative_to(self.root).as_posix(), "sha256": fg._sha256(path)} for path in evidence
            ],
            "git": {"revision": revision or self.head()},
            "recorded_at_utc": f"2026-12-10T00:00:{self.second:02d}Z",
        }
        (self.root / "planning" / "events" / f"{identifier}.json").write_text(json.dumps(document), encoding="ascii")
        return identifier

    def evidence(self, name: str, document: dict[str, Any]) -> Path:
        return self.write(f"planning/evidence/{name}", json.dumps(document, indent=2, sort_keys=True) + "\n")


def rerun_manifest(
    commit: str, decision: str = "ADR 0999", seed: str = "syn-seed-1", label: str = "syn-rerun-1"
) -> bytes:
    document = {
        "schema": campaign.MANIFEST_SCHEMA,
        "kind": "rerun",
        "campaign_id": label,
        "set_label": label,
        "release_candidate": {"commit": commit, "tag": TAG, "images": IMAGES},
        "models": {"primary": "synthetic-primary-model", "fallback": "synthetic-fallback-model"},
        "seal": {"event": event_id(50, "change"), "set_sha256": "c3" * 32},
        "analysis_plan": {"decision": "ADR 0998", "event": event_id(51, "decision")},
        "configurations": [
            {
                "id": "FULL-T",
                "unit": "task",
                "unit_ids": ["syn-r1", "syn-r2"],
                "passes": 1,
                "wiring": "production",
                "topology": "deployed",
                "images": IMAGES,
                "concurrency": [1],
            }
        ],
        "batch_plan_sha256": "d4" * 32,
        "order_sha256": "e5" * 32,
        "harness_commit": "f6" * 20,
        "controller_rule": "syn-rule-1",
        "rerun": {"decision": decision, "seed": seed, "size": 120},
    }
    return json.dumps(document, indent=2, sort_keys=True).encode("ascii")


CLAIMS = list(fg.ADR_0004_CLAIMS[:3])


def build(base: Path, *, name_finding: bool = True, rerun: bool = True, close_after_freeze: bool = False) -> Repo:
    """A repository with one fix after the RC, its decision, rerun and closing records, then the freeze."""
    repo = Repo(base)
    repo.write("scripts/tool.py", "TOOL = 2\n")
    repo.commit("tooling only, outside the guarded tree")
    repo.write("src/service.py", "VALUE = 2\n")
    fix = repo.commit("fix the stale amendment read (ADR 0999)")
    finding = "It fixes failed run syn-t1 of failure mode stale amendment read." if name_finding else "No run named."
    decision = repo.write("planning/decisions/0999-syn-fix.md", f"# ADR 0999: synthetic fix\n\n{finding}\n")
    repo.event("decision", [decision])
    manifest_path = repo.write("evals/manifests/rerun-syn.json", rerun_manifest(fix).decode("ascii"))
    repo.commit("the rerun manifest")
    manifest = campaign.parse_manifest(manifest_path.read_bytes())
    campaign_closing = repo.evidence(
        "syn-campaign-closing.json",
        {
            "schema": campaign.CLOSING_SCHEMA,
            "kind": "campaign",
            "campaign_id": "syn-campaign",
            "runs": [{"run_id": "syn-t1"}, {"run_id": "syn-t2"}],
        },
    )
    round_two = repo.evidence("syn-round-2.json", {"schema": "syn-round-2/1", "runs": [{"run_id": "syn-a1"}]})
    rerun_closing = repo.evidence(
        "syn-rerun-closing.json",
        campaign.closing_record(
            manifest,
            [{"run_id": "syn-r1", "configuration": "FULL-T"}, {"run_id": "syn-r2", "configuration": "FULL-T"}],
            [{"path": "evals/results/syn-rerun.json", "sha256": "0a" * 32}],
            {"FULL-T": {"strict_success": 2, "n": 2}},
        ),
    )
    closings = [campaign_closing, round_two] + ([rerun_closing] if rerun else [])
    if not close_after_freeze:
        for path in closings:
            repo.event("change", [path])
    freeze = repo.evidence(
        "syn-freeze-record.json",
        {
            "schema": fg.FREEZE_SCHEMA,
            "rc_tag": TAG,
            "rc_commit": repo.git("rev-parse", f"{TAG}^{{commit}}"),
            "frozen_commit": fix,
            "images": IMAGES,
            "claim_list": CLAIMS,
            "closing_records": [
                {"kind": kind, "path": path.relative_to(repo.root).as_posix(), "sha256": fg._sha256(path)}
                for kind, path in zip(("campaign", "round-2", "rerun"), closings, strict=False)
            ],
            "run_ids": ["syn-t1", "syn-t2", "syn-a1", "syn-r1", "syn-r2"],
        },
    )
    repo.event("change", [freeze])
    if close_after_freeze:
        for path in closings:
            repo.event("change", [path])
    repo.commit("the freeze record")
    return repo


def run_gate(repo: Repo, *, findings: tuple[str, ...] = ("syn-t1", "syn-a1"), **changes: Any) -> dict[str, Any]:
    reruns = [fg.read_rerun(path) for path in sorted((repo.root / "evals" / "manifests").glob("*.json"))]
    return fg.gate(repo.root, TAG, reruns=reruns, findings=findings, **changes)


class GateTests(unittest.TestCase):
    """T-GATE-56 on a synthetic repository."""

    def setUp(self) -> None:
        patcher = mock.patch.dict(os.environ, CLEAN_GIT)
        patcher.start()
        self.addCleanup(patcher.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)

    def gate_problems(self, result: dict[str, Any]) -> list[str]:
        problems: list[str] = result["checks"]["T-GATE-56"]["problems"]
        return problems

    def test_a_cited_fix_with_its_rerun_before_the_freeze_passes(self) -> None:
        repo = build(self.base)
        result = run_gate(repo)
        self.assertEqual(self.gate_problems(result), [])
        self.assertTrue(result["checks"]["T-GATE-56"]["passed"])
        self.assertEqual(len(result["fixes"]), 1)
        fix = result["fixes"][0]
        self.assertEqual((fix["first_paths"], fix["problem"]), (["src/service.py"], None))
        self.assertEqual(fix["decisions"][0]["findings_named"], ["syn-t1"])
        self.assertEqual(result["reruns"][0]["size"], 120)
        self.assertEqual(result["reruns"][0]["result"], {"FULL-T": {"strict_success": 2, "n": 2}})
        self.assertFalse(result["checks"]["T-FEAT-01"]["passed"])  # the synthetic ledger completes no milestone

    def test_a_guarded_commit_after_the_freeze_fails(self) -> None:
        repo = build(self.base)
        repo.write("deploy/service.yaml", "late: true\n")
        repo.commit("late change (ADR 0999)")
        problems = self.gate_problems(run_gate(repo))
        self.assertTrue(any("after the freeze event" in problem for problem in problems), problems)
        self.assertTrue(any("outside the frozen build" in problem for problem in problems), problems)

    def test_an_uncited_guarded_commit_fails(self) -> None:
        repo = build(self.base)
        repo.git("checkout", "-q", "-b", "side", TAG)
        repo.write("db/schema.sql", "-- changed\n")
        repo.commit("an uncited schema change")
        repo.git("checkout", "-q", "main")
        repo.git("merge", "-q", "--no-ff", "side", "-m", "merge side")
        problems = self.gate_problems(run_gate(repo))
        self.assertTrue(any("cites no decision record" in problem for problem in problems), problems)

    def test_a_clean_merge_counts_only_its_own_changes(self) -> None:
        repo = build(self.base)
        merges = [commit for commit in fg.guarded_commits(repo.root, TAG, "HEAD") if commit.subject.startswith("Merge")]
        self.assertEqual(merges, [])

    def test_a_decision_that_names_no_failure_fails(self) -> None:
        problems = self.gate_problems(run_gate(build(self.base, name_finding=False)))
        self.assertTrue(any("a recorded failure or round-2 finding" in problem for problem in problems), problems)

    def test_a_fix_without_a_listed_rerun_closing_fails(self) -> None:
        problems = self.gate_problems(run_gate(build(self.base, rerun=False)))
        self.assertTrue(any("closing record is not listed" in problem for problem in problems), problems)
        self.assertTrue(any("closing record with the rerun's result" in problem for problem in problems), problems)

    def test_closing_events_after_the_freeze_fail(self) -> None:
        problems = self.gate_problems(run_gate(build(self.base, close_after_freeze=True)))
        self.assertTrue(any("does not follow the event of closing record" in problem for problem in problems), problems)

    def test_a_rerun_on_a_build_without_the_fix_fails(self) -> None:
        repo = build(self.base)
        tag_commit = repo.git("rev-parse", f"{TAG}^{{commit}}")
        repo.write("evals/manifests/rerun-syn.json", rerun_manifest(tag_commit).decode("ascii"))
        problems = self.gate_problems(run_gate(repo))
        self.assertTrue(any("closing record is not listed" in problem for problem in problems), problems)
        self.assertTrue(any("rerun on a build that contains the commit" in problem for problem in problems), problems)

    def test_a_reused_seed_and_a_later_claim_fail(self) -> None:
        repo = build(self.base)
        repo.write("evals/manifests/rerun-syn-2.json", rerun_manifest(repo.head(), label="syn-rerun-2").decode("ascii"))
        record = json.loads((repo.root / "planning/evidence/syn-freeze-record.json").read_text(encoding="ascii"))
        record["claim_list"] = [*CLAIMS, fg.ADR_0004_CLAIMS[3]]
        later = repo.evidence("syn-freeze-record-2.json", record)
        repo.event("change", [later])
        problems = self.gate_problems(run_gate(repo))
        self.assertIn("rerun seed 'syn-seed-1' is used twice", problems)
        self.assertTrue(any("adds the claim" in problem for problem in problems), problems)

    def test_no_freeze_event_and_an_unknown_tag(self) -> None:
        repo = Repo(self.base)
        self.assertIn("no freeze event in the ledger", self.gate_problems(fg.gate(repo.root, TAG)))
        missing = fg.gate(repo.root, "no-such-tag")
        self.assertFalse(missing["passed"])
        self.assertIn("git rev-parse failed", missing["problems"][0])


class FreezeRecordTests(unittest.TestCase):
    """The schema of the freeze record."""

    def test_each_rule(self) -> None:
        sound: dict[str, Any] = {
            "schema": fg.FREEZE_SCHEMA,
            "rc_tag": TAG,
            "rc_commit": "1a" * 20,
            "frozen_commit": "1a" * 20,
            "images": IMAGES,
            "claim_list": CLAIMS,
            "closing_records": [
                {"kind": "campaign", "path": "planning/evidence/a.json", "sha256": "2b" * 32},
                {"kind": "round-2", "path": "planning/evidence/b.json", "sha256": "3c" * 32},
            ],
            "run_ids": ["syn-1"],
        }
        self.assertEqual(fg.freeze_record_problems(sound), [])
        cases: list[tuple[str, Any, str]] = [
            ("rc_commit", "short", "rc_commit is not a commit id"),
            ("images", [{"service": "desk", "digest": "sha256:short"}], "image desk has no sha256 digest"),
            ("claim_list", "one", "claim_list is not a list of names"),
            ("closing_records", sound["closing_records"][:1], "closing record of round 2"),
            ("closing_records", [{"kind": "other", "path": "x.json", "sha256": "z"}], "exactly one closing record"),
            ("run_ids", ["syn-1", "syn-1"], "a run id is listed twice"),
        ]
        for key, value, fragment in cases:
            with self.subTest(key=key, fragment=fragment):
                self.assertIn(fragment, "; ".join(fg.freeze_record_problems({**sound, key: value})))
        self.assertEqual(
            fg.freeze_record_problems({"schema": "x"}), [f"the freeze record's schema is not {fg.FREEZE_SCHEMA}"]
        )


class ClaimTests(unittest.TestCase):
    """T-FEAT-01 on the real ledger and the M4 to M8 acceptance reports, read-only."""

    def test_the_adr_0004_claims_pass_on_the_m4_to_m8_reports(self) -> None:
        result = fg.claims(ASSIGNMENT_ROOT, list(fg.ADR_0004_CLAIMS))
        self.assertEqual(result["problems"], [])
        self.assertTrue(result["passed"])
        self.assertEqual([entry["milestone"] for entry in result["features"]], ["M4", "M6", "M5", "M8", "M7"])
        self.assertTrue(
            all(entry["waived"] == 0 and entry["pass"] == entry["checks"] > 0 for entry in result["features"])
        )

    def test_each_failing_condition(self) -> None:
        two = fg.claims(ASSIGNMENT_ROOT, list(fg.ADR_0004_CLAIMS[:2]))
        self.assertIn("fewer than 3", "; ".join(two["problems"]))
        spelled = fg.claims(ASSIGNMENT_ROOT, [*fg.ADR_0004_CLAIMS[:2], "Agentic RAG With Iterative Retrieval"])
        self.assertIn("not one of the seven menu names", "; ".join(spelled["problems"]))
        unbuilt = fg.claims(ASSIGNMENT_ROOT, [*fg.ADR_0004_CLAIMS[:2], fg.MENU[5]])
        self.assertIn("no feature milestone builds it", "; ".join(unbuilt["problems"]))
        twice = fg.claims(ASSIGNMENT_ROOT, [*fg.ADR_0004_CLAIMS[:3], fg.ADR_0004_CLAIMS[0]])
        self.assertIn("is claimed twice", "; ".join(twice["problems"]))
        with mock.patch.object(fg, "milestone_status", return_value={}):
            pending = fg.claims(ASSIGNMENT_ROOT, list(fg.ADR_0004_CLAIMS[:3]))
        self.assertIn("M4 is pending, not complete", "; ".join(pending["problems"]))

    def test_report_counts(self) -> None:
        report = {"checks": [{"status": "pass"}, {"status": "waived"}, {"status": "open"}]}
        self.assertEqual(fg.report_counts(report), {"checks": 3, "pass": 1, "waived": 1, "other": 1})


class CommandTests(unittest.TestCase):
    """The command line writes its JSON once and never overwrites it."""

    def test_gate_command_writes_once(self) -> None:
        with clean_git(), tempfile.TemporaryDirectory() as folder:
            repo = build(Path(folder))
            out = Path(folder) / "gate.json"
            manifest = repo.root / "evals" / "manifests" / "rerun-syn.json"
            modes = Path(folder) / "modes.json"
            modes.write_text(
                json.dumps(
                    {
                        "schema": "a4-failure-modes/1",
                        "campaign_id": "syn-campaign",
                        "modes": [
                            {
                                "name": "stale amendment read",
                                "trigger": "synthetic",
                                "run_ids": ["syn-t1"],
                                "mitigation": "synthetic",
                                "no_mitigation_reason": None,
                                "decision": "ADR 0999",
                                "result_after_mitigation": "synthetic",
                            }
                        ],
                    }
                ),
                encoding="ascii",
            )
            argv = ["--root", str(repo.root), "gate", "--rc-tag", TAG, "--rerun-manifest", str(manifest)]
            argv += ["--failure-modes", str(modes), "--out", str(out)]
            with mock.patch("sys.stdout"), mock.patch("sys.stderr"):
                self.assertEqual(fg.main(argv), 1)  # T-GATE-56 passes; T-FEAT-01 fails on the synthetic ledger
                written = json.loads(out.read_text(encoding="ascii"))
                self.assertTrue(written["checks"]["T-GATE-56"]["passed"], written["checks"]["T-GATE-56"]["problems"])
                self.assertEqual(fg.main(argv), 2)


if __name__ == "__main__":
    unittest.main()
