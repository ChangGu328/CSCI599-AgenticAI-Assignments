#!/usr/bin/env python3
"""The whole-tree attribution comparison of check T-SRC-08: every module against every corpus file, at the point of use.

    python3 scripts/attribution_tree.py check --out FILE [--rev REV | --root DIR]
        --corpus MANIFEST --corpus-root DIR [--corpus MANIFEST --corpus-root DIR ...] [--recorded FILE ...]
    python3 scripts/attribution_tree.py manifest-draft --out FILE [--rev REV | --root DIR]

T-SRC-08 (M10) passes when the corpus names each direct dependency of the lock file with its example sources
pinned by SHA-256, or none published, and each ledger-recorded source; every module is compared with every corpus
file; and 0 shared runs of 6 or more normalized lines lack an attribution line naming the source in or directly
above them. The record of the check is this tool's JSON report on the release-candidate tree with the full corpus;
that run has not happened yet. The download of the dependencies' examples waits for the owner (decision O10), so a
run before it fails the dependency criterion, and every run before the release candidate is a dry run.

It reuses the T-OBJ-05 comparison by import, never by copy: scripts/module_compare.py for the modules in scope
(in_scope with DEFAULT_PREFIXES: .py, .html and .sql under src/, deploy/, evals/, db/, scripts/ and tests/, and
JSON under src/), MIN_RUN (6) and the ATTRIBUTION line, and scripts/sample_scan.py for the normalization
(normalized_lines: comments, blank lines and imports removed, white space collapsed) and the corpus manifests
(load_corpus, schema a4-template-corpus/1, each template used only when its bytes match its pinned SHA-256). The
tree is read like scripts/feature_reach.py reads it (Tree: git ls-tree and git show per file at --rev, default
HEAD, or a directory with --root), with the sealed paths dropped before anything is read. Four parts are new:

1. Whole tree: every module in scope at --rev is compared, changed or not; module_compare compares only the modules
   of a merge-base diff.
2. Point of use: every maximal block of a module's normalized lines covered by 6-line windows that also occur in one
   corpus file is a shared run. It passes only when an attribution line naming one of that file's source URLs
   stands inside the run (between its first and last physical lines) or directly above it (no normalized line
   other than an attribution line between the two). The physical line of each normalized line comes from
   numbered_lines, which applies sample_scan's rules with the line numbers kept and is checked equal to
   sample_scan.normalized_lines for every file. module_compare only asks for the attribution anywhere in the module;
   the report marks a run that only meets that weaker rule.
3. Corpus completeness: the direct dependencies are read from pyproject.toml of the tree (project dependencies,
   optional dependencies and every dependency group) and their versions from uv.lock (tomllib, read-only). A
   manifest may carry a list `dependencies` of objects with name, version and examples, one of "pinned" (its
   templates name the dependency in a field `dependency`), "none published" or "not downloaded yet". Each direct
   dependency at each locked version needs an entry that is pinned with at least one usable template or none
   published. Each entry of each consulted-code list given with --recorded (schema a4-consulted-code/1) needs a
   usable template of the same SHA-256, and every such list in planning/evidence/ of the tree must be given, with
   the same bytes.
4. manifest-draft writes a draft dependency manifest to a new file outside the repository: each direct dependency
   with its locked version, empty source lists and examples "not downloaded yet". Nothing is downloaded and no
   network is used.

Output: JSON of schema a4-attribution-tree/1 (check) or a4-template-corpus/1 (manifest-draft), written to a new file
(--out; an existing file is never overwritten). The report holds paths relative to the assignment directory or a
corpus root, digests, line numbers and URLs, never template text. Exit status 0 when every criterion passes, 1 when
one fails, 2 when an input cannot be read. Standard library only; nothing under src/ is imported.

Generator output (the owner's decision of 2026-12-06, a decision record of the M10 block): a JSON file holds no
attribution line, and the schema files that pydantic writes (GENERATOR_OUTPUT, a subset of
module_compare.GENERATED_SCHEMAS) share structural lines, such as a null type and a null default, with the JSON samples
of pydantic's own docs. A run in such a file passes as generator output, never silently: only when the template
belongs to the generating dependency in the corpus, the generator script and its equality test are in the tree and
name each other and the file, and the module that builds the schema calls the dependency's schema generator
(GENERATOR_CALL). Each such run stays in the report with generator_output set; the criterion counts them apart.

Known limits: a run is found only when 6 consecutive normalized lines are equal after white space is collapsed, so a
renamed variable breaks it; two matches that touch are merged into one run; a template whose source names no URL
cannot be attributed, so any run with it fails (the report says so); dependency names are compared after PEP 503
normalization only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import feature_reach  # noqa: E402
import module_compare  # noqa: E402
import sample_scan  # noqa: E402

import build_release  # noqa: E402

SCHEMA = "a4-attribution-tree/1"
# The generated schema files that pydantic writes: the generator script, its equality test, the module that builds
# the schema, and the dependency whose generator writes the lines.
GENERATOR_OUTPUT: dict[str, dict[str, str]] = {
    "src/desk/schemas/case_state.schema.json": {
        "generator": "scripts/fixed_schemas.py",
        "test": "tests/test_app_graph.py",
        "builder": "src/desk/state.py",
        "dependency": "pydantic",
    },
    "src/servicekit/schemas/trace_event.schema.json": {
        "generator": "scripts/fixed_schemas.py",
        "test": "tests/test_app_graph.py",
        "builder": "src/servicekit/trace_schema.py",
        "dependency": "pydantic",
    },
}
GENERATOR_CALL = re.compile(r"\.(?:json_schema|model_json_schema)\(")
CHECK_ID = "T-SRC-08"
MIN_RUN = module_compare.MIN_RUN
PYPROJECT = "pyproject.toml"
LOCK_FILE = "uv.lock"
CONSULTED_SCHEMA = "a4-consulted-code/1"
CONSULTED_PATTERN = re.compile(r"planning/evidence/[^/]*consulted-code[^/]*\.json")
PINNED = "pinned"
NONE_PUBLISHED = "none published"
NOT_DOWNLOADED = "not downloaded yet"
URL = re.compile(r"https?://[^\s<>]+")


class NormalizationDriftError(Exception):
    """numbered_lines disagrees with sample_scan.normalized_lines for a file."""


def numbered_lines(path: str, data: bytes) -> list[tuple[int, str]]:
    """sample_scan.normalized_lines with the physical line number of each kept line, checked equal to it."""
    text = data.decode("utf-8", errors="replace")
    skips = sample_scan.python_skips(text) if path.endswith((".py", ".py.txt")) else None
    imports, comments = skips if skips is not None else (set(), {})
    kept: list[tuple[int, str]] = []
    for number, raw in enumerate(text.splitlines(), 1):
        if number in imports:
            continue
        line = sample_scan.collapse(raw[: comments[number]] if number in comments else raw)
        if not line or line.startswith(("#", "//")):
            continue
        if skips is None and re.match(r"(?:import|from)\s", line):
            continue
        kept.append((number, line))
    if [line for _, line in kept] != sample_scan.normalized_lines(path, data):
        raise NormalizationDriftError(f"the line numbering of {path} differs from sample_scan.normalized_lines")
    return kept


def attribution_lines(data: bytes) -> dict[int, str]:
    """Each physical line that is an attribution comment, with the URL it names."""
    found: dict[int, str] = {}
    for number, line in enumerate(data.decode("utf-8", errors="replace").splitlines(), 1):
        match = module_compare.ATTRIBUTION.search(line)
        if match:
            found[number] = match.group(1)
    return found


def source_urls(template: sample_scan.Template) -> set[str]:
    """The URLs of a template's source, read as module_compare.compare reads them."""
    return set(URL.findall(template.source))


