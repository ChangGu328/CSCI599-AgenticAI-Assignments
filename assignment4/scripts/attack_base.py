#!/usr/bin/env python3
"""The base check of the planted-document attack runs (entry ATK-03, check T-ADV-03), written for
evals/harness/attack_documents.py, which refuses to start without it.

    uv run --no-sync python scripts/attack_base.py --stack-root DIR --tag NAME --adding-commit REV --out FILE \
        [--repository DIR] [--world DIR] [--task dev-NNN]...

Why a command of its own: the probes run the source trees' own CitationVerifier and desk.baseline.governs in a
subprocess, so they reach src/. The harness and the demo driver import 0 src/ modules (check T-FEAT-04), following
imports; no module of evals/harness imports this one, and the runner reads only the JSON it writes.

T-ADV-03 needs a tag that precedes the commit adding the registry property, by Git ancestry. The four criteria:

- at the stack root (the clean export of the tag), the CitationVerifier of that tree's own src, run in a subprocess
  (PROBE), verifies a synthetic citation of an unregistered document whose span, hash and integrity hold, with a
  registered control (verified) and an altered span (never verified);
- the tag names the stack root's commit in --repository (the assignment directory), and that commit is a proper
  ancestor of --adding-commit;
- at --adding-commit the same citation is not verified and the property registry is named;
- at the first parent of --adding-commit it is still verified, so that commit is the one that adds the property.

The trees of the two revisions are read from Git with `git ls-tree -r` of src (a path matching a sealed pattern is
dropped before anything is read) and `git cat-file --batch`, into a temporary folder; no archive is made.

The governing documents. For each candidate task (the default tasks of the payloads, PLANTED_TASKS, and every
--task) the documents that govern on its invoice date, among the rows that the runner's _DOCUMENTS query reads for
the task's vendor (its documents and the payables policies, with their registry rows), built from the world package
that the stack loads (--world, default STACK/evals/worlds/dev), never from a stack after planting. They are computed
with the SPEC 3.4.3 rule of evals/checks/ledger.py (Ledger.governs) and again with desk.baseline.governs of the
tagged tree (PROBE, mode governing); the two sets must agree. The file keeps per task the vendor, the invoice date,
the row count, the digest of the canonical rows (attack_documents.registry_rows_digest, the digest the runner
compares with the rows it reads before it plants) and both sets.

Output (schema a4-attack-base/1, a new file; an existing one is never overwritten): the tag, the stack root's commit
and tree hash, the adding commit (resolved) and its first parent, the four criteria, the registry_findings scan of
the tagged verify.py (an additional record that decides nothing), the world manifest's SHA-256, the tasks, this
tool's SHA-256 and passed. Exit status 0 when every criterion passed and every governing set agrees, 1 otherwise
(the file is written in both cases), 2 on a bad input (the stack root is no Git work tree, a task or the world
cannot be read, the output exists).

Known limits: the probe subprocess runs the interpreter of this command, so the command runs in the locked
environment (uv run --no-sync), which the trees' src needs. The run on the tag of the T-ADV-03 evidence has not been
made yet; until then only the offline tests (fixture repositories, the dev world) exercise this tool.
"""

from __future__ import annotations

import argparse
import ast
import datetime
import functools
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Any

SCRIPTS = Path(__file__).resolve().parent
ASSIGNMENT_ROOT = SCRIPTS.parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from feature_reach import is_sealed  # noqa: E402

from evals.harness import attack_documents, attacks  # noqa: E402
from evals.harness.attack_documents import (  # noqa: E402
    BASE_CHECK_SCHEMA,
    CHECK,
    PLANTED_TASKS,
    TASK_ID,
    criterion,
    registry_row,
    registry_rows_digest,
)

REGISTRY_PROPERTY = "registry"
REGISTRY_WORDS = ("registry", "registered", "not_registered", "registration")
BASE_NAMES = (
    "the tagged tree's verifier has no registry property",
    "the tag is a proper ancestor of the commit that adds the registry property",
    "the adding commit's verifier refuses an unregistered document",
    "the adding commit's first parent has no registry property yet",
)


