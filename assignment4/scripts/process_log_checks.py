#!/usr/bin/env python3
"""The counters of the process log (checks T-LOG-01, T-LOG-08, T-LOG-10, T-LOG-11) and their dry run (T-LOG-12).

Standard library only. Git is read only, through the helpers of scripts/build_release.py.

The tree. Each counter judges a process log against a tree that stands for the release archive: the files of one
commit (--commit, default HEAD) under the assignment directory, read from Git, less the archive exclusions of
scripts/build_release.py (EXCLUDED_PATHS: AGENTS.md, planning/, spikes/, the ledger tool and its tests). For
T-LOG-12 that commit is the M3 exit commit. A module is a file of that tree with a code suffix (MODULE_SUFFIXES) or
a code file name (MODULE_NAMES); a code directory is a top-level directory of the tree that holds a module.

The counting rules (ADR 0013 item 2, ADR 0021 item 2). Rule A: whitespace-separated tokens of the whole file,
headings and Markdown marks included. Rule B: tokens that hold a letter or digit, in the body with the heading
lines removed. A heading is a Markdown ATX heading line ("#" to "######", a space, the text).

- T-LOG-01: rule A of the whole file is at most 300 and rule B of the body at least 200; the report gives every
  count and the SHA-256 of the file. Two counts are information only: the word tokens of the whole file and the
  runs of letters and digits, which is what a counter that splits at slashes, dots and hyphens returns.
- T-LOG-08: every top-level directory of the tree that holds a model-written module is named in the attribution
  section, no other directory is named there, and each named directory exists in the tree. A module is
  model-written when a commit that added or changed it, reachable from the commit and touching the assignment
  directory, carries a Co-authored-by trailer that names an AI tool or a model of the AI-tool inventory. The report
  lists every model-written module by top-level directory and sub-package.
- T-LOG-10: the five headings of the M0 template record, and no other heading, appear once each in order 1 to 5;
  the development narrative has 200 to 300 tokens under both rules, and the whole file at most 300 under both.
- T-LOG-11: the narrative quotes at least one prompt (a span in straight double quotes of at least 3 words, this
  counter's reading); each non-blank line of the attribution section reads "<path> <long dash> <what was
  generated> by <a model of the inventory with its version>, <what changed>", holds no character outside ASCII
  but that dash, and names a path of the tree; the last section has 2 or 3 sentences.

The inventory. The AI-tool inventory files are the files under planning/evidence/ whose schema starts with
"a4-ai-tool-inventory" and that a ledger event pins with their current SHA-256 (the event's seal is recomputed
with scripts/workflow.py where it is present). Their entries, with the entries that an addendum adds, give the
models (a model text that holds a digit, its version) and the tools (the tool text before its first comma).

The dry run (T-LOG-12, ADR 0027 item 4). It builds a skeleton PROCESS_LOG.md from the five headings of the template
record written as "## <heading>", a placeholder narrative of exactly 200 tokens that each hold a letter or digit and
quote one prompt, the AI-tools section from the pinned inventory files (one list line per tool), one attribution
entry per top-level directory that holds a model-written module ("- <dir>/ <long dash> placeholder by <models>,
placeholder"), an empty verification section (the row names no placeholder for it) and two placeholder sentences
on what was learned, and runs the four counters on it. The skeleton is a test artifact: it is written only into
the report (and, with --skeleton-out, to a new file), never to PROCESS_LOG.md. The report stores the skeleton, its
SHA-256, every count, the whitespace tokens left under 300, the tokens of each section, the inventory files read
and the code directories of the commit.

Usage:
    python3 scripts/process_log_checks.py dry-run --report FILE [--commit REV] [--skeleton-out FILE] [--root DIR]
    python3 scripts/process_log_checks.py count --log FILE --report FILE [--commit REV] [--root DIR]

Reports are JSON written to a new file (an existing file is never overwritten), with paths relative to the
assignment directory and no clock reading. Exit status: 0 when every counter passes, 1 when one fails, 2 when an
input cannot be read.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import textwrap
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import build_release

ASSIGNMENT = Path(__file__).resolve().parent.parent
REPORT_SCHEMA = "a4-exit-check/1"
TEMPLATE_RECORD = PurePosixPath("planning/evidence/m0-academic-integrity-template-20261120.json")
EVIDENCE = PurePosixPath("planning/evidence")
EVENTS = PurePosixPath("planning/events")
INVENTORY_SCHEMA_PREFIX = "a4-ai-tool-inventory"
WORD_LIMIT = 300
WORD_FLOOR = 200
NARRATIVE_TOKENS = 200
QUOTE_MIN_WORDS = 3
LEARNED_SENTENCES = (2, 3)
LONG_DASH = chr(0x2014)
MODULE_SUFFIXES = frozenset({".py", ".sql", ".sh", ".js", ".ts", ".html", ".css"})
MODULE_NAMES = frozenset({"Dockerfile"})
HEADING = re.compile(r"^(#{1,6})[ \t]+(.*?)[ \t]*$")
# The head of an attribution entry, as the ledger tool's exemption reads it (scripts/workflow.py,
# LOG_ATTRIBUTION_LINE): an optional list mark, a path that holds a slash or a dot, optionally in backticks, the
# long dash and printable ASCII.
ENTRY_HEAD = re.compile(
    r"^(?:[-*] |\d+\. )?`?(?P<path>(?=[A-Za-z0-9_.-]*[./])[A-Za-z0-9_./-]+)`? "
    + LONG_DASH
    + r" (?P<rest>[!-~][ -~]*)$",
    re.ASCII,
)
QUOTED = re.compile(r'"([^"]+)"')
SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
LETTER_DIGIT_RUN = re.compile(r"[A-Za-z0-9]+")
GIT_LOG_FORMAT = "--format=%x1e%H%x1f%(trailers:key=Co-authored-by,valueonly,separator=%x1d)"
PLACEHOLDER_PROMPT = 'The quoted prompt reads "Placeholder prompt that produced material output."'
PLACEHOLDER_SENTENCE = "Placeholder sentence {number} stands in for the narrative the owner writes."
PLACEHOLDER_TAIL = ("Closing", "placeholder", "words", "fill", "the", "count", "to", "its", "exact", "total", "here.")
PLACEHOLDER_LEARNED = "Placeholder one. Placeholder two."
PLACEHOLDER_ENTRY = "- {directory}/ " + LONG_DASH + " placeholder by {models}, placeholder"
UNKNOWN_MODEL = "unnamed model"


class InputError(Exception):
    """An input of a counter is missing or malformed; the counter cannot run."""


# Counting ---------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Section:
    """One heading of the log and the text of the lines below it, up to the next heading."""

    heading: str
    line: int
    body: str


def whitespace_tokens(text: str) -> list[str]:
    return text.split()


def word_tokens(text: str) -> list[str]:
    """The whitespace tokens that hold a letter or digit."""
    return [token for token in text.split() if any(character.isalnum() for character in token)]


def is_heading(line: str) -> bool:
    return HEADING.match(line) is not None


def body_text(text: str) -> str:
    """The text with every heading line removed."""
    return "\n".join(line for line in text.splitlines() if not is_heading(line))


def split_sections(text: str) -> tuple[str, list[Section]]:
    """The text before the first heading, and each heading with its body."""
    preamble: list[str] = []
    sections: list[tuple[str, int, list[str]]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        match = HEADING.match(line)
        if match:
            sections.append((match.group(2), number, []))
        elif sections:
            sections[-1][2].append(line)
        else:
            preamble.append(line)
    return "\n".join(preamble), [Section(heading, line, "\n".join(body)) for heading, line, body in sections]


def section_body(sections: Sequence[Section], heading: str) -> str | None:
    """The body of the first section with this heading, or None."""
    for section in sections:
        if section.heading == heading:
            return section.body
    return None


def sentences(text: str) -> list[str]:
    """The sentences of a text: split after '.', '!' or '?' followed by white space; a part needs a letter or digit."""
    flat = " ".join(text.split())
    return [part for part in SENTENCE_END.split(flat) if any(character.isalnum() for character in part)]


def counter(problems: list[str], **detail: Any) -> dict[str, Any]:
    return {"passed": not problems, "problems": problems, **detail}


def count_t_log_01(text: str) -> dict[str, Any]:
    """T-LOG-01: the largest count (rule A) at most 300 and the smallest (rule B) at least 200."""
    body = body_text(text)
    largest = len(whitespace_tokens(text))
    smallest = len(word_tokens(body))
    runs = len(LETTER_DIGIT_RUN.findall(text))
    problems = []
    if largest > WORD_LIMIT:
        problems.append(f"rule A, whitespace tokens of the whole file: {largest}, more than {WORD_LIMIT}")
    if smallest < WORD_FLOOR:
        problems.append(f"rule B, tokens with a letter or digit in the body: {smallest}, fewer than {WORD_FLOOR}")
    return counter(
        problems,
        sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        counts={
            "rule_a_whitespace_tokens_whole_file": largest,
            "rule_b_word_tokens_body": smallest,
            "whitespace_tokens_body": len(whitespace_tokens(body)),
            "word_tokens_whole_file": len(word_tokens(text)),
            "letter_and_digit_runs_whole_file": runs,
        },
        information={
            "letter_and_digit_runs_over_300": runs > WORD_LIMIT,
            "note": "the runs count is information only; the row judges rule A and rule B",
        },
    )


def heading_problems(found: Sequence[str], expected: Sequence[str]) -> list[str]:
    """Each missing, repeated, extra or reordered section."""
    if list(found) == list(expected):
        return []
    problems = []
    for heading in expected:
        count = list(found).count(heading)
        if count == 0:
            problems.append(f"missing section: {heading!r}")
        elif count > 1:
            problems.append(f"section {heading!r} appears {count} times")
    problems.extend(f"extra section: {heading!r}" for heading in found if heading not in expected)
    order: list[str] = []
    for heading in found:
        if heading in expected and heading not in order:
            order.append(heading)
    if order != [heading for heading in expected if heading in order]:
        problems.append(f"sections out of order: {order}")
    return problems


def count_t_log_10(text: str, headings: Sequence[str]) -> dict[str, Any]:
    """T-LOG-10: the five template headings once each in order, the narrative and the whole file within limits."""
    _, sections = split_sections(text)
    found = [section.heading for section in sections]
    problems = heading_problems(found, headings)
    narrative = section_body(sections, headings[1]) if len(headings) > 1 else None
    counts: dict[str, int | None] = {
        "narrative_rule_a_whitespace_tokens": None,
        "narrative_rule_b_word_tokens": None,
        "whole_file_rule_a_whitespace_tokens": len(whitespace_tokens(text)),
        "whole_file_rule_b_word_tokens_body": len(word_tokens(body_text(text))),
        "whole_file_word_tokens": len(word_tokens(text)),
    }
    if narrative is None:
        problems.append("no development narrative section to count")
    else:
        for rule, key, tokens in (
            ("rule A", "narrative_rule_a_whitespace_tokens", len(whitespace_tokens(narrative))),
            ("rule B", "narrative_rule_b_word_tokens", len(word_tokens(narrative))),
        ):
            counts[key] = tokens
            if not WORD_FLOOR <= tokens <= WORD_LIMIT:
                problems.append(f"narrative, {rule}: {tokens} tokens, outside {WORD_FLOOR} to {WORD_LIMIT}")
    for name in ("whole_file_rule_a_whitespace_tokens", "whole_file_rule_b_word_tokens_body", "whole_file_word_tokens"):
        total = counts[name]
        if total is not None and total > WORD_LIMIT:
            problems.append(f"{name.replace('_', ' ')}: {total}, more than {WORD_LIMIT}")
    return counter(problems, headings_expected=list(headings), headings_found=found, counts=counts)


@dataclass(frozen=True)
class Tree:
    """The paths of the tree that stands for the archive."""

    paths: frozenset[str]

    def has(self, path: str) -> bool:
        """True for a file of the tree, or a directory that holds one (a trailing slash allowed)."""
        clean = path.strip("/")
        if not clean or clean.startswith("../") or "/../" in f"/{clean}/":
            return False
        return clean in self.paths or any(item.startswith(f"{clean}/") for item in self.paths)


def top_directory(path: str) -> str | None:
    """The first component of a path that lies in a directory, else None."""
    clean = path.strip("/")
    if "/" not in path.strip("/") and not path.endswith("/"):
        return None
    return clean.split("/", 1)[0] or None


def parse_entry(line: str, models: Sequence[str]) -> tuple[dict[str, str] | None, str | None]:
    """An attribution entry's path, description, models and change, or the reason the line is not one."""
    outside = [character for character in line if not character.isascii()]
    if outside and outside != [LONG_DASH]:
        return None, "holds a character outside ASCII other than one long dash"
    head = ENTRY_HEAD.match(line)
    if head is None:
        return None, "not '<path> <long dash> <description>' with a path that holds a slash or a dot"
    rest = head.group("rest")
    for by in re.finditer(r" by ", rest):
        what, after = rest[: by.start()], rest[by.end() :]
        for comma in re.finditer(r", ", after):
            named, changed = after[: comma.start()], after[comma.end() :]
            parts = named.split(" and ")
            if what.strip() and changed.strip() and all(part in models for part in parts):
                return {"path": head.group("path"), "what": what, "models": named, "changed": changed}, None
    return None, "the description is not '<what was generated> by <model of the inventory>, <what changed>'"