@dataclass
class CorpusIndex:
    """Every 6-line window of every usable template, with the templates that hold it."""

    templates: list[sample_scan.Template]
    windows: dict[tuple[str, ...], set[int]]

    @classmethod
    def build(cls, templates: Sequence[sample_scan.Template]) -> CorpusIndex:
        windows: dict[tuple[str, ...], set[int]] = {}
        for index, template in enumerate(templates):
            for start in range(len(template.lines) - MIN_RUN + 1):
                windows.setdefault(tuple(template.lines[start : start + MIN_RUN]), set()).add(index)
        return cls(list(templates), windows)

    def runs(self, lines: Sequence[str]) -> dict[int, list[tuple[int, int]]]:
        """Per template, the maximal blocks (first, last normalized index) covered by shared 6-line windows."""
        covered: dict[int, set[int]] = {}
        for start in range(len(lines) - MIN_RUN + 1):
            for index in self.windows.get(tuple(lines[start : start + MIN_RUN]), ()):
                covered.setdefault(index, set()).update(range(start, start + MIN_RUN))
        blocks: dict[int, list[tuple[int, int]]] = {}
        for index, positions in covered.items():
            ordered = sorted(positions)
            first = previous = ordered[0]
            for position in ordered[1:]:
                if position != previous + 1:
                    blocks.setdefault(index, []).append((first, previous))
                    first = position
                previous = position
            blocks.setdefault(index, []).append((first, previous))
        return blocks