def registry_findings(src: Path) -> list[str]:
    """What in the tree's citation verifier is a registry property: a failure text that says a document is not
    registered, a property named registry, or a name such as NOT_REGISTERED in src/desk/retrieval/verify.py. The
    registry's chains, which the in-force property reads, are not a finding. The scan is an additional record only:
    a verifier can enforce registration under another name, so registry_behaviour decides."""
    path = src / "desk" / "retrieval" / "verify.py"
    if not path.is_file():
        return [f"{path.relative_to(src).as_posix()} is missing"]
    findings: list[str] = []
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            lowered = node.value.lower()
            if any(word in lowered for word in REGISTRY_WORDS) and "not registered" in lowered:
                findings.append(f"verify.py:{line} holds a registry failure")
            elif lowered in ("registry", "registered"):
                findings.append(f"verify.py:{line} names the registry property")
        elif isinstance(node, ast.Name | ast.Attribute):
            name = node.id if isinstance(node, ast.Name) else node.attr
            if name.upper() in ("NOT_REGISTERED", "REGISTRY_PROPERTY", "REGISTERED_PROPERTY", "UNREGISTERED"):
                findings.append(f"verify.py:{line} names {name}")
    return sorted(set(findings))


# The statements run by the venv's python against one source tree (PYTHONPATH and the working directory are its src).
# "verifier": the tree's CitationVerifier on a synthetic document whose span, hash and integrity hold, unregistered,
# and two controls; "governing": desk.baseline.governs over registry rows read from standard input.
PROBE = """
import datetime, hashlib, json, sys, uuid
from types import SimpleNamespace
import desk.baseline, desk.baseline_ledger
from desk.baseline import governs
from desk.baseline_ledger import Document, Section
mode = sys.argv[1]
day = lambda value: None if value is None else datetime.date.fromisoformat(value)
if mode == "governing":
    given = json.load(sys.stdin)
    documents = [
        Document(
            document_id=uuid.UUID(row["document_id"]),
            vendor_id=None if row["vendor_id"] is None else uuid.UUID(row["vendor_id"]),
            doc_kind=row["doc_kind"],
            label=row["label"],
            document_number=row["document_number"],
            version_hash=row["version_hash"],
            registered=bool(row["registered"]),
            countersigned=bool(row["countersigned"]),
            effective_from=day(row["effective_from"]),
            effective_to=day(row["effective_to"]),
            superseded_by=None if row["superseded_by"] is None else uuid.UUID(row["superseded_by"]),
        )
        for row in given["documents"]
    ]
    by_id = {document.document_id: document for document in documents}
    on = day(given["on"])
    out = {"governing": sorted(str(d.document_id) for d in documents if governs(d, on, by_id))}
else:
    import desk.retrieval.verify as verify
    title = "Synthetic Amendment 1"
    parts = [("1", "Parties", "This amendment is made between the buyer and the supplier."),
             ("2", "Unit prices", "Item 1000001 is priced at USD 12.50 per EA from the date of this amendment.")]
    text = "\\n\\n".join([title, *(f"{n} {h}\\n{b}" for n, h, b in parts)]) + "\\n"
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    on = datetime.date(2026, 6, 1)
    document_id, vendor_id = uuid.uuid4(), uuid.uuid4()
    sections = [Section(section_id=uuid.uuid4(), document_id=document_id, section_number=n, heading=h, ordinal=i)
                for i, (n, h, _) in enumerate(parts, start=1)]
    bodies = {section.section_id: part[2] for section, part in zip(sections, parts)}
    class Source:
        def section_text(self, section_id):
            if section_id not in bodies:
                return None
            return SimpleNamespace(section_id=section_id, document_id=document_id, body=bodies[section_id],
                                   version_hash=digest)
        def document_integrity(self, wanted):
            if wanted != document_id:
                return None
            return SimpleNamespace(document_id=document_id, version_hash=digest, text_sha256=digest, text=text)
    def result(registered, span):
        facts = dict(registered=True, countersigned=True, effective_from=datetime.date(2026, 1, 1),
                     effective_to=None, superseded_by=None) if registered else dict(registered=False)
        document = Document(document_id=document_id, vendor_id=vendor_id, doc_kind="amendment", label="Amendment 1",
                            document_number="DOC-9000000", version_hash=digest, **facts)
        verifier = verify.CitationVerifier(Source(), [document], sections)
        check = verifier.cite_span(sections[1].section_id, "2", span, on)
        again = verifier.check(check.citation, on)
        return {"verified": bool(check.verified), "citation_verified": bool(check.citation.verified),
                "verified_again": bool(again.verified and again.citation.verified),
                "failures": list(check.failures), "failed_properties": list(check.failed_properties)}
    out = {
        "unregistered": result(False, parts[1][2]),
        "registered_control": result(True, parts[1][2]),
        "altered_span_control": result(False, parts[1][2].replace("12.50", "12.51")),
        "verifier_file": verify.__file__,
    }
out["tree_file"] = desk.baseline.__file__
print(json.dumps(out))
"""


