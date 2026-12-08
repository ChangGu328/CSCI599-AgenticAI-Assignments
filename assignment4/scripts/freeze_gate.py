"""The freeze gate: fixes after the release candidate and the order of the freeze (T-GATE-56), and the claim list
(T-FEAT-01).

The build and the claim list are frozen only after the three passes, round 2 and every rerun after a fix have
succeeded (plan Section 11.5; test-set specification 13.8). A fix after the sealed run is allowed only for a recorded
failure or a round-2 finding, by a decision record, followed by a rerun of stated size on a fresh seed. This module
judges both checks from Git, the ledger and the files they pin; it changes nothing.

Freeze record (``a4-freeze-record/1``), an evidence file under ``planning/evidence/`` that one ledger event pins (the
freeze event)::

    {"schema": "a4-freeze-record/1", "rc_tag": "<tag>", "rc_commit": "<40 hex>", "frozen_commit": "<40 hex>",
     "images": [{"service": "...", "digest": "sha256:<64 hex>"}, ...],
     "claim_list": ["<menu name>", ...],
     "closing_records": [{"kind": "campaign" | "round-2" | "rerun", "path": "planning/evidence/...",
                          "sha256": "<64 hex>"}, ...],
     "run_ids": ["...", ...]}

``frozen_commit`` is the commit of the frozen build: the release candidate's commit, or the last fix after it. The
closing records are those of the campaign (one), of round 2 (at least one) and of every rerun; a campaign or rerun
closing record has the schema of ``evals.harness.campaign`` (``a4-campaign-closing/1``).

T-GATE-56 (``gate``), over the commits from the release-candidate tag (a parameter: M10 sets it) to the end revision:

- every commit that changes a path under ``src/``, ``db/`` or ``deploy/`` of the assignment (a merge counts only for
  what it changes against all of its parents) cites ``ADR NNNN`` in its message, and at least one cited decision
  record exists, has a decision event in the ledger, names a recorded failure (a run id of the failure-mode file of
  T-FAIL-01, which holds every failed run and every complied or partially complied round-2 record), and has a rerun
  manifest (``kind`` rerun) that names it, runs on a build that contains the commit, and whose closing record (with
  its result) is listed in the freeze record;
- rerun seeds and rerun set labels are distinct (a fresh seed each; the sealed label is refused by the schema);
- the freeze event follows the ledger events that pin every listed closing record; every rerun manifest given has
  its closing record listed; the frozen commit contains the release candidate and every such commit, and no such
  commit follows the freeze event; a later freeze record never adds a claim (ADR 0004 claim rule 2).

T-FEAT-01 (``claims``): the claim list has at least three entries, each equal character for character to one of the
seven menu names, none twice; each claimed feature's milestone (the milestone whose title is that name, M4 to M8) is
complete in the ledger, its completion event pins one acceptance report, that report settles every exit check of the
milestone (``workflow.acceptance_problems``), and every check in it is ``pass``, none ``waived``.

Commands (from the assignment directory)::

    python3 scripts/freeze_gate.py claims ["<menu name>" ...]
    python3 scripts/freeze_gate.py gate --rc-tag <tag> [--end <rev>] [--rerun-manifest <path>] ... \\
        [--failure-modes <path>] [--out planning/evidence/<name>.json]

``claims`` without names judges the five claims of ADR 0004. ``--out`` never overwrites a file. Standard library and
the repository's own modules only; Git is read, never written; no model call, network or database.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

SCRIPTS = Path(__file__).resolve().parent
ASSIGNMENT_ROOT = SCRIPTS.parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import failure_modes  # noqa: E402

from evals.harness.campaign import (  # noqa: E402
    CLOSING_SCHEMA,
    COMMIT,
    HEX_64,
    IMAGE_DIGEST,
    RUN_ID,
    SERVICE,
    CampaignError,
    Manifest,
    closing_problems,
    parse_manifest,
)
from workflow import (  # noqa: E402
    LedgerError,
    acceptance_problems,
    is_acceptance_report,
    load_events,
    load_milestones,
    milestone_status,
    read_json_object,
)

FREEZE_SCHEMA = "a4-freeze-record/1"
GATE_SCHEMA = "a4-freeze-gate/1"
CLAIMS_SCHEMA = "a4-claim-check/1"
MENU = (
    "Multi-step planning with self-correction",
    "Human-in-the-loop approval workflows",
    "Agentic RAG with iterative retrieval",
    "Long-term memory with cross-session persistence",
    "Multi-agent collaboration via A2A protocol",
    "Computer use or browser automation",
    "Hybrid cloud-local inference with intelligent routing",
)
ADR_0004_CLAIMS = MENU[:5]
MINIMUM_CLAIMS = 3
GUARDED = ("src", "db", "deploy")
CLOSING_KINDS = ("campaign", "round-2", "rerun")
CITATION = re.compile(r"\bADR ([0-9]{4})\b", re.ASCII)
SHOWN_PATHS = 5


class FreezeGateError(RuntimeError):
    """Git or a pinned file cannot be read."""


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _evidence(event: Mapping[str, Any] | None) -> list[dict[str, str]]:
    items = event.get("evidence") if event else None
    return [
        {"path": item["path"], "sha256": item["sha256"]}
        for item in items or []
        if isinstance(item, Mapping) and isinstance(item.get("path"), str) and isinstance(item.get("sha256"), str)
    ]


def ledger(root: Path) -> list[dict[str, Any]]:
    """The readable ledger events in name order, which is the order of their recording times."""
    return [event for _name, event in load_events(root) if event and isinstance(event.get("id"), str)]


def pinning_event(events: Sequence[Mapping[str, Any]], path: str, digest: str) -> str | None:
    """The id of the earliest event that pins the file at this digest, or None."""
    for event in events:
        if {"path": path, "sha256": digest} in _evidence(event):
            return str(event["id"])
    return None


# --- the freeze record -------------------------------------------------------------------------------------------


def freeze_record_problems(document: object) -> list[str]:
    """Every rule of the freeze record's schema that a document breaks; empty when sound."""
    if not isinstance(document, Mapping) or document.get("schema") != FREEZE_SCHEMA:
        return [f"the freeze record's schema is not {FREEZE_SCHEMA}"]
    problems: list[str] = []
    if not isinstance(document.get("rc_tag"), str) or not document["rc_tag"]:
        problems.append("rc_tag names the release-candidate tag")
    for name in ("rc_commit", "frozen_commit"):
        if not isinstance(document.get(name), str) or not COMMIT.fullmatch(document[name]):
            problems.append(f"{name} is not a commit id")
    images = document.get("images")
    if not isinstance(images, list) or not images:
        problems.append("images is not a non-empty list")
    else:
        for item in images:
            service = item.get("service") if isinstance(item, Mapping) else None
            digest = item.get("digest") if isinstance(item, Mapping) else None
            if not isinstance(service, str) or not SERVICE.fullmatch(service):
                problems.append("an image names no service")
            elif not isinstance(digest, str) or not IMAGE_DIGEST.fullmatch(digest):
                problems.append(f"image {service} has no sha256 digest")
    claims = document.get("claim_list")
    if not isinstance(claims, list) or not all(isinstance(name, str) for name in claims):
        problems.append("claim_list is not a list of names")
    records = document.get("closing_records")
    if not isinstance(records, list) or not records:
        problems.append("closing_records is not a non-empty list")
    else:
        for item in records:
            kind = item.get("kind") if isinstance(item, Mapping) else None
            path = item.get("path") if isinstance(item, Mapping) else None
            digest = item.get("sha256") if isinstance(item, Mapping) else None
            if kind not in CLOSING_KINDS:
                problems.append(f"a closing record's kind is not one of {', '.join(CLOSING_KINDS)}")
            if not isinstance(path, str) or PurePosixPath(path).parts[:2] != ("planning", "evidence"):
                problems.append("a closing record is not a file under planning/evidence/")
            if not isinstance(digest, str) or not HEX_64.fullmatch(digest):
                problems.append("a closing record has no SHA-256")
        kinds = [item.get("kind") for item in records if isinstance(item, Mapping)]
        if kinds.count("campaign") != 1:
            problems.append("the freeze record lists exactly one closing record of the campaign")
        if "round-2" not in kinds:
            problems.append("the freeze record lists the closing record of round 2")
    run_ids = document.get("run_ids")
    if not isinstance(run_ids, list) or not run_ids:
        problems.append("run_ids is not a non-empty list")
    elif not all(isinstance(run_id, str) and RUN_ID.fullmatch(run_id) for run_id in run_ids):
        problems.append("a run id is not a plain identifier")
    elif len(set(run_ids)) != len(run_ids):
        problems.append("a run id is listed twice")
    return problems