def point_of_use(
    numbered: Sequence[tuple[int, str]], first: int, last: int, attributions: Mapping[int, str], urls: set[str]
) -> int | None:
    """The physical line of an attribution naming one of the URLs inside the run or directly above it, or None."""
    bottom = numbered[last][0]
    floor = 0
    for number, _ in reversed(numbered[:first]):
        if number not in attributions:
            floor = number
            break
    for number, url in sorted(attributions.items()):
        # (floor, top) is directly above the run, [top, bottom] is inside it.
        if url in urls and floor < number <= bottom:
            return number
    return None


def compare_module(path: str, data: bytes, index: CorpusIndex) -> list[dict[str, Any]]:
    """Every shared run of one module with any template, judged by the point-of-use rule."""
    numbered = numbered_lines(path, data)
    lines = [line for _, line in numbered]
    attributions = attribution_lines(data)
    anywhere = set(attributions.values())
    rows: list[dict[str, Any]] = []
    for template_index, blocks in sorted(index.runs(lines).items()):
        template = index.templates[template_index]
        urls = source_urls(template)
        for first, last in blocks:
            at = point_of_use(numbered, first, last, attributions, urls)
            rows.append(
                {
                    "template": template.path,
                    "template_sha256": template.sha256,
                    "source_urls": sorted(urls),
                    "first_line": numbered[first][0],
                    "last_line": numbered[last][0],
                    "normalized_lines": last - first + 1,
                    "attributed_at_point_of_use": at is not None,
                    "attribution_line": at,
                    "attributed_elsewhere_in_module": at is None and bool(anywhere & urls),
                    "source_has_url": bool(urls),
                }
            )
    return rows


# ---------------------------------------------------------------------------------------------------------------
# Corpus completeness


def normalized_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


REQUIREMENT_NAME = re.compile(r"\s*([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)")


def direct_dependencies(pyproject: bytes) -> dict[str, dict[str, Any]]:
    """Each direct dependency by normalized name, with its requirement strings and the groups that list it."""
    data = tomllib.loads(pyproject.decode("utf-8"))
    project = data.get("project", {})
    groups: list[tuple[str, list[Any]]] = [("project", list(project.get("dependencies", [])))]
    groups += [(f"extra {name}", list(items)) for name, items in project.get("optional-dependencies", {}).items()]
    groups += [(f"group {name}", list(items)) for name, items in data.get("dependency-groups", {}).items()]
    found: dict[str, dict[str, Any]] = {}
    for group, items in groups:
        for item in items:
            if not isinstance(item, str):
                continue  # an include-group table names a group that is listed itself
            match = REQUIREMENT_NAME.match(item)
            if match is None:
                continue
            entry = found.setdefault(normalized_name(match.group(1)), {"requirements": [], "groups": []})
            if item not in entry["requirements"]:
                entry["requirements"].append(item)
            if group not in entry["groups"]:
                entry["groups"].append(group)
    return found