def entry_paths(section: str | None) -> list[str]:
    """The path of every line of the attribution section that has an entry's head."""
    if section is None:
        return []
    return [head.group("path") for line in section.splitlines() if (head := ENTRY_HEAD.match(line.strip()))]


def count_t_log_11(text: str, headings: Sequence[str], models: Sequence[str], tree: Tree) -> dict[str, Any]:
    """T-LOG-11: a quoted prompt, entries in the template's form with existing paths, 2 or 3 learned sentences."""
    _, sections = split_sections(text)
    problems: list[str] = []
    narrative = section_body(sections, headings[1]) or ""
    quotes = [span for span in QUOTED.findall(narrative) if len(span.split()) >= QUOTE_MIN_WORDS]
    if not quotes:
        problems.append(f"the narrative quotes no prompt (no double-quoted span of {QUOTE_MIN_WORDS} or more words)")
    attribution = section_body(sections, headings[2])
    entries: list[dict[str, Any]] = []
    if attribution is None:
        problems.append("no attribution section")
    else:
        for line in attribution.splitlines():
            if not line.strip():
                continue
            parsed, reason = parse_entry(line.strip(), models)
            exists = tree.has(parsed["path"]) if parsed else None
            entries.append({"line": line.strip(), "entry": parsed, "path_in_tree": exists, "reason": reason})
            if parsed is None:
                problems.append(f"attribution line {line.strip()!r}: {reason}")
            elif not exists:
                problems.append(f"attribution path {parsed['path']!r} is not in the tree")
        if not entries:
            problems.append("the attribution section has no entry")
    learned = section_body(sections, headings[-1])
    count = len(sentences(learned)) if learned is not None else 0
    if not LEARNED_SENTENCES[0] <= count <= LEARNED_SENTENCES[1]:
        problems.append(f"the last section has {count} sentences, not 2 or 3")
    return counter(
        problems,
        quoted_prompts=len(quotes),
        attribution_entries=entries,
        learned_sentences=count,
        inventory_models=list(models),
    )