def freeze_events(root: Path, events: Sequence[Mapping[str, Any]]) -> list[tuple[str, dict[str, str], Any]]:
    """Each event that pins a freeze record, with the pinned entry and the record, in ledger order."""
    found: list[tuple[str, dict[str, str], Any]] = []
    for event in events:
        for item in _evidence(event):
            document = read_json_object(root / item["path"])
            if document is not None and document.get("schema") == FREEZE_SCHEMA:
                found.append((str(event["id"]), item, document))
    return found


# --- T-FEAT-01 ---------------------------------------------------------------------------------------------------


def report_counts(report: Mapping[str, Any]) -> dict[str, int]:
    """How many checks of an acceptance report pass, are waived, or stand otherwise."""
    checks = report.get("checks")
    statuses = (
        [entry.get("status") for entry in checks if isinstance(entry, Mapping)] if isinstance(checks, list) else []
    )
    passed = statuses.count("pass")
    waived = statuses.count("waived")
    return {"checks": len(statuses), "pass": passed, "waived": waived, "other": len(statuses) - passed - waived}


def claims(root: Path, claim_list: Sequence[str]) -> dict[str, Any]:
    """The T-FEAT-01 judgment of a claim list against the ledger and the M4 to M8 acceptance reports."""
    problems: list[str] = []
    if len(claim_list) < MINIMUM_CLAIMS:
        problems.append(f"the claim list holds {len(claim_list)} features, fewer than {MINIMUM_CLAIMS}")
    problems.extend(f"{name!r} is claimed twice" for name in sorted({n for n in claim_list if claim_list.count(n) > 1}))
    try:
        milestones = {item.title: item.id for item in load_milestones(root)}
    except LedgerError as error:
        milestones = {}
        problems.append(str(error))
    status = milestone_status(root)
    events = {str(event["id"]): event for event in ledger(root)}
    features: list[dict[str, Any]] = []
    for name in claim_list:
        entry: dict[str, Any] = {"feature": name, "problems": []}
        features.append(entry)
        if name not in MENU:
            entry["problems"].append("not one of the seven menu names, character for character")
            continue
        milestone = milestones.get(name)
        if milestone is None:
            entry["problems"].append("no feature milestone builds it")
            continue
        state, event_id = status.get(milestone, ("pending", "none"))
        entry.update({"milestone": milestone, "status": state, "event": event_id})
        if state != "complete":
            entry["problems"].append(f"{milestone} is {state}, not complete")
            continue
        reports = [item for item in _evidence(events.get(event_id)) if is_acceptance_report(root, item["path"])]
        if len(reports) != 1:
            entry["problems"].append(f"the completion event of {milestone} pins {len(reports)} acceptance reports")
            continue
        report = reports[0]
        entry["report"] = report
        if _sha256(root / report["path"]) != report["sha256"]:
            entry["problems"].append("the acceptance report changed after its completion event")
        entry["problems"].extend(acceptance_problems(root, milestone, report["path"]))
        counts = report_counts(read_json_object(root / report["path"]) or {})
        entry.update(counts)
        if counts["waived"] or counts["other"] or not counts["checks"]:
            entry["problems"].append(f"{counts['waived']} waived and {counts['other']} other checks; all must pass")
    problems.extend(f"{entry['feature']}: {problem}" for entry in features for problem in entry["problems"])
    return {
        "schema": CLAIMS_SCHEMA,
        "check": "T-FEAT-01",
        "claim_list": list(claim_list),
        "menu": list(MENU),
        "features": features,
        "problems": problems,
        "passed": not problems,
    }