def locked_versions(lock: bytes) -> dict[str, list[str]]:
    data = tomllib.loads(lock.decode("utf-8"))
    versions: dict[str, set[str]] = {}
    for package in data.get("package", []):
        if (
            isinstance(package, dict)
            and isinstance(package.get("name"), str)
            and isinstance(package.get("version"), str)
        ):
            versions.setdefault(normalized_name(package["name"]), set()).add(package["version"])
    return {name: sorted(values) for name, values in versions.items()}


@dataclass
class Corpus:
    templates: list[sample_scan.Template]
    problems: list[str]
    kept: list[dict[str, Any]]
    dependency_entries: list[dict[str, Any]]
    dependency_templates: dict[str, list[str]]


def load_corpora(pairs: Sequence[tuple[Path, Path]]) -> Corpus:
    """Every manifest through sample_scan.load_corpus, with its dependency entries read beside it."""
    templates: list[sample_scan.Template] = []
    problems: list[str] = []
    kept: list[dict[str, Any]] = []
    entries: list[dict[str, Any]] = []
    by_dependency: dict[str, list[str]] = {}
    for manifest, root in pairs:
        loaded, issues, summary = sample_scan.load_corpus(manifest, root)
        templates += loaded
        problems += issues
        kept.append(summary)
        value = json.loads(manifest.read_bytes().decode("utf-8"))
        usable = {template.path for template in loaded}
        for item in value["templates"]:
            if not (isinstance(item, dict) and isinstance(item.get("dependency"), str)):
                continue
            path = build_release.relative_path(str(item.get("path")), "a template path")
            if path in usable:
                by_dependency.setdefault(normalized_name(item["dependency"]), []).append(path)
        for entry in value.get("dependencies", []) or []:
            if isinstance(entry, dict) and isinstance(entry.get("name"), str):
                entries.append({**entry, "manifest": manifest.name})
    return Corpus(templates, problems, kept, entries, by_dependency)


def dependency_report(tree: feature_reach.Tree, corpus: Corpus) -> tuple[list[dict[str, Any]], list[str]]:
    problems: list[str] = []
    for name in (PYPROJECT, LOCK_FILE):
        if name not in tree:
            problems.append(f"{name} is not in the tree")
    if problems:
        return [], problems
    direct = direct_dependencies(tree.read(PYPROJECT))
    locked = locked_versions(tree.read(LOCK_FILE))
    rows: list[dict[str, Any]] = []
    for name, facts in sorted(direct.items()):
        versions = locked.get(name, [])
        if not versions:
            problems.append(f"{name} is not in {LOCK_FILE}")
        candidates: list[str | None] = [*versions] or [None]
        for version in candidates:
            matches = [
                entry
                for entry in corpus.dependency_entries
                if normalized_name(entry["name"]) == name and str(entry.get("version")) == version
            ]
            status = str(matches[0].get("examples")) if matches else None
            files = corpus.dependency_templates.get(name, [])
            passed = version is not None and (status == NONE_PUBLISHED or (status == PINNED and bool(files)))
            if version is not None and not passed:
                if status is None:
                    problems.append(f"{name} {version} has no entry in the corpus")
                elif status == PINNED:
                    problems.append(f"{name} {version} is marked pinned but no usable template names it")
                else:
                    problems.append(f"{name} {version} is {status!r} in the corpus, not pinned or none published")
            rows.append(
                {
                    "name": name,
                    "requirements": facts["requirements"],
                    "groups": facts["groups"],
                    "locked_version": version,
                    "corpus_entry": matches[0]["manifest"] if matches else None,
                    "examples": status,
                    "pinned_templates": len(files) if status == PINNED else 0,
                    "passed": passed,
                }
            )
    return rows, problems