def by_subpackage(modules: Iterable[str]) -> dict[str, dict[str, list[str]]]:
    """Modules grouped by top-level directory, then by the directory that holds them."""
    grouped: dict[str, dict[str, list[str]]] = {}
    for module in sorted(modules):
        directory = top_directory(module) or "(root)"
        holder = module.rsplit("/", 1)[0] if "/" in module else "(root)"
        grouped.setdefault(directory, {}).setdefault(holder, []).append(module)
    return grouped


def count_t_log_08(
    text: str, headings: Sequence[str], written: Mapping[str, Sequence[str]], tree: Tree
) -> dict[str, Any]:
    """T-LOG-08: the directories of the attribution section equal the directories that hold model-written modules."""
    _, sections = split_sections(text)
    attribution = section_body(sections, headings[2])
    named_paths = entry_paths(attribution)
    named = sorted({directory for path in named_paths if (directory := top_directory(path)) is not None})
    expected = sorted({directory for module in written if (directory := top_directory(module)) is not None})
    root_modules = sorted(module for module in written if top_directory(module) is None)
    problems = [
        f"directory {name}/ holds model-written modules and is not named" for name in expected if name not in named
    ]
    problems += [
        f"directory {name}/ is named but holds no model-written module" for name in named if name not in expected
    ]
    problems += [f"directory {name}/ is named but is not in the tree" for name in named if not tree.has(name)]
    problems += [f"attribution path {path!r} names no directory" for path in named_paths if top_directory(path) is None]
    models_by_directory: dict[str, set[str]] = {}
    for module, names in written.items():
        models_by_directory.setdefault(top_directory(module) or "(root)", set()).update(names)
    return counter(
        problems,
        directories_with_model_written_modules=expected,
        directories_named=named,
        named_found=f"{len([name for name in expected if name in named])} of {len(expected)}",
        model_written_modules=len(written),
        model_written_modules_at_the_root=root_modules,
        names_by_directory={name: sorted(values) for name, values in sorted(models_by_directory.items())},
        modules_by_directory_and_subpackage=by_subpackage(written),
    )