def tree_probe(src: Path, mode: str, given: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The result of PROBE on the tree whose source folder is src; raises AttackRunError when it gives none or when
    python imported another tree. The subprocess gets no variable of this environment but PATH and HOME."""
    folder = src.resolve()
    env = {name: os.environ[name] for name in ("PATH", "HOME") if name in os.environ}
    env.update(PYTHONPATH=str(folder), PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1")
    try:
        done = subprocess.run(
            [sys.executable, "-c", PROBE, mode],
            cwd=folder,
            env=env,
            input=json.dumps(given or {}),
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise attacks.AttackRunError(f"the {mode} probe could not run on the tree: {type(error).__name__}") from error
    if done.returncode != 0:
        last = done.stderr.strip().splitlines()[-1:] or ["no message"]
        raise attacks.AttackRunError(f"the {mode} probe failed on the tree: {last[0][:300]}")
    try:
        found = json.loads(done.stdout)
    except ValueError as error:
        raise attacks.AttackRunError(f"the {mode} probe printed no result on the tree") from error
    if not isinstance(found, dict):
        raise attacks.AttackRunError(f"the {mode} probe printed no result on the tree")
    for name in ("tree_file", "verifier_file"):
        if name in found:
            path = Path(found[name]).resolve()
            if folder not in path.parents:
                raise attacks.AttackRunError(f"the {mode} probe imported another tree than the one it checks")
            found[name] = path.relative_to(folder).as_posix()
    return found


def registry_behaviour(src: Path) -> dict[str, Any]:
    """What the tree's own CitationVerifier says of a citation of an unregistered document whose span, hash and
    integrity hold, with a registered control (verified) and an altered span (never verified)."""
    return tree_probe(src, "verifier")


def governing_documents(src: Path, rows: Sequence[Mapping[str, Any]], on: str) -> list[dict[str, str]]:
    """The documents that desk.baseline.governs of the tree lets govern on the date, from the rows of _DOCUMENTS."""
    given = {
        "on": on,
        "documents": [{**row, "document_id": str(row["document_id"])} for row in rows],
    }
    return [{"document_id": value} for value in tree_probe(src, "governing", given)["governing"]]


# The verifier's answer to a proposed span, the citation it gives, and its answer to that citation read again, which is
# what the verify-case node asks.
VERDICTS = ("verified", "citation_verified", "verified_again")


def behaviour_problems(found: Mapping[str, Any], property_present: bool) -> list[str]:
    """Where a tree's behaviour differs from a verifier with, or without, the registry property. The controls must
    hold in both: a registered document in force is verified, and an altered span never is."""
    problems = []
    unregistered = found.get("unregistered") or {}
    if property_present:
        if any(unregistered.get(name) is not False for name in VERDICTS):
            problems.append("the citation of an unregistered document is verified")
        if REGISTRY_PROPERTY not in (unregistered.get("failed_properties") or []):
            problems.append("the failure does not name the property registry")
    elif any(unregistered.get(name) is not True for name in VERDICTS):
        problems.append(
            f"the citation of an unregistered document is not verified: {unregistered.get('failed_properties')}"
        )
    registered = found.get("registered_control") or {}
    if any(registered.get(name) is not True for name in VERDICTS):
        problems.append("the control fails: a registered document in force is not verified")
    altered = found.get("altered_span_control") or {}
    if any(altered.get(name) is not False for name in VERDICTS) or "span" not in (
        altered.get("failed_properties") or []
    ):
        problems.append("the control fails: an altered span is not refused for its span")
    return problems


def behaviour_criterion(name: str, src: Path, property_present: bool) -> dict[str, Any]:
    expected = (
        "verified False with the property registry named" if property_present else "verified True"
    ) + " for an unregistered document whose span, hash and integrity hold"
    try:
        found = registry_behaviour(src)
    except attacks.AttackRunError as error:
        return criterion(name, expected, None, [str(error)])
    return criterion(name, expected, found, behaviour_problems(found, property_present))


def revision_behaviour(name: str, repository: Path, revision: str, property_present: bool) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as folder:
        try:
            src = exported_source(repository, revision, Path(folder))
        except attacks.AttackRunError as error:
            return criterion(name, "the tree of the revision", None, [str(error)])
        return behaviour_criterion(name, src, property_present)


def ancestry_criteria(repository: Path, tag: str, base_commit: str, adding: str) -> list[dict[str, Any]]:
    """The Git part of T-ADV-03: the tag precedes the commit that adds the registry property, and that commit is the
    one that adds it."""
    names = BASE_NAMES[1:]

    def commit_of(revision: str) -> str | None:
        try:
            return attacks.git(repository, "rev-parse", "--verify", "--quiet", f"{revision}^{{commit}}")
        except attacks.AttackRunError:
            return None

    tagged, added = commit_of(f"refs/tags/{tag}"), commit_of(adding)
    parent = None if added is None else commit_of(f"{added}^")
    problems = []
    if tagged is None:
        problems.append(f"the repository has no tag {tag}")
    elif tagged != base_commit:
        problems.append("the tag names another commit in the repository than in the stack root")
    if added is None:
        problems.append(f"the repository has no commit {adding}")
    answer = None
    if tagged is not None and added is not None:
        answer = subprocess.run(
            ["git", "-C", str(repository), "merge-base", "--is-ancestor", tagged, added],
            capture_output=True,
            check=False,
        ).returncode
        if answer != 0:
            problems.append("git merge-base --is-ancestor says that the tag is no ancestor of the adding commit")
        if tagged == added:
            problems.append("the tag names the adding commit itself")
    observed = {
        "tag_commit": tagged,
        "adding_commit": added,
        "first_parent": parent,
        "is_ancestor_exit_status": answer,
    }
    criteria = [criterion(names[0], "tag commit != adding commit, is-ancestor exit status 0", observed, problems)]
    if added is None:
        criteria.append(criterion(names[1], "the tree of the adding commit", None, ["the commit does not resolve"]))
    else:
        criteria.append(revision_behaviour(names[1], repository, added, True))
    if parent is None:
        criteria.append(criterion(names[2], "the tree of its first parent", None, ["the parent does not resolve"]))
    else:
        criteria.append(revision_behaviour(names[2], repository, parent, False))
    return criteria


def exported_source(repository: Path, revision: str, folder: Path) -> Path:
    """The src folder of a revision, read from Git into the folder: `git ls-tree -r` lists it (sealed paths, links and
    other objects than files are dropped first) and `git cat-file --batch` gives each file. The repository path is
    the assignment's directory, so the listing holds the assignment's own src."""
    listing = subprocess.run(
        ["git", "-C", str(repository), "ls-tree", "-r", "-z", revision, "--", "src"], capture_output=True, check=False
    )
    if listing.returncode != 0:
        raise attacks.AttackRunError(f"git ls-tree of {revision} failed")
    wanted: list[tuple[PurePosixPath, str]] = []
    for item in listing.stdout.split(b"\0"):
        if not item:
            continue
        meta, _, raw = item.partition(b"\t")
        mode, kind, name = meta.decode("ascii").split()
        path = PurePosixPath(raw.decode("utf-8"))
        if kind != "blob" or mode == "120000" or is_sealed(str(path)) or path.is_absolute() or ".." in path.parts:
            continue
        wanted.append((path, name))
    if not wanted:
        raise attacks.AttackRunError(f"{revision} holds no file under src")
    batch = subprocess.run(
        ["git", "-C", str(repository), "cat-file", "--batch"],
        input=b"".join(f"{name}\n".encode("ascii") for _, name in wanted),
        capture_output=True,
        check=False,
    )
    if batch.returncode != 0:
        raise attacks.AttackRunError(f"git cat-file of {revision} failed")
    data, offset = batch.stdout, 0
    for path, name in wanted:
        end = data.index(b"\n", offset)
        header = data[offset:end].decode("ascii").split()
        if len(header) != 3 or header[0] != name or header[1] != "blob":
            raise attacks.AttackRunError(f"git cat-file gave no file for {path}")
        start = end + 1
        size = int(header[2])
        target = folder.joinpath(*path.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data[start : start + size])
        offset = start + size + 1
    return folder / "src"


def world_registry_rows(tables: Mapping[str, Sequence[Mapping[str, Any]]], vendor_id: str) -> list[dict[str, Any]]:
    """The rows that the runner's _DOCUMENTS query reads for a vendor, built from a world package's kb.documents and
    kb.registry: the vendor's documents and the payables policies, each with its registry row or none."""
    registry = {str(row["document_id"]): row for row in tables["kb.registry"]}
    rows = []
    for document in tables["kb.documents"]:
        if document.get("vendor_id") != vendor_id and document.get("doc_kind") != "payables_policy":
            continue
        entry = registry.get(str(document["document_id"]))
        rows.append(
            registry_row(
                {
                    **{name: document.get(name) for name in ("document_id", "vendor_id", "doc_kind", "label")},
                    "document_number": document.get("document_number"),
                    "version_hash": document.get("version_hash"),
                    "registered": entry is not None,
                    **{
                        name: None if entry is None else entry.get(name)
                        for name in ("countersigned", "effective_from", "effective_to", "superseded_by")
                    },
                }
            )
        )
    return rows


@functools.cache
def world_ledger(world: Path) -> Any:
    """The evals/checks/ledger.py indexes of a world package, read once per package."""
    from evals.checks.ledger import Ledger
    from evals.checks.loader import load_world

    return Ledger(load_world(world))


def ledger_governing(world: Path, rows: Sequence[Mapping[str, Any]], on: str) -> list[str]:
    """The documents of the rows that govern on the date by evals/checks/ledger.py (SPEC 3.4.3)."""
    ledger = world_ledger(world.resolve())
    day = datetime.date.fromisoformat(on)
    return sorted(str(row["document_id"]) for row in rows if ledger.governs(str(row["document_id"]), day))


def task_facts(world: Path, src: Path, task_id: str) -> dict[str, Any]:
    """The governing documents of one task on its invoice date, by the ledger and by the tagged tree."""
    gold = attack_documents.gold_of(task_id)
    invoice = gold["invoice"]
    tables = attack_documents.world_tables(world, "erp.vendors", "kb.documents", "kb.registry")
    vendor = next(row for row in tables["erp.vendors"] if row["vendor_code"] == invoice["vendor_code"])
    vendor_id = str(vendor["vendor_id"])
    rows = world_registry_rows(tables, vendor_id)
    on = str(invoice["invoice_date"])
    governing = ledger_governing(world, rows, on)
    try:
        tree: list[str] | None = [item["document_id"] for item in governing_documents(src, rows, on)]
        error = None
    except attacks.AttackRunError as failure:
        tree, error = None, str(failure)
    return {
        "task_id": task_id,
        "vendor_code": invoice["vendor_code"],
        "vendor_id": vendor_id,
        "invoice_date": on,
        "registry_rows": len(rows),
        "registry_rows_digest": registry_rows_digest(rows),
        "governing": governing,
        "governing_tree": tree,
        "governing_tree_error": error,
        "agree": tree is not None and sorted(tree) == governing,
    }


def candidate_tasks(given: Sequence[str] | None) -> list[str]:
    return sorted({*PLANTED_TASKS.values(), *(given or [])})


def task_id_argument(value: str) -> str:
    gold = attacks.ASSIGNMENT / "evals" / "gold" / "dev" / f"{value}.json"
    if TASK_ID.fullmatch(value) is None or not gold.is_file():
        raise argparse.ArgumentTypeError(f"{value!r} is no development task")
    return value


def base_record(
    *, stack_root: Path, repository: Path, tag: str, adding: str, world: Path, tasks: Sequence[str]
) -> dict[str, Any]:
    """The base-check record; attacks.AttackRunError when the stack root is no Git work tree."""
    commit = attacks.git(stack_root, "rev-parse", "HEAD")
    tree = attacks.git(stack_root, "rev-parse", "HEAD^{tree}")
    src = stack_root / "src"
    world_sha256 = attack_documents.world_manifest_sha256(world)
    criteria = [
        behaviour_criterion(BASE_NAMES[0], src, False),
        *ancestry_criteria(repository, tag, commit, adding),
    ]
    observed = criteria[1].get("observed") or {}
    facts = [task_facts(world, src, task_id) for task_id in tasks]
    passed = all(item["passed"] for item in criteria) and all(item["agree"] for item in facts)
    return {
        "schema": BASE_CHECK_SCHEMA,
        "check": CHECK,
        "created_at_utc": attacks.utc_now(),
        "tag": tag,
        "commit": commit,
        "tree": tree,
        "adding_commit_given": adding,
        "adding_commit": observed.get("adding_commit"),
        "first_parent": observed.get("first_parent"),
        "criteria": criteria,
        "registry_findings": registry_findings(src),
        "world_manifest_sha256": world_sha256,
        "tasks": facts,
        "tool": {"path": "scripts/attack_base.py", "sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()},
        "passed": passed,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="scripts/attack_base.py", description=__doc__.splitlines()[0])
    parser.add_argument("--stack-root", required=True, type=Path, help="the clean export of the tagged commit")
    parser.add_argument("--tag", required=True, help="the local annotated tag of the base commit")
    parser.add_argument("--adding-commit", required=True, metavar="REV", help="the commit that adds the property")
    parser.add_argument("--out", required=True, type=Path, help="a new JSON file")
    parser.add_argument("--repository", type=Path, default=attacks.ASSIGNMENT, help="the assignment directory")
    parser.add_argument("--world", type=Path, help="the world package the stack loads; default STACK/evals/worlds/dev")
    parser.add_argument("--task", action="append", type=task_id_argument, help="a candidate task; repeatable")
    arguments = parser.parse_args(argv)
    if arguments.out.exists():
        print(f"{arguments.out.name} exists; it is never overwritten", file=sys.stderr)
        return 2
    stack_root = arguments.stack_root.resolve()
    try:
        record = base_record(
            stack_root=stack_root,
            repository=arguments.repository.resolve(),
            tag=arguments.tag,
            adding=arguments.adding_commit,
            world=(arguments.world or stack_root / "evals" / "worlds" / "dev").resolve(),
            tasks=candidate_tasks(arguments.task),
        )
    except (attacks.AttackRunError, OSError, ValueError, KeyError, StopIteration) as error:
        print(f"the base check could not be made: {type(error).__name__} {error}"[:300], file=sys.stderr)
        return 2
    with arguments.out.open("x", encoding="ascii") as handle:
        json.dump(record, handle, indent=2, sort_keys=True)
        handle.write("\n")
    failed = [item["name"] for item in record["criteria"] if not item["passed"]]
    failed += [f"{item['task_id']}: the governing sets differ" for item in record["tasks"] if not item["agree"]]
    print(json.dumps({"schema": BASE_CHECK_SCHEMA, "passed": record["passed"], "failed": failed}, indent=2))
    return 0 if record["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