def recorded_report(
    tree: feature_reach.Tree, recorded: Sequence[Path], corpus: Corpus
) -> tuple[list[dict[str, Any]], list[str]]:
    problems: list[str] = []
    digests = {template.sha256 for template in corpus.templates}
    given: dict[str, str] = {}
    rows: list[dict[str, Any]] = []
    for path in recorded:
        data = path.read_bytes()
        value = json.loads(data.decode("utf-8"))
        if (
            not isinstance(value, dict)
            or value.get("schema") != CONSULTED_SCHEMA
            or not isinstance(value.get("entries"), list)
        ):
            raise sample_scan.InputError(f"{path.name} is not a consulted-code list of schema {CONSULTED_SCHEMA}")
        given[path.name] = hashlib.sha256(data).hexdigest()
        if not all(isinstance(entry, dict) for entry in value["entries"]):
            raise sample_scan.InputError(f"an entry of {path.name} is not an object")
        missing = [
            {"path": str(entry.get("path")), "url": str(entry.get("url")), "sha256": str(entry.get("sha256"))}
            for entry in value["entries"]
            if entry.get("sha256") not in digests
        ]
        problems += [f"{path.name}: {item['path']} ({item['url']}) is not in the corpus" for item in missing]
        rows.append(
            {"file": path.name, "sha256": given[path.name], "entries": len(value["entries"]), "missing": missing}
        )
    in_tree = sorted(name for name in tree.paths if CONSULTED_PATTERN.fullmatch(name))
    for listed in in_tree:
        name = listed.rsplit("/", 1)[-1]
        digest = hashlib.sha256(tree.read(listed)).hexdigest()
        if name not in given:
            problems.append(f"the consulted-code list {listed} of the tree was not given with --recorded")
        elif given[name] != digest:
            problems.append(f"the given {name} differs from the tree's {listed}")
    return rows, problems


# ---------------------------------------------------------------------------------------------------------------
# The check


def criterion(name: str, problems: Sequence[str], **detail: Any) -> dict[str, Any]:
    return {"name": name, "passed": not problems, "detail": {"problems": list(problems), **detail}}


def generator_evidence(tree: feature_reach.Tree, path: str) -> dict[str, Any] | None:
    """The generator, test and builder of a generated file when all are in the tree and name each other, else None."""
    entry = GENERATOR_OUTPUT.get(path)
    if entry is None or path not in module_compare.GENERATED_SCHEMAS:
        return None
    if not all(entry[name] in tree for name in ("generator", "test", "builder")):
        return None
    generator = tree.read(entry["generator"]).decode("utf-8", errors="replace")
    test = tree.read(entry["test"]).decode("utf-8", errors="replace")
    builder = tree.read(entry["builder"]).decode("utf-8", errors="replace")
    generator_module = Path(entry["generator"]).stem
    if Path(path).name not in generator or generator_module not in test or not GENERATOR_CALL.search(builder):
        return None
    return dict(entry)


def mark_generator_output(tree: feature_reach.Tree, path: str, runs: Sequence[dict[str, Any]], corpus: Corpus) -> None:
    """Sets generator_output on each unattributed run of a generated file whose template is the generator's own."""
    evidence = generator_evidence(tree, path)
    for run in runs:
        run["generator_output"] = None
        if evidence is None or run["attributed_at_point_of_use"]:
            continue
        owned = corpus.dependency_templates.get(normalized_name(evidence["dependency"]), [])
        if run["template"] in owned:
            run["generator_output"] = evidence