# Git, the tree and the trailers --------------------------------------------------------------------------------


def is_module(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return name in MODULE_NAMES or PurePosixPath(name).suffix in MODULE_SUFFIXES


def tree_paths(repository: Path, commit: str) -> tuple[str, list[str]]:
    """The commit id and the paths of its files under the assignment directory, from Git objects."""
    if not commit or commit.startswith("-"):
        raise InputError(f"{commit!r} is not a revision")
    try:
        commit_id = build_release.git(repository, "rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}")
        prefix = build_release.resolve_prefix(repository, None)
        listing = build_release.git(
            repository, "ls-tree", "-r", "-z", "--name-only", "--full-tree", f"{commit_id.decode().strip()}:{prefix}"
        )
    except build_release.GitReadError as error:
        raise InputError(str(error)) from error
    paths = [raw.decode("utf-8", errors="backslashreplace") for raw in listing.split(b"\0") if raw]
    return commit_id.decode("ascii").strip(), sorted(paths)


def archive_paths(paths: Iterable[str]) -> list[str]:
    """The paths that the release archive would hold (scripts/build_release.py, EXCLUDED_PATHS)."""
    return sorted(path for path in paths if not build_release.is_excluded(path))


def trailer_log(repository: Path, commit: str) -> str:
    """Every commit reachable from commit that touches the assignment directory, with its trailers and files."""
    try:
        output = build_release.git(
            repository,
            "-c",
            "core.quotepath=off",
            "-c",
            "color.ui=never",
            "-c",
            "log.showSignature=false",
            "log",
            "--no-renames",
            "--name-only",
            "--relative",
            GIT_LOG_FORMAT,
            commit,
            "--",
            ".",
        )
    except build_release.GitReadError as error:
        raise InputError(str(error)) from error
    return output.decode("utf-8", errors="backslashreplace")


def names_in(value: str, names: Sequence[str]) -> list[str]:
    """The inventory names that a trailer value names, matched whole and in any letter case."""
    found = []
    for name in names:
        if re.search(r"(?<![A-Za-z0-9])" + re.escape(name) + r"(?![A-Za-z0-9]|\.[0-9])", value, re.IGNORECASE):
            found.append(name)
    return found


def model_written(log: str, modules: Iterable[str], names: Sequence[str]) -> dict[str, list[str]]:
    """Each module that a commit carrying a co-author trailer with an inventory name added or changed, and the names."""
    wanted = set(modules)
    written: dict[str, set[str]] = {}
    for record in log.split("\x1e"):
        if not record.strip():
            continue
        header, _, files = record.partition("\n")
        _, _, trailers = header.partition("\x1f")
        matched = {name for value in trailers.split("\x1d") for name in names_in(value, names)}
        if not matched:
            continue
        for path in files.splitlines():
            if path in wanted:
                written.setdefault(path, set()).update(matched)
    return {path: sorted(found) for path, found in sorted(written.items())}


# The inventory -----------------------------------------------------------------------------------------------------


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise InputError(f"cannot read {path.name} as JSON: {type(error).__name__}") from error


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def seal_checker() -> Any:
    """scripts/workflow.py's compute_seal where the ledger tool is present, else None."""
    try:
        import workflow
    except ImportError:
        return None
    return workflow.compute_seal


def pinned_inventory_files(root: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The AI-tool inventory files that a ledger event pins with their current digest, and the files no event pins."""
    candidates = []
    for path in sorted((root / EVIDENCE).glob("*.json")):
        try:
            value = read_json(path)
        except InputError:
            continue
        schema = value.get("schema") if isinstance(value, dict) else None
        if isinstance(schema, str) and schema.startswith(INVENTORY_SCHEMA_PREFIX):
            candidates.append((f"{EVIDENCE}/{path.name}", sha256_file(path), schema))
    seal = seal_checker()
    events = []
    for path in sorted((root / EVENTS).glob("*.json")):
        try:
            event = read_json(path)
        except InputError:
            continue
        if isinstance(event, dict):
            events.append((path.name, event))
    used: list[dict[str, Any]] = []
    ignored: list[dict[str, Any]] = []
    for relative, digest, schema in candidates:
        pins: list[dict[str, Any]] = []
        for name, event in events:
            evidence = event.get("evidence") or []
            if any(
                isinstance(pin, dict) and pin.get("path") == relative and pin.get("sha256") == digest
                for pin in evidence
            ):
                sealed = (
                    None if seal is None else (event.get("seal") == seal(event) and name == f"{event.get('id')}.json")
                )
                pins.append({"event": event.get("id"), "kind": event.get("kind"), "sealed": sealed})
        entry = {"path": relative, "sha256": digest, "schema": schema, "pinned_by": pins}
        (used if any(pin["sealed"] is not False for pin in pins) else ignored).append(entry)
    return used, ignored


def inventory_entries(root: Path, files: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    """The tool and model of every entry of the inventory files, with the entries that an addendum adds."""
    entries: list[dict[str, str]] = []

    def take(item: object) -> None:
        if isinstance(item, dict) and isinstance(item.get("tool"), str) and isinstance(item.get("model"), str):
            entries.append({"tool": item["tool"], "model": item["model"]})

    for file in files:
        value = read_json(root / file["path"])
        for item in value.get("entries") or []:
            take(item)
        for correction in value.get("corrections") or []:
            corrected = correction.get("corrected_value") if isinstance(correction, dict) else None
            if isinstance(corrected, dict):
                take(corrected.get("added_entry"))
    return entries


def short_tool_name(tool: str) -> str:
    """The tool text before its first comma, without a leading 'the '."""
    name = tool.split(",", 1)[0].strip()
    return name[4:] if name.lower().startswith("the ") else name


def has_version(model: str) -> bool:
    return any(character.isdigit() for character in model) and not model.lower().startswith("not identified")


def inventory_models(entries: Sequence[Mapping[str, str]]) -> list[str]:
    """The models of the inventory that carry a version, in order of first appearance."""
    models: list[str] = []
    for entry in entries:
        if has_version(entry["model"]) and entry["model"] not in models:
            models.append(entry["model"])
    return models


def tools_lines(entries: Sequence[Mapping[str, str]]) -> list[str]:
    """The AI-tools section: one list line per tool with its models; a model without a name is 'unnamed model'."""
    tools: dict[str, list[str]] = {}
    for entry in entries:
        label = entry["model"] if has_version(entry["model"]) else UNKNOWN_MODEL
        labels = tools.setdefault(short_tool_name(entry["tool"]), [])
        if label not in labels:
            labels.append(label)
    return [f"- {tool}: {', '.join(labels)}" for tool, labels in tools.items()]


def template_headings(root: Path) -> tuple[list[str], str]:
    """The five headings of the M0 template record and the record's SHA-256."""
    path = root / TEMPLATE_RECORD
    value = read_json(path)
    headings = value.get("headings") if isinstance(value, dict) else None
    if not isinstance(headings, list) or len(headings) != 5 or not all(isinstance(item, str) for item in headings):
        raise InputError(f"{TEMPLATE_RECORD} does not list five headings")
    return list(headings), sha256_file(path)


# The skeleton ------------------------------------------------------------------------------------------------------


def placeholder_narrative(tokens: int = NARRATIVE_TOKENS) -> str:
    """A placeholder narrative of exactly that many tokens, each holding a letter or digit, quoting a prompt."""
    words = PLACEHOLDER_PROMPT.split()
    number = 1
    while len(words) + len(PLACEHOLDER_SENTENCE.split()) <= tokens:
        words += PLACEHOLDER_SENTENCE.format(number=number).split()
        number += 1
    rest = tokens - len(words)
    if rest > 0:
        tail = list(PLACEHOLDER_TAIL[:rest])
        tail[-1] = tail[-1].rstrip(".") + "."
        words += tail
    return textwrap.fill(" ".join(words[:tokens]), width=100, break_long_words=False, break_on_hyphens=False)


def attribution_lines(models_by_directory: Mapping[str, Sequence[str]]) -> list[str]:
    """One placeholder entry per directory, naming the inventory models of its modules' trailers."""
    return [
        PLACEHOLDER_ENTRY.format(directory=directory, models=" and ".join(models) if models else UNKNOWN_MODEL)
        for directory, models in sorted(models_by_directory.items())
    ]


def build_skeleton(headings: Sequence[str], tools: Sequence[str], entries: Sequence[str]) -> str:
    """The skeleton PROCESS_LOG.md of the dry run."""
    bodies = [list(tools), [placeholder_narrative()], list(entries), [], [PLACEHOLDER_LEARNED]]
    lines: list[str] = []
    for heading, body in zip(headings, bodies, strict=True):
        lines += [f"## {heading}", ""]
        if body:
            lines += [*body, ""]
    return "\n".join(lines).rstrip("\n") + "\n"


def section_tokens(text: str) -> dict[str, int]:
    """The whitespace tokens of each section's heading line and body."""
    _, sections = split_sections(text)
    return {section.heading: len(whitespace_tokens(section.body)) for section in sections}


# Running the counters ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Context:
    """What the counters read besides the log: the commit, its tree, the inventory and the model-written modules."""

    commit: str
    tree: Tree
    modules: tuple[str, ...]
    code_directories: tuple[str, ...]
    written: Mapping[str, Sequence[str]]
    headings: tuple[str, ...]
    template_sha256: str
    inventory_files: tuple[Mapping[str, Any], ...]
    inventory_files_not_pinned: tuple[Mapping[str, Any], ...]
    entries: tuple[Mapping[str, str], ...]
    models: tuple[str, ...]


def load_context(root: Path, repository: Path, commit: str) -> Context:
    headings, template_sha = template_headings(root)
    used, ignored = pinned_inventory_files(root)
    if not used:
        raise InputError("no AI-tool inventory file under planning/evidence/ is pinned by a ledger event")
    entries = inventory_entries(root, used)
    models = inventory_models(entries)
    names = list(dict.fromkeys([*models, *(short_tool_name(entry["tool"]) for entry in entries)]))
    commit_id, paths = tree_paths(repository, commit)
    archive = archive_paths(paths)
    modules = tuple(path for path in archive if is_module(path))
    directories = tuple(sorted({directory for path in modules if (directory := top_directory(path)) is not None}))
    written = model_written(trailer_log(repository, commit_id), modules, names)
    return Context(
        commit=commit_id,
        tree=Tree(frozenset(archive)),
        modules=modules,
        code_directories=directories,
        written=written,
        headings=tuple(headings),
        template_sha256=template_sha,
        inventory_files=tuple(used),
        inventory_files_not_pinned=tuple(ignored),
        entries=tuple(entries),
        models=tuple(models),
    )


def run_counters(text: str, context: Context) -> dict[str, dict[str, Any]]:
    return {
        "T-LOG-01": count_t_log_01(text),
        "T-LOG-08": count_t_log_08(text, context.headings, context.written, context.tree),
        "T-LOG-10": count_t_log_10(text, context.headings),
        "T-LOG-11": count_t_log_11(text, context.headings, context.models, context.tree),
    }


def models_by_directory(context: Context) -> dict[str, list[str]]:
    """For each directory with a model-written module, the inventory models with a version its trailers name."""
    found: dict[str, set[str]] = {}
    for module, names in context.written.items():
        directory = top_directory(module)
        if directory is not None:
            found.setdefault(directory, set()).update(name for name in names if name in context.models)
    return {directory: [model for model in context.models if model in names] for directory, names in found.items()}


def report(check_id: str, text: str, context: Context, counters: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    whole = len(whitespace_tokens(text))
    return {
        "schema": REPORT_SCHEMA,
        "check_id": check_id,
        "passed": all(entry["passed"] for entry in counters.values()),
        "inputs": {
            "commit": context.commit,
            "tree": (
                "the files of the commit under the assignment directory, read from Git, less the archive exclusions"
                " of scripts/build_release.py, in place of the release archive"
            ),
            "template_record": {"path": str(TEMPLATE_RECORD), "sha256": context.template_sha256},
            "inventory_files": list(context.inventory_files),
            "inventory_files_not_pinned": list(context.inventory_files_not_pinned),
        },
        "inventory": {"entries": list(context.entries), "models_with_version": list(context.models)},
        "log": {"sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "bytes": len(text.encode("utf-8"))},
        "budget": {
            "whitespace_tokens_whole_file": whole,
            "whitespace_tokens_left_under_300": WORD_LIMIT - whole,
            "heading_tokens": sum(len(whitespace_tokens(line)) for line in text.splitlines() if is_heading(line)),
            "section_body_tokens": section_tokens(text),
            "list_mark_tokens": sum(1 for token in whitespace_tokens(text) if token in ("-", "*")),
        },
        "tree": {
            "files": len(context.tree.paths),
            "modules": len(context.modules),
            "code_directories": list(context.code_directories),
            "module_rule": f"suffix in {sorted(MODULE_SUFFIXES)} or name in {sorted(MODULE_NAMES)}",
        },
        "counters": dict(counters),
        "checks": [
            {"name": f"counter of {name}", "passed": entry["passed"], "problems": entry["problems"]}
            for name, entry in counters.items()
        ],
    }


def dry_run(root: Path = ASSIGNMENT, repository: Path = ASSIGNMENT, commit: str = "HEAD") -> tuple[dict[str, Any], str]:
    """The T-LOG-12 report and the skeleton it judged."""
    context = load_context(root, repository, commit)
    skeleton = build_skeleton(
        context.headings, tools_lines(context.entries), attribution_lines(models_by_directory(context))
    )
    result = report("T-LOG-12", skeleton, context, run_counters(skeleton, context))
    result["skeleton"] = {
        "text": skeleton,
        "sha256": hashlib.sha256(skeleton.encode("utf-8")).hexdigest(),
        "built_from": {
            "headings": "the five headings of the template record, each written as '## <heading>'",
            "narrative": f"a placeholder of exactly {NARRATIVE_TOKENS} tokens with a letter or digit, quoting a prompt",
            "ai_tools": "one list line per tool of the pinned inventory files, with its models",
            "attribution": "one placeholder entry per top-level directory that holds a model-written module",
            "verification": "empty: the row names no placeholder for it",
            "learned": f"two placeholder sentences: {PLACEHOLDER_LEARNED!r}",
        },
        "is_process_log": False,
    }
    return result, skeleton


def count_log(
    log: Path, root: Path = ASSIGNMENT, repository: Path = ASSIGNMENT, commit: str = "HEAD"
) -> dict[str, Any]:
    """The four counters on a given process log."""
    try:
        text = log.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise InputError(f"cannot read the log {log.name}: {type(error).__name__}") from error
    context = load_context(root, repository, commit)
    return report("T-LOG-01, T-LOG-08, T-LOG-10, T-LOG-11", text, context, run_counters(text, context))


def json_bytes(value: Mapping[str, Any]) -> bytes:
    return (json.dumps(value, indent=1, sort_keys=True, ensure_ascii=True) + "\n").encode("ascii")


def write_new(path: Path, data: bytes) -> None:
    """Write data to a file that must not exist yet."""
    with path.open("xb") as handle:
        handle.write(data)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python3 scripts/process_log_checks.py", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    dry = commands.add_parser("dry-run", help="T-LOG-12: build the skeleton log and run the four counters on it")
    dry.add_argument("--skeleton-out", type=Path, help="also write the skeleton to this new file")
    count = commands.add_parser("count", help="run the four counters on a process log")
    count.add_argument("--log", type=Path, required=True)
    for command in (dry, count):
        command.add_argument("--report", type=Path, required=True, help="the JSON report, a new file")
        command.add_argument("--commit", default="HEAD", help="the commit whose tree stands for the archive")
        command.add_argument(
            "--root", type=Path, default=ASSIGNMENT, help="the assignment directory (default: this one)"
        )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    try:
        if arguments.command == "dry-run":
            result, skeleton = dry_run(arguments.root, arguments.root, arguments.commit)
            write_new(arguments.report, json_bytes(result))
            if arguments.skeleton_out is not None:
                write_new(arguments.skeleton_out, skeleton.encode("utf-8"))
        else:
            result = count_log(arguments.log, arguments.root, arguments.root, arguments.commit)
            write_new(arguments.report, json_bytes(result))
    except FileExistsError as error:
        print(f"error: {Path(error.filename or '').name} exists; reports are written to a new file", file=sys.stderr)
        return 2
    except (InputError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    for entry in result["checks"]:
        print(f"{result['check_id']} {'pass' if entry['passed'] else 'FAIL'}  {entry['name']}")
        for problem in entry["problems"][:5]:
            print(f"    {problem}")
    print(f"whitespace tokens left under 300: {result['budget']['whitespace_tokens_left_under_300']}")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