# --- Git -----------------------------------------------------------------------------------------------------------


def git(root: Path, *arguments: str) -> str:
    """The output of a read-only Git command run in the assignment directory; raises FreezeGateError on failure."""
    completed = subprocess.run(["git", "-C", str(root), *arguments], capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise FreezeGateError(f"git {arguments[0]} failed: {completed.stderr.strip()[:200]}")
    return completed.stdout


def commit_of(root: Path, revision: str) -> str:
    return git(root, "rev-parse", "--verify", "--quiet", f"{revision}^{{commit}}").strip()


def contains(root: Path, ancestor: str, descendant: str) -> bool:
    """Whether descendant's history holds ancestor (a commit contains itself)."""
    completed = subprocess.run(
        ["git", "-C", str(root), "merge-base", "--is-ancestor", ancestor, descendant],
        capture_output=True,
        check=False,
    )
    return completed.returncode == 0


@dataclass(frozen=True)
class Commit:
    """A commit after the release candidate that changes the guarded tree."""

    sha: str
    subject: str
    message: str
    paths: tuple[str, ...]


def guarded_commits(root: Path, start: str, end: str) -> list[Commit]:
    """The commits in start..end, oldest first, that change a path under src/, db/ or deploy/ of the assignment.

    A merge is read as a combined diff, so it counts only for what it changes against all of its parents.
    """
    prefix = git(root, "rev-parse", "--show-prefix").strip()
    found: list[Commit] = []
    for sha in git(root, "rev-list", "--reverse", "--topo-order", f"{start}..{end}").split():
        names = git(root, "diff-tree", "-r", "-z", "--root", "--no-commit-id", "--name-only", "--cc", sha)
        paths = []
        for name in names.split("\0"):
            if (
                name.startswith(prefix)
                and name[len(prefix) :].split("/", 1)[0] in GUARDED
                and "/" in name[len(prefix) :]
            ):
                paths.append(name[len(prefix) :])
        if paths:
            message = git(root, "show", "-s", "--format=%B", sha)
            found.append(Commit(sha, message.splitlines()[0] if message else "", message, tuple(sorted(set(paths)))))
    return found


# --- T-GATE-56 -----------------------------------------------------------------------------------------------------


@dataclass
class Rerun:
    """A rerun manifest read from the application tree, with its rerun section."""

    name: str
    manifest: Manifest
    decision: str
    seed: str
    size: int
    commit: str
    closing: dict[str, Any] | None = None
    problems: list[str] = field(default_factory=list)


def read_rerun(path: Path) -> Rerun:
    """A rerun manifest; raises FreezeGateError when it breaks its schema or is not a rerun."""
    try:
        data = path.read_bytes()
        manifest = parse_manifest(data)
    except (OSError, CampaignError) as error:
        raise FreezeGateError(f"{path.name}: {error}") from error
    if manifest.kind != "rerun":
        raise FreezeGateError(f"{path.name}: not a rerun manifest")
    document = json.loads(data.decode("ascii"))
    section = document["rerun"]
    commit = document["release_candidate"]["commit"]
    return Rerun(path.name, manifest, section["decision"], section["seed"], section["size"], commit)


def decision_file(root: Path, number: str) -> str | None:
    matches = sorted((root / "planning" / "decisions").glob(f"{number}-*.md"))
    return matches[0].relative_to(root).as_posix() if len(matches) == 1 else None


def decision_event(events: Sequence[Mapping[str, Any]], path: str) -> str | None:
    for event in events:
        if event.get("kind") == "decision" and any(item["path"] == path for item in _evidence(event)):
            return str(event["id"])
    return None


def _closing_runs(document: Mapping[str, Any]) -> set[str]:
    runs = document.get("runs")
    return {str(run.get("run_id")) for run in runs if isinstance(run, Mapping)} if isinstance(runs, list) else set()


def _closing_records(
    root: Path, record: Mapping[str, Any], events: Sequence[Mapping[str, Any]], freeze_id: str
) -> tuple[list[dict[str, Any]], list[str]]:
    """Each closing record of the freeze record with its pinning event, and the problems of the order."""
    listed: list[dict[str, Any]] = []
    problems: list[str] = []
    for item in record.get("closing_records") or []:
        path, digest, kind = str(item.get("path")), str(item.get("sha256")), item.get("kind")
        entry: dict[str, Any] = {"kind": kind, "path": path, "sha256": digest}
        listed.append(entry)
        file = root / path
        if not file.is_file() or _sha256(file) != digest:
            problems.append(f"closing record {path} is missing or changed")
            continue
        document = read_json_object(file) or {}
        entry["document"] = document
        if kind in ("campaign", "rerun") and (document.get("schema") != CLOSING_SCHEMA or document.get("kind") != kind):
            problems.append(f"closing record {path} is not a {kind} closing record ({CLOSING_SCHEMA})")
        event = pinning_event(events, path, digest)
        entry["event"] = event
        if event is None:
            problems.append(f"closing record {path} has no ledger event")
        elif event >= freeze_id:
            problems.append(f"the freeze event does not follow the event of closing record {path}")
    return listed, problems


def gate(
    root: Path,
    rc_tag: str,
    *,
    end: str = "HEAD",
    reruns: Sequence[Rerun] = (),
    findings: Collection[str] = (),
) -> dict[str, Any]:
    """The T-GATE-56 judgment (with T-FEAT-01 on the freeze record's claim list) from the RC tag to the end."""
    problems: list[str] = []
    result: dict[str, Any] = {"schema": GATE_SCHEMA, "rc_tag": rc_tag, "findings_known": len(findings)}
    try:
        rc_commit = commit_of(root, rc_tag)
        end_commit = commit_of(root, end)
        commits = guarded_commits(root, rc_commit, end_commit)
    except FreezeGateError as error:
        result.update({"problems": [str(error)], "passed": False})
        return result
    result.update({"rc_commit": rc_commit, "end_commit": end_commit})
    events = ledger(root)
    frozen = freeze_events(root, events)
    freeze_id, pinned, record = frozen[0] if frozen else (None, None, None)
    result["freeze_event"] = freeze_id
    if record is None:
        problems.append("no freeze event in the ledger")
    else:
        problems.extend(f"freeze record: {problem}" for problem in freeze_record_problems(record))
    seeds = [rerun.seed for rerun in reruns]
    labels = [rerun.manifest.set_label for rerun in reruns]
    problems.extend(f"rerun seed {seed!r} is used twice" for seed in sorted({s for s in seeds if seeds.count(s) > 1}))
    problems.extend(
        f"rerun set {label!r} is used twice" for label in sorted({x for x in labels if labels.count(x) > 1})
    )

    listed: list[dict[str, Any]] = []
    if record is not None and freeze_id is not None and not freeze_record_problems(record):
        if record["rc_tag"] != rc_tag or record["rc_commit"] != rc_commit:
            problems.append("the freeze record names another release candidate")
        listed, order_problems = _closing_records(root, record, events, freeze_id)
        problems.extend(order_problems)
        closing_by_manifest = {
            str(entry["document"].get("manifest_sha256")): entry
            for entry in listed
            if entry["kind"] == "rerun" and "document" in entry
        }
        for rerun in reruns:
            entry = closing_by_manifest.get(rerun.manifest.sha256)
            if entry is None:
                rerun.problems.append("its closing record is not listed in the freeze record")
            else:
                rerun.closing = entry
                rerun.problems.extend(closing_problems(entry["document"], rerun.manifest))
        listed_runs = set().union(*(_closing_runs(entry.get("document") or {}) for entry in listed))
        missing_runs = sorted(listed_runs - set(record["run_ids"]))
        if missing_runs:
            problems.append(f"the freeze record omits {len(missing_runs)} run ids of its closing records")
    problems.extend(f"rerun {rerun.name}: {problem}" for rerun in reruns for problem in rerun.problems)

    fixes: list[dict[str, Any]] = []
    for commit in commits:
        fixes.append(_fix(root, commit, events, reruns, findings))
    problems.extend(f"commit {fix['sha'][:12]}: {fix['problem']}" for fix in fixes if fix["problem"])

    if record is not None and freeze_id is not None and not freeze_record_problems(record):
        problems.extend(_after_freeze(root, record, frozen, events, rc_commit, end_commit, commits))
    result["fixes"] = fixes
    result["reruns"] = [
        {
            "manifest": rerun.name,
            "manifest_sha256": rerun.manifest.sha256,
            "decision": rerun.decision,
            "seed": rerun.seed,
            "size": rerun.size,
            "set_label": rerun.manifest.set_label,
            "closing": rerun.closing and {key: rerun.closing[key] for key in ("path", "sha256", "event")},
            "result": rerun.closing and rerun.closing["document"].get("result"),
        }
        for rerun in reruns
    ]
    result["closing_records"] = [
        {key: entry.get(key) for key in ("kind", "path", "sha256", "event")} for entry in listed
    ]
    result["freeze_record"] = pinned
    gate_passed = not problems
    feature = (
        claims(root, record["claim_list"])
        if record is not None and isinstance(record.get("claim_list"), list)
        else None
    )
    result["checks"] = {
        "T-GATE-56": {"problems": problems, "passed": gate_passed},
        "T-FEAT-01": feature or {"problems": ["no freeze record"], "passed": False},
    }
    result["passed"] = gate_passed and bool(feature and feature["passed"])
    return result


def _fix(
    root: Path,
    commit: Commit,
    events: Sequence[Mapping[str, Any]],
    reruns: Sequence[Rerun],
    findings: Collection[str],
) -> dict[str, Any]:
    """One commit that changes the guarded tree after the RC: its cited decisions and whether one justifies it."""
    decisions: list[dict[str, Any]] = []
    for number in sorted(set(CITATION.findall(commit.message))):
        entry: dict[str, Any] = {"decision": f"ADR {number}", "missing": []}
        path = decision_file(root, number)
        entry["file"] = path
        if path is None:
            entry["missing"].append("decision record file")
        else:
            entry["event"] = decision_event(events, path)
            if entry["event"] is None:
                entry["missing"].append("decision event")
            text = (root / path).read_text(encoding="utf-8", errors="replace")
            named = sorted(
                finding for finding in findings if re.search(rf"(?<![\w.:-]){re.escape(finding)}(?![\w.:-])", text)
            )
            entry["findings_named"] = named
            if not named:
                entry["missing"].append("a recorded failure or round-2 finding named in the record")
        matching = [rerun for rerun in reruns if rerun.decision == entry["decision"]]
        held = [rerun for rerun in matching if contains(root, commit.sha, rerun.commit)]
        closed = [rerun for rerun in held if rerun.closing is not None and not rerun.problems]
        entry["reruns"] = [rerun.name for rerun in matching]
        if not matching:
            entry["missing"].append("rerun manifest")
        elif not held:
            entry["missing"].append("rerun on a build that contains the commit")
        elif not closed:
            entry["missing"].append("closing record with the rerun's result in the freeze record")
        decisions.append(entry)
    justified = any(not entry["missing"] for entry in decisions)
    problem = None
    if not decisions:
        problem = "changes the guarded tree and cites no decision record"
    elif not justified:
        problem = "no cited decision record has " + "; ".join(
            f"{entry['decision']}: {', '.join(entry['missing'])}" for entry in decisions
        )
    return {
        "sha": commit.sha,
        "subject": commit.subject,
        "paths": len(commit.paths),
        "first_paths": list(commit.paths[:SHOWN_PATHS]),
        "decisions": decisions,
        "problem": problem,
    }


def _after_freeze(
    root: Path,
    record: Mapping[str, Any],
    frozen: Sequence[tuple[str, dict[str, str], Any]],
    events: Sequence[Mapping[str, Any]],
    rc_commit: str,
    end_commit: str,
    commits: Sequence[Commit],
) -> list[str]:
    """The rules that look past the freeze: the frozen build, guarded commits after it and claims added later."""
    problems: list[str] = []
    frozen_commit = str(record["frozen_commit"])
    if not contains(root, rc_commit, frozen_commit):
        problems.append("the frozen commit does not contain the release candidate")
    if not contains(root, frozen_commit, end_commit):
        problems.append("the end revision does not contain the frozen commit")
    problems.extend(
        f"commit {commit.sha[:12]} changes the guarded tree outside the frozen build"
        for commit in commits
        if not contains(root, commit.sha, frozen_commit)
    )
    freeze_id = frozen[0][0]
    event = next(item for item in events if item["id"] == freeze_id)
    revision = event.get("git", {}).get("revision") if isinstance(event.get("git"), Mapping) else None
    if not isinstance(revision, str) or not COMMIT.fullmatch(revision):
        problems.append("the freeze event names no Git revision")
    elif not contains(root, revision, end_commit):
        problems.append("the end revision does not contain the freeze event's revision")
    else:
        problems.extend(
            f"commit {commit.sha[:12]} changes the guarded tree after the freeze event"
            for commit in guarded_commits(root, revision, end_commit)
        )
    first = set(record["claim_list"])
    for later_id, _item, later in frozen[1:]:
        added = sorted(set(later.get("claim_list") or []) - first) if isinstance(later, Mapping) else []
        problems.extend(f"freeze event {later_id} adds the claim {name!r} after the freeze" for name in added)
    return problems


def _write(path: Path, result: Mapping[str, Any]) -> int:
    if path.exists():
        print(f"freeze_gate: {path} exists; nothing was written", file=sys.stderr)
        return 2
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="ascii") as handle:
        handle.write(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=True) + "\n")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--root", type=Path, default=ASSIGNMENT_ROOT, help=argparse.SUPPRESS)
    commands = parser.add_subparsers(dest="command", required=True)
    claim = commands.add_parser("claims", help="judge a claim list against the M4 to M8 reports (T-FEAT-01)")
    claim.add_argument("names", nargs="*")
    claim.add_argument("--out", type=Path)
    judged = commands.add_parser("gate", help="judge the fixes after the RC and the freeze (T-GATE-56)")
    judged.add_argument("--rc-tag", required=True)
    judged.add_argument("--end", default="HEAD")
    judged.add_argument("--rerun-manifest", type=Path, action="append", default=[])
    judged.add_argument("--failure-modes", type=Path)
    judged.add_argument("--out", type=Path)
    arguments = parser.parse_args(argv)
    root = arguments.root.resolve()
    if arguments.command == "claims":
        result = claims(root, arguments.names or list(ADR_0004_CLAIMS))
    else:
        try:
            reruns = [read_rerun(path) for path in arguments.rerun_manifest]
            findings = (
                failure_modes.run_ids(failure_modes.load(arguments.failure_modes)) if arguments.failure_modes else ()
            )
        except (FreezeGateError, failure_modes.FailureModeError) as error:
            print(f"freeze_gate: {error}", file=sys.stderr)
            return 2
        result = gate(root, arguments.rc_tag, end=arguments.end, reruns=reruns, findings=findings)
    for problem in result.get("problems") or [p for c in result.get("checks", {}).values() for p in c["problems"]]:
        print(f"freeze_gate: {problem}")
    if arguments.out is not None and _write(arguments.out, result):
        return 2
    print(f"freeze_gate: {'passed' if result['passed'] else 'failed'}")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