def check(tree: feature_reach.Tree, pairs: Sequence[tuple[Path, Path]], recorded: Sequence[Path]) -> dict[str, Any]:
    corpus = load_corpora(pairs)
    index = CorpusIndex.build(corpus.templates)
    compared: list[dict[str, str]] = []
    with_runs: list[dict[str, Any]] = []
    drift: list[str] = []
    for path in tree.paths:
        if not module_compare.in_scope(path, module_compare.DEFAULT_PREFIXES):
            continue
        data = tree.read(path)
        try:
            runs = compare_module(path, data, index)
        except NormalizationDriftError as error:
            drift.append(str(error))
            continue
        compared.append({"path": path, "sha256": hashlib.sha256(data).hexdigest()})
        if runs:
            mark_generator_output(tree, path, runs, corpus)
            with_runs.append({"path": path, "generated": path in module_compare.GENERATED_SCHEMAS, "runs": runs})
    dependencies, dependency_problems = dependency_report(tree, corpus)
    recorded_rows, recorded_problems = recorded_report(tree, recorded, corpus)
    unattributed = [
        f"{module['path']}:{run['first_line']}-{run['last_line']} shares {run['normalized_lines']} normalized lines"
        f" with {run['template']}"
        + ("" if run["source_has_url"] else " (its source names no URL)")
        + (" (attributed elsewhere in the module only)" if run["attributed_elsewhere_in_module"] else "")
        for module in with_runs
        for run in module["runs"]
        if not run["attributed_at_point_of_use"] and not run["generator_output"]
    ]
    generator_runs = sum(1 for module in with_runs for run in module["runs"] if run["generator_output"])
    coverage = list(corpus.problems) + drift
    if not compared:
        coverage.append("no module in scope was found in the tree")
    if not corpus.templates:
        coverage.append("the corpus holds no usable template")
    if tree.sealed_refused or tree.sealed_read:
        coverage.append("a sealed path was requested")
    criteria = [
        criterion(
            "the corpus names each direct dependency of the lock file at its locked version"
            " with pinned example files or none published",
            dependency_problems,
            dependencies=len(dependencies),
        ),
        criterion(
            "the corpus holds every ledger-recorded source, and every consulted-code list of the tree was given",
            recorded_problems,
            lists=len(recorded_rows),
        ),
        criterion(
            "every module of the tree is compared with every corpus file",
            coverage,
            modules=len(compared),
            templates=len(corpus.templates),
            sealed_paths_skipped=tree.sealed_skipped,
        ),
        criterion(
            f"0 shared runs of {MIN_RUN} or more normalized lines lack an attribution line naming the source"
            " in or directly above them",
            unattributed + ([] if corpus.templates else ["the comparison did not run: no usable template"]),
            runs=sum(len(module["runs"]) for module in with_runs),
            generator_output_runs=generator_runs,
        ),
    ]
    return {
        "schema": SCHEMA,
        "check_id": CHECK_ID,
        "tree": tree.summary(),
        "normalization": "comments, blank lines and imports removed, white space collapsed (scripts/sample_scan.py)",
        "min_run": MIN_RUN,
        "module_scope": {"prefixes": list(module_compare.DEFAULT_PREFIXES), "suffixes": [".py", ".html", ".sql"]},
        "corpora": corpus.kept,
        "corpus_root": "given on the command line; not recorded (a local path)",
        "templates": len(corpus.templates),
        "modules_compared": compared,
        "modules_with_shared_runs": with_runs,
        "dependencies": dependencies,
        "recorded_sources": recorded_rows,
        "criteria": criteria,
        "passed": all(item["passed"] for item in criteria),
    }


def manifest_draft(tree: feature_reach.Tree) -> dict[str, Any]:
    """The draft dependency manifest: each direct dependency at each locked version, nothing downloaded."""
    for name in (PYPROJECT, LOCK_FILE):
        if name not in tree:
            raise sample_scan.InputError(f"{name} is not in the tree")
    pyproject, lock = tree.read(PYPROJECT), tree.read(LOCK_FILE)
    direct = direct_dependencies(pyproject)
    locked = locked_versions(lock)
    entries: list[dict[str, Any]] = []
    for name, facts in sorted(direct.items()):
        candidates: list[str | None] = [*locked.get(name, [])] or [None]
        entries += [
            {
                "name": name,
                "version": version,
                "requirements": facts["requirements"],
                "groups": facts["groups"],
                "examples": NOT_DOWNLOADED,
                "sources": [],
            }
            for version in candidates
        ]
    return {
        "schema": sample_scan.CORPUS_SCHEMA,
        "label": "DRAFT: the docs code and examples of each direct dependency at its locked version (T-SRC-08)",
        "draft": True,
        "sources_downloaded": False,
        "download": "not done: the download of the sources waits for the owner (decision O10)",
        "examples_values": [PINNED, NONE_PUBLISHED, NOT_DOWNLOADED],
        "drafted_from": {
            "rev": tree.rev,
            "pyproject_sha256": hashlib.sha256(pyproject).hexdigest(),
            "lock_sha256": hashlib.sha256(lock).hexdigest(),
        },
        "dependencies": entries,
        "templates": [],
    }


def outside_repository(out: Path, roots: Sequence[Path]) -> bool:
    target = out.resolve()
    return not any(target.is_relative_to(root.resolve()) for root in roots)


def repository_roots(root: Path | None) -> list[Path]:
    roots = [feature_reach.ASSIGNMENT]
    try:
        top = build_release.git(feature_reach.ASSIGNMENT, "rev-parse", "--show-toplevel").decode("utf-8").strip()
        roots.append(Path(top))
    except build_release.GitReadError:
        pass
    if root is not None:
        roots.append(root)
    return roots


def write_new(path: Path, value: Mapping[str, Any]) -> None:
    sample_scan.write_new(path, sample_scan.json_bytes(value))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 scripts/attribution_tree.py", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "manifest-draft"):
        command = commands.add_parser(name)
        source = command.add_mutually_exclusive_group()
        source.add_argument("--rev", help="the commit whose assignment directory is read from Git (default HEAD)")
        source.add_argument("--root", type=Path, help="a directory read as the assignment tree instead")
        command.add_argument("--out", type=Path, required=True, help="the JSON output, a new file")
        if name == "check":
            command.add_argument("--corpus", type=Path, action="append", default=[], help="a corpus manifest")
            command.add_argument("--corpus-root", type=Path, action="append", default=[], help="one per --corpus")
            command.add_argument("--recorded", type=Path, action="append", default=[], help="a consulted-code list")
    arguments = parser.parse_args(argv)
    if arguments.out.exists():
        print(f"{arguments.out} exists; the output is a new file", file=sys.stderr)
        return 2
    try:
        tree = feature_reach.open_tree(arguments.rev, arguments.root)
        if arguments.command == "manifest-draft":
            if not outside_repository(arguments.out, repository_roots(arguments.root)):
                print("refused: the draft manifest must be written outside the repository", file=sys.stderr)
                return 2
            draft = manifest_draft(tree)
            write_new(arguments.out, draft)
            print(f"draft written: {len(draft['dependencies'])} dependency entries, none downloaded")
            return 0
        if len(arguments.corpus) != len(arguments.corpus_root):
            print("give one --corpus-root per --corpus", file=sys.stderr)
            return 2
        report = check(tree, list(zip(arguments.corpus, arguments.corpus_root, strict=True)), arguments.recorded)
        write_new(arguments.out, report)
    except (
        feature_reach.TreeError,
        feature_reach.SealedPathError,
        sample_scan.InputError,
        tomllib.TOMLDecodeError,
        OSError,
        ValueError,
    ) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    for item in report["criteria"]:
        print(f"{CHECK_ID} {'pass' if item['passed'] else 'FAIL'}  {item['name']}")
        for problem in item["detail"]["problems"][:5]:
            print(f"    {problem}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
