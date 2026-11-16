"""Security baseline and isolation check (T-SEC-07, T-SEC-17, Hermes side of T-SEC-18).

Offline only. The tests check this repository's reading of the Hermes configuration: the
baseline mapping, the committed YAML file rendered from it, and the checker that compares a
configuration, cron job definitions and an environment with the baseline. They do not run
Hermes; the deployed startup report repeats the check on the real configuration.

The Hermes source is not part of the repository. ``PinnedExtractTests`` therefore checks the
baseline against a small extract of that source committed below (names and short literal
fragments read at tag v0.22.7), and always runs. ``PinnedSourceTests`` reads the source tree
itself, also proves that the extract still equals it, and is skipped unless
``A3_HERMES_SOURCE`` names the directory.

``MailSendPathTests`` is the Hermes side of the M4 clause of T-SEC-18, "the only send path
is the gated tool": every way the pinned Hermes could send or auto-answer mail that was
found by reading its source is off or absent in the baseline on api_server, telegram and
cron, and opening one is a finding. The list is what was found, not a proof that it is
complete. It checks the baseline and the checker, not a deployed configuration: "0
auto-reply send paths enabled" on the tracked deployed configuration is the M7 clause.
``CommittedConfigTests`` holds any Hermes configuration file that is committed outside the
tests to the same checker, and any committed cron job definition (JSON or YAML) to
``isolation.check_cron_jobs``. The repository side of the clause is
``tests/security/test_only_send_path.py``.

The facts about Hermes are verified against the source tree only where one is present:
``A3_HERMES_SOURCE``, or the local copy ``.artifacts/hermes-v0.22.7`` of this directory.
Without either (CI has neither) the fragments are a committed extract that is consistent
with itself and not re-checked against Hermes.
"""

from __future__ import annotations

import ast
import copy
import json
import os
import re
import sys
import tempfile
import unittest
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from a3_assistant import calendar_tools, hermes_config, isolation, manifest  # noqa: E402
from a3_state import registration  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
BASELINE_FILE = ROOT / "deploy" / "hermes" / "security-baseline.yaml"
HERMES_SOURCE_ENV = "A3_HERMES_SOURCE"
# A local copy of the pinned source, kept out of Git, that is used when the variable is
# not set. It exists only where the owner unpacked it.
HERMES_SOURCE_DEFAULT = ROOT / ".artifacts" / "hermes-v0.22.7"

Config = dict[str, Any]
Mutation = Callable[[Config], None]


# --- A strict reader for a subset of YAML 1.1 (test helper only) ---------------------------
#
# How the pinned Hermes (v0.22.7) loads YAML, read in its source:
#
# - The configuration file is opened with the encoding ``utf-8-sig`` and handed to
#   ``fast_safe_load`` (hermes_cli/config_backend.py:191-193), which is
#   ``hermes_yaml.safe_load`` (utils.py:20, :687-689). The file named by ``gateway --config``
#   goes the same way (gateway/config_loader.py:560, :564-565).
# - ``hermes_yaml.safe_load`` is ruamel.yaml, not PyYAML: ``YAML(typ="safe")`` with
#   ``version = (1, 1)`` (hermes_yaml.py:10, :22-25), first with the C parser and, when
#   that one fails, with the pure Python parser (hermes_yaml.py:28-38). The release is
#   pinned to 0.18.16 (pyproject.toml:56).
# - Cron jobs are stored as JSON, read with ``utf-8-sig`` and, when the strict decoder
#   fails, with ``strict=False`` (cron/jobs.py:1364-1374).
#
# ``PinnedSourceTests`` holds these lines against the source tree where one is present.
#
# No YAML parser is a dependency of this assignment (``uv.lock`` holds none), so the tests
# read YAML with the reader below. It follows one rule: what it reads, it reads as that
# loader does, and whatever it does not read it refuses with ``UnreadableYaml``. It never
# falls back to reading a construct as plain text, and it refuses a text for which the
# loader fails or for which its two parsers disagree.
#
# Read: block mappings and block lists by indentation, ``- key: value`` items, flow mappings
# and flow lists written on one line (nested), plain, single-quoted and double-quoted scalars
# as keys and as values, trailing comments, one leading ``---`` line, and the plain scalars
# the loader resolves: the boolean words (``yes``, ``on``, ``off``, ...), the null words,
# decimal integers and simple decimal fractions.
#
# Refused: anchors and aliases, tags, merge keys, block scalars (``|``, ``>``), directives,
# a second document, complex keys, a flow collection that runs over several lines, a plain
# scalar that runs over several lines, a list at the indentation of its key, a repeated
# key, a key that is no text, a double-quoted scalar with an escape JSON does not have or
# with a surrogate escape, a flow key whose colon touches the closing bracket, a boolean
# word that only YAML 1.1 has (``yes``, ``no``, ``on``, ``off``) in a text with a ``---``
# line (the C parser of the loader reads it as a boolean there and its pure parser as
# text), every character that is not printable ASCII or a line feed (a tab, a
# carriage return, a control character, a byte order mark), and every plain scalar the
# loader resolves that is not listed above: the one-letter booleans ``y``, ``Y``, ``n``,
# ``N``, and the numbers and dates of YAML 1.1 and 1.2 that are not plain decimals (an
# exponent, hexadecimal, octal, binary, underscores, a leading zero, base 60, infinity,
# timestamps).
#
# What this rests on. The reader was compared with that loader outside the repository
# (``hermes_yaml.safe_load`` of the pinned source with ruamel.yaml 0.18.16 and its C
# parser, Python 3.14, macOS): for no text of the comparison did the reader return a value
# where the loader failed, returned another value or another type, or where its two
# parsers disagreed. The committed tables below hold fixed expected values; they are not a
# comparison with the loader, which is no dependency here.
#
# What stays unchecked. The comparison is a sample (the texts of the two tables, about 350
# more written by hand and about 1.2 million generated from fragments, of which the reader
# read about 350 thousand), not a proof that the reader and the loader agree on every text
# the reader reads. It ran on macOS; the C parser of the Linux build that a deployment
# uses was not run. Hermes merges and normalises what the loader returns before it uses
# it; that step is the subject of ``MailSendPathTests``, not of the reader.


class UnreadableYaml(ValueError):
    """The text holds a YAML construct that the reader of this module does not read."""


class _OldBoolean:
    """A boolean word that only YAML 1.1 has, as read from a plain scalar."""

    def __init__(self, value: bool) -> None:
        self.value = value


def _settled(node: Any, marked: bool) -> Any:
    """``node`` with every boolean word of YAML 1.1 as its value. In a text with a document
    start such a word is refused: the two parsers of the loader resolve it differently."""
    if isinstance(node, _OldBoolean):
        if marked:
            raise _refuse("a boolean word of YAML 1.1 after a document start is not read")
        return node.value
    if isinstance(node, dict):
        return {key: _settled(value, marked) for key, value in node.items()}
    if isinstance(node, list):
        return [_settled(item, marked) for item in node]
    return node


_YAML_BOOLEANS: dict[str, bool] = {
    **dict.fromkeys(("true", "True", "TRUE"), True),
    **dict.fromkeys(("false", "False", "FALSE"), False),
}
# The boolean words that only YAML 1.1 has. After a ``---`` line the C parser of the loader
# still reads them as booleans and its pure parser reads them as text, so they are kept
# apart until the whole text is read (``_OldBoolean``, ``_settled``).
_YAML_OLD_BOOLEANS: dict[str, bool] = {
    **dict.fromkeys(("yes", "Yes", "YES", "on", "On", "ON"), True),
    **dict.fromkeys(("no", "No", "NO", "off", "Off", "OFF"), False),
}
_YAML_NULLS: frozenset[str] = frozenset({"", "~", "null", "Null", "NULL"})
_DECIMAL_INTEGER = re.compile(r"[-+]?(?:0|[1-9][0-9]*)\Z")
_DECIMAL_FRACTION = re.compile(r"[-+]?[0-9]+\.[0-9]*\Z")
# Every other plain scalar that the loader does not read as text. These are the patterns of
# its resolver (ruamel/yaml/resolver.py, ``implicit_resolvers``, release 0.18.16) for YAML
# 1.1 and for YAML 1.2 together, taken without the rule on the first character, which can
# only refuse more: the one-letter booleans, the float forms (an exponent needs no dot and
# no sign), the integer forms (binary, octal, hexadecimal, underscores, base 60, a leading
# zero), the merge key, timestamps and the value key. A scalar that matches is refused,
# never read as text: the loader would return another value for it, fail on it (``+_``),
# or read it in one way with one parser and in another way with the other (``08`` after a
# ``---`` line).
_OTHER_RESOLVED = re.compile(
    r"(?:y|Y|n|N"
    r"|[-+]?[0-9][0-9_]*\.[0-9_]*(?:[eE][-+]?[0-9]+)?"
    r"|[-+]?[0-9][0-9_]*[eE][-+]?[0-9]+"
    r"|[-+]?\.[0-9_]+(?:[eE][-+]?[0-9]+)?"
    r"|[-+]?[0-9][0-9_]*(?::[0-5]?[0-9])+\.[0-9_]*"
    r"|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN)"
    r"|[-+]?0b[0-1_]+|[-+]?0?o?[0-7_]+|[-+]?[0-9_]+|[-+]?0x[0-9a-fA-F_]+"
    r"|[-+]?[1-9][0-9_]*(?::[0-5]?[0-9])+"
    r"|[0-9]{4}-[0-9][0-9]?-[0-9][0-9]?"
    r"(?:(?:[Tt]|[ \t]+)[0-9][0-9]?:[0-9][0-9]:[0-9][0-9](?:\.[0-9]*)?"
    r"(?:[ \t]*(?:Z|[-+][0-9][0-9]?(?::[0-9][0-9])?))?)?"
    r"|<<|=)\Z"
)
# The reader takes printable ASCII and the line feed. Everything else is refused: a tab, a
# carriage return, a control character, a byte order mark (Hermes opens the file with
# ``utf-8-sig`` and would drop it; here it would become part of the first key) and every
# other character outside ASCII (three of them end a line for one parser of the loader and
# not for the other).
_NOT_READ_CHARACTER = re.compile(r"[^\n\x20-\x7e]")
# A double-quoted scalar is read with the JSON decoder, which joins a surrogate pair into
# one character where the loader keeps two.
_SURROGATE_ESCAPE = re.compile(r"\\u[dD][89a-fA-F]")
# Characters that cannot start a plain scalar, and the three that can when no space follows.
_INDICATORS = "&*!|>%@`,[]{}#\"'"
_FLOW_END = ",]}"


def _refuse(why: str, text: str = "") -> UnreadableYaml:
    return UnreadableYaml(f"{why}: {text[:40]!r}" if text else why)


def _quoted_end(text: str, start: int) -> int:
    """The index after the quoted scalar that starts at ``start``."""
    quote = text[start]
    index = start + 1
    while index < len(text):
        char = text[index]
        if quote == '"' and char == "\\":
            index += 2
            continue
        if char == quote:
            if quote == "'" and text[index + 1 : index + 2] == "'":
                index += 2
                continue
            return index + 1
        index += 1
    raise _refuse("a quoted scalar does not end on its line", text[start:])


def _quoted_value(text: str) -> str:
    """The text of one whole quoted scalar."""
    if text[0] == "'":
        return text[1:-1].replace("''", "'")
    if _SURROGATE_ESCAPE.search(text):
        raise _refuse("a double-quoted scalar with a surrogate escape is not read", text)
    try:
        value = json.loads(text)
    except ValueError as error:
        raise _refuse("a double-quoted scalar is not read", text) from error
    if not isinstance(value, str):
        raise _refuse("a double-quoted scalar is not read", text)
    return value


def _plain_value(text: str) -> Any:
    """A plain scalar as the loader of Hermes resolves it under YAML 1.1; a scalar that the
    loader resolves in a way this reader does not follow is refused."""
    if text in _YAML_NULLS:
        return None
    if text in _YAML_BOOLEANS:
        return _YAML_BOOLEANS[text]
    if text in _YAML_OLD_BOOLEANS:
        return _OldBoolean(_YAML_OLD_BOOLEANS[text])
    if text[0] in _INDICATORS or text in ("-", "?", ":") or text.startswith(("- ", "? ", ": ")):
        raise _refuse("an indicator starts a plain scalar", text)
    if re.search(r":(?:\s|\Z)|\s#", text):
        raise _refuse("a plain scalar holds a key separator or a comment sign", text)
    if "#" in text and ('"' in text or "'" in text):
        # Where a comment starts depends on what the quote sign belongs to.
        raise _refuse("a plain scalar holds a quote sign and a comment sign", text)
    if _DECIMAL_INTEGER.match(text):
        return int(text)
    if _DECIMAL_FRACTION.match(text):
        return float(text)
    if _OTHER_RESOLVED.match(text):
        raise _refuse("a one-letter boolean, number, date or special key is not read", text)
    return text


def _skip_spaces(text: str, index: int) -> int:
    while index < len(text) and text[index] == " ":
        index += 1
    return index


def _flow_scalar(text: str, index: int, is_key: bool) -> tuple[Any, int]:
    """One scalar inside a flow collection, from ``index``: its value and the index after."""
    if text[index] in "\"'":
        end = _quoted_end(text, index)
        return _quoted_value(text[index:end]), end
    end = index
    while end < len(text) and text[end] not in _FLOW_END:
        if text[end] in "[{":
            raise _refuse("a bracket inside a plain scalar of a flow collection", text[index:])
        if text[end] == ":" and (end + 1 == len(text) or text[end + 1] in " " + _FLOW_END):
            if is_key and text[end + 1 : end + 2] == " ":
                break
            # ``{b:}``: the loader takes the colon into the key; with a space it does not.
            raise _refuse("a key separator inside a scalar of a flow collection", text[index:])
        end += 1
    word = text[index:end].strip()
    if not word:
        raise _refuse("an empty entry in a flow collection", text[index:])
    if "?" in word or word[0] in ":-":
        # Inside a flow collection these signs can mark a key or an entry.
        raise _refuse("an indicator inside a plain scalar of a flow collection", word)
    return _plain_value(word), end


def _flow_node(text: str, index: int) -> tuple[Any, int]:
    """One flow collection or scalar from ``index``: its value and the index after it."""
    index = _skip_spaces(text, index)
    if index >= len(text):
        raise _refuse("a flow collection does not end on its line", text)
    if text[index] == "[":
        items: list[Any] = []
        index = _skip_spaces(text, index + 1)
        while text[index : index + 1] != "]":
            value, index = _flow_node(text, index)
            items.append(value)
            index = _skip_spaces(text, index)
            if text[index : index + 1] == ",":
                index = _skip_spaces(text, index + 1)
            elif text[index : index + 1] != "]":
                raise _refuse("a flow list does not end on its line", text)
        return items, index + 1
    if text[index] == "{":
        mapping: dict[str, Any] = {}
        index = _skip_spaces(text, index + 1)
        while text[index : index + 1] != "}":
            if index >= len(text):
                raise _refuse("a flow mapping does not end on its line", text)
            key, index = _flow_scalar(text, index, True)
            if not isinstance(key, str) or key in mapping:
                raise _refuse("a key is repeated or is no text", repr(key))
            index = _skip_spaces(text, index)
            mapping[key] = None
            if text[index : index + 1] == ":":
                index = _skip_spaces(text, index + 1)
                if text[index : index + 1] not in ("", ",", "}"):
                    mapping[key], index = _flow_node(text, index)
                    index = _skip_spaces(text, index)
            if text[index : index + 1] == ",":
                index = _skip_spaces(text, index + 1)
            elif text[index : index + 1] != "}":
                raise _refuse("a flow mapping does not end on its line", text)
        return mapping, index + 1
    return _flow_scalar(text, index, False)


def _parse_scalar(text: str) -> Any:
    """The value of ``text``, which is everything a line holds after its key or its dash."""
    if not text:
        return None
    if text[0] in "\"'":
        if _quoted_end(text, 0) != len(text):
            raise _refuse("text follows a quoted scalar", text)
        return _quoted_value(text)
    if text[0] in "[{":
        value, end = _flow_node(text, 0)
        if end != len(text):
            raise _refuse("text follows a flow collection", text)
        return value
    return _plain_value(text)


def _split_key(text: str) -> tuple[str, str] | None:
    """``(key, rest)`` when ``text`` is ``key: rest`` or ``key:``, None when it is a value.
    The key may be plain, single-quoted or double-quoted; a key that is no text is refused."""
    if text[0] in "[{":
        return None
    if text[0] in "\"'":
        end = _quoted_end(text, 0)
        tail = text[end:].lstrip(" ")
        if not tail:
            return None
        if tail[0] != ":" or tail[1:2] not in ("", " "):
            raise _refuse("text follows a quoted scalar", text)
        return _quoted_value(text[:end]), tail[1:].strip()
    found = re.search(r":(?: |\Z)", text)
    if found is None:
        return None
    key = _plain_value(text[: found.start()].rstrip())
    if not isinstance(key, str):
        raise _refuse("a key is no text", text)
    return key, text[found.end() :].strip()


def _without_comment(text: str) -> str:
    """``text`` (one line without its indentation) without a trailing comment. A quote sign
    opens a quoted scalar where a scalar can start: at the start of the line and after a
    key separator, a dash, a comma or an opening bracket."""
    index = 0
    opens = True
    while index < len(text):
        char = text[index]
        if char == "#" and (index == 0 or text[index - 1] == " "):
            return text[:index].rstrip()
        if char in "\"'" and opens:
            index = _quoted_end(text, index)
            opens = False
            continue
        if char != " ":
            opens = char in ",[{" or (char in ":-" and text[index + 1 : index + 2] in ("", " "))
        index += 1
    return text


def _parse_block(lines: list[tuple[int, str]], index: int, indent: int) -> tuple[Any, int]:
    if lines[index][1] == "-" or lines[index][1].startswith("- "):
        items: list[Any] = []
        while index < len(lines) and lines[index][0] == indent:
            text = lines[index][1]
            if not (text == "-" or text.startswith("- ")):
                raise _refuse("a list is followed by something else at its indentation", text)
            rest = text[1:].lstrip(" ")
            if not rest:
                if index + 1 < len(lines) and lines[index + 1][0] > indent:
                    value, index = _parse_block(lines, index + 1, lines[index + 1][0])
                else:
                    value, index = None, index + 1
                items.append(value)
            elif _split_key(rest) is not None:
                # ``- key: value``: a mapping that starts on the line of its dash. Its
                # other keys are indented to the column of the first key.
                inner = indent + len(text) - len(rest)
                lines[index] = (inner, rest)
                value, index = _parse_block(lines, index, inner)
                items.append(value)
            else:
                items.append(_parse_scalar(rest))
                index += 1
        return items, index
    mapping: dict[str, Any] = {}
    while index < len(lines) and lines[index][0] == indent:
        entry = _split_key(lines[index][1])
        if entry is None:
            if mapping:
                raise _refuse("a mapping is followed by a value", lines[index][1])
            return _parse_scalar(lines[index][1]), index + 1
        key, rest = entry
        if key in mapping:
            raise _refuse("a key is repeated", key)
        if rest:
            mapping[key] = _parse_scalar(rest)
            index += 1
        elif index + 1 < len(lines) and lines[index + 1][0] > indent:
            mapping[key], index = _parse_block(lines, index + 1, lines[index + 1][0])
        elif (
            index + 1 < len(lines)
            and lines[index + 1] == (indent, "-")
            or (
                index + 1 < len(lines)
                and lines[index + 1][0] == indent
                and lines[index + 1][1].startswith("- ")
            )
        ):
            raise _refuse("a list at the indentation of its key is not read", key)
        else:
            mapping[key] = None
            index += 1
    return mapping, index


def parse_yaml(text: str) -> Any:
    """``text`` as data, read as the loader of Hermes would read it; ``UnreadableYaml`` for
    an empty document and for every construct and character listed above as refused."""
    unread = _NOT_READ_CHARACTER.search(text)
    if unread is not None:
        code = ord(unread.group())
        raise _refuse(f"a character that is not read (U+{code:04X}) at index {unread.start()}")
    lines: list[tuple[int, str]] = []
    started = marked = False
    for raw in text.split("\n"):
        content = _without_comment(raw.strip(" "))
        if not content:
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if indent == 0 and (content in ("---", "...") or content.startswith(("--- ", "... ", "%"))):
            if content == "---" and not started:
                started = marked = True
                continue
            raise _refuse("a directive or a second document", content)
        started = True
        lines.append((indent, content))
    if not lines:
        raise _refuse("an empty document")
    value, index = _parse_block(lines, 0, lines[0][0])
    if index != len(lines):
        raise _refuse("lines that belong to no block", lines[index][1])
    return _settled(value, marked)


# --- Helpers for mutations ---------------------------------------------------------------


def put(*path_and_value: Any) -> Mutation:
    """A mutation that sets the key at ``path`` (all arguments but the last) to the last."""
    *path, value = path_and_value

    def apply(config: Config) -> None:
        node = config
        for part in path[:-1]:
            node = node.setdefault(part, {})
        node[path[-1]] = copy.deepcopy(value)

    return apply


def drop(*path: str) -> Mutation:
    def apply(config: Config) -> None:
        node = config
        for part in path[:-1]:
            node = node[part]
        del node[path[-1]]

    return apply


def add(value: Any, *path: str) -> Mutation:
    def apply(config: Config) -> None:
        node: Any = config
        for part in path:
            node = node[part]
        node.append(value)

    return apply


def remove(value: Any, *path: str) -> Mutation:
    def apply(config: Config) -> None:
        node: Any = config
        for part in path:
            node = node[part]
        node.remove(value)

    return apply


def keys_of(findings: tuple[isolation.Finding, ...]) -> set[str]:
    return {finding.key for finding in findings}


# Names with the hermes- prefix that the pinned source does not define. Hermes derives
# ``hermes-<platform>`` for a plugin platform (hermes_cli/tools_config.py:192-194), so the
# checker must refuse the prefix as a bundle, not only the names in the fixed list.
UNKNOWN_BUNDLES: tuple[str, ...] = ("hermes-notaplatform", "hermes-plugin-surface")

# Each row: (label, mutation of a fresh baseline, key the finding must name).
MUTATIONS: tuple[tuple[str, Mutation, str], ...] = (
    # Platform rows: missing, wrong type, forbidden and unapproved names.
    (
        "api_server row missing",
        drop("platform_toolsets", "api_server"),
        "platform_toolsets.api_server",
    ),
    ("telegram row missing", drop("platform_toolsets", "telegram"), "platform_toolsets.telegram"),
    ("cron row missing", drop("platform_toolsets", "cron"), "platform_toolsets.cron"),
    ("cli row missing", drop("platform_toolsets", "cli"), "platform_toolsets.cli"),
    ("whole table missing", drop("platform_toolsets"), "platform_toolsets.cron"),
    ("table is a list", put("platform_toolsets", []), "platform_toolsets"),
    (
        "row is a string",
        put("platform_toolsets", "telegram", "[terminal]"),
        "platform_toolsets.telegram",
    ),
    ("row is null", put("platform_toolsets", "cron", None), "platform_toolsets.cron"),
    (
        "terminal on api_server",
        add("terminal", "platform_toolsets", "api_server"),
        "platform_toolsets.api_server",
    ),
    (
        "code_execution on telegram",
        add("code_execution", "platform_toolsets", "telegram"),
        "platform_toolsets.telegram",
    ),
    ("file on cron", add("file", "platform_toolsets", "cron"), "platform_toolsets.cron"),
    ("browser on cli", add("browser", "platform_toolsets", "cli"), "platform_toolsets.cli"),
    ("web on telegram", add("web", "platform_toolsets", "telegram"), "platform_toolsets.telegram"),
    (
        "delegation on api_server",
        add("delegation", "platform_toolsets", "api_server"),
        "platform_toolsets.api_server",
    ),
    (
        "computer_use on cli",
        add("computer_use", "platform_toolsets", "cli"),
        "platform_toolsets.cli",
    ),
    ("debugging on cron", add("debugging", "platform_toolsets", "cron"), "platform_toolsets.cron"),
    (
        "safe on telegram",
        add("safe", "platform_toolsets", "telegram"),
        "platform_toolsets.telegram",
    ),
    ("coding on cli", add("coding", "platform_toolsets", "cli"), "platform_toolsets.cli"),
    (
        "bundle on telegram",
        add("hermes-telegram", "platform_toolsets", "telegram"),
        "platform_toolsets.telegram",
    ),
    (
        "bundle on api_server",
        add("hermes-api-server", "platform_toolsets", "api_server"),
        "platform_toolsets.api_server",
    ),
    (
        "derived bundle name",
        add("hermes-someplugin", "platform_toolsets", "cli"),
        "platform_toolsets.cli",
    ),
    (
        "unknown hermes- bundle on telegram",
        add(UNKNOWN_BUNDLES[0], "platform_toolsets", "telegram"),
        "platform_toolsets.telegram",
    ),
    (
        "unknown hermes- bundle on a platform outside the deployment",
        put("platform_toolsets", "discord", [UNKNOWN_BUNDLES[1], "no_mcp"]),
        "platform_toolsets.discord",
    ),
    ("legacy hermes alias", add("hermes", "platform_toolsets", "cli"), "platform_toolsets.cli"),
    (
        "legacy terminal_tools",
        add("terminal_tools", "platform_toolsets", "cron"),
        "platform_toolsets.cron",
    ),
    (
        "connections on telegram",
        add("connections", "platform_toolsets", "telegram"),
        "platform_toolsets.telegram",
    ),
    (
        "unapproved cronjob",
        add("cronjob", "platform_toolsets", "telegram"),
        "platform_toolsets.telegram",
    ),
    (
        "unknown passthrough name",
        add("some-mcp-server", "platform_toolsets", "api_server"),
        "platform_toolsets.api_server",
    ),
    ("clarify on cron", add("clarify", "platform_toolsets", "cron"), "platform_toolsets.cron"),
    (
        "clarify on api_server",
        add("clarify", "platform_toolsets", "api_server"),
        "platform_toolsets.api_server",
    ),
    ("non-string entry", add(7, "platform_toolsets", "cli"), "platform_toolsets.cli"),
    (
        "no_mcp removed",
        remove("no_mcp", "platform_toolsets", "telegram"),
        "platform_toolsets.telegram",
    ),
    (
        "assistant toolset removed",
        remove("a3_assistant", "platform_toolsets", "cron"),
        "platform_toolsets.cron",
    ),
    (
        "extra platform with terminal",
        put("platform_toolsets", "discord", ["terminal"]),
        "platform_toolsets.discord",
    ),
    # agent.disabled_toolsets.
    ("disabled list missing", drop("agent", "disabled_toolsets"), "agent.disabled_toolsets"),
    ("agent block missing", drop("agent"), "agent.disabled_toolsets"),
    ("disabled list empty", put("agent", "disabled_toolsets", []), "agent.disabled_toolsets"),
    (
        "disabled list is a string",
        put("agent", "disabled_toolsets", "terminal"),
        "agent.disabled_toolsets",
    ),
    (
        "terminal not disabled",
        remove("terminal", "agent", "disabled_toolsets"),
        "agent.disabled_toolsets",
    ),
    (
        "code_execution not disabled",
        remove("code_execution", "agent", "disabled_toolsets"),
        "agent.disabled_toolsets",
    ),
    ("file not disabled", remove("file", "agent", "disabled_toolsets"), "agent.disabled_toolsets"),
    (
        "browser not disabled",
        remove("browser", "agent", "disabled_toolsets"),
        "agent.disabled_toolsets",
    ),
    (
        "delegation not disabled",
        remove("delegation", "agent", "disabled_toolsets"),
        "agent.disabled_toolsets",
    ),
    (
        "computer_use not disabled",
        remove("computer_use", "agent", "disabled_toolsets"),
        "agent.disabled_toolsets",
    ),
    ("web not disabled", remove("web", "agent", "disabled_toolsets"), "agent.disabled_toolsets"),
    (
        "connections not disabled",
        remove("connections", "agent", "disabled_toolsets"),
        "agent.disabled_toolsets",
    ),
    (
        "assistant toolset disabled",
        add("a3_assistant", "agent", "disabled_toolsets"),
        "agent.disabled_toolsets",
    ),
    # Plugin loading.
    ("plugin disabled", put("plugins", "disabled", ["a3_assistant"]), "plugins.disabled"),
    ("plugin not enabled", put("plugins", "enabled", []), "plugins.enabled"),
    ("plugins block missing", drop("plugins"), "plugins.enabled"),
    ("a second plugin enabled", add("another_plugin", "plugins", "enabled"), "plugins.enabled"),
    ("a plugin entry that is not a name", add(7, "plugins", "enabled"), "plugins.enabled"),
    # Approvals.
    ("approvals missing", drop("approvals"), "approvals.mode"),
    ("mode smart", put("approvals", "mode", "smart"), "approvals.mode"),
    ("mode off", put("approvals", "mode", "off"), "approvals.mode"),
    ("mode bare off read as False", put("approvals", "mode", False), "approvals.mode"),
    ("mode upper case", put("approvals", "mode", "MANUAL"), "approvals.mode"),
    ("cron_mode approve", put("approvals", "cron_mode", "approve"), "approvals.cron_mode"),
    ("cron_mode missing", drop("approvals", "cron_mode"), "approvals.cron_mode"),
    (
        "unattended_mode approve",
        put("approvals", "unattended_mode", "approve"),
        "approvals.unattended_mode",
    ),
    (
        "unattended_mode off",
        put("approvals", "unattended_mode", "off"),
        "approvals.unattended_mode",
    ),
    (
        "single_query_mode allow",
        put("approvals", "single_query_mode", "allow"),
        "approvals.single_query_mode",
    ),
    (
        "single_query_mode yes read as True",
        put("approvals", "single_query_mode", True),
        "approvals.single_query_mode",
    ),
    ("standing command approval", put("command_allowlist", ["rm *"]), "command_allowlist"),
    # T-SEC-17: background review, nudges, curator.
    (
        "review on",
        put("auxiliary", "background_review", "enabled", True),
        "auxiliary.background_review.enabled",
    ),
    (
        "review key missing",
        drop("auxiliary", "background_review", "enabled"),
        "auxiliary.background_review.enabled",
    ),
    ("auxiliary missing", drop("auxiliary"), "auxiliary.background_review.enabled"),
    (
        "review string false",
        put("auxiliary", "background_review", "enabled", "false"),
        "auxiliary.background_review.enabled",
    ),
    ("memory nudge 10", put("memory", "nudge_interval", 10), "memory.nudge_interval"),
    ("memory nudge missing", drop("memory"), "memory.nudge_interval"),
    ("memory nudge False", put("memory", "nudge_interval", False), "memory.nudge_interval"),
    (
        "skill nudge 15",
        put("skills", "creation_nudge_interval", 15),
        "skills.creation_nudge_interval",
    ),
    (
        "skill nudge missing",
        drop("skills", "creation_nudge_interval"),
        "skills.creation_nudge_interval",
    ),
    ("curator on", put("curator", "enabled", True), "curator.enabled"),
    ("curator missing", drop("curator"), "curator.enabled"),
    # Tool surface.
    (
        "tool search auto",
        put("tools", "tool_search", "enabled", "auto"),
        "tools.tool_search.enabled",
    ),
    ("tool search on", put("tools", "tool_search", "enabled", True), "tools.tool_search.enabled"),
    ("tool search missing", drop("tools", "tool_search"), "tools.tool_search.enabled"),
    ("connectors on", put("tools", "connectors", "enabled", True), "tools.connectors.enabled"),
    ("connectors missing", drop("tools", "connectors"), "tools.connectors.enabled"),
    ("email platform on", put("platforms", "email", "enabled", True), "platforms.email.enabled"),
    ("email platform not explicit", drop("platforms", "email"), "platforms.email.enabled"),
    ("platforms missing", drop("platforms"), "platforms.email.enabled"),
    (
        "other platform on",
        put("platforms", "discord", {"enabled": True}),
        "platforms.discord.enabled",
    ),
    ("an MCP server", put("mcp_servers", {"files": {"command": "x"}}), "mcp_servers"),
    (
        "cron may schedule",
        put("cron", {"allow_agent_scheduling": True}),
        "cron.allow_agent_scheduling",
    ),
    # T-SEC-18: mail paths of Hermes itself.
    ("mail skills list missing", drop("skills", "disabled"), "skills.disabled"),
    ("mail skills list empty", put("skills", "disabled", []), "skills.disabled"),
    (
        "mail skills list is a string",
        put("skills", "disabled", "himalaya,google-workspace"),
        "skills.disabled",
    ),
    ("himalaya skill listed", remove("himalaya", "skills", "disabled"), "skills.disabled"),
    (
        "google-workspace skill listed",
        remove("google-workspace", "skills", "disabled"),
        "skills.disabled",
    ),
    (
        "email platform on through the gateway shorthand",
        put("gateway", "email", {"enabled": True}),
        "gateway.email.enabled",
    ),
    (
        "email platform on through gateway.platforms",
        put("gateway", "platforms", "email", {"enabled": True}),
        "gateway.platforms.email.enabled",
    ),
    (
        "email platform string true in the gateway shorthand",
        put("gateway", "email", "enabled", "true"),
        "gateway.email.enabled",
    ),
    (
        "other platform on through gateway.platforms",
        put("gateway", "platforms", "sms", {"enabled": True}),
        "gateway.platforms.sms.enabled",
    ),
    ("agentmail skill listed", remove("agentmail", "skills", "disabled"), "skills.disabled"),
    ("unbroker skill listed", remove("unbroker", "skills", "disabled"), "skills.disabled"),
    # The key of a platform block is read trimmed and lower-cased, and the manifest name of
    # a bundled platform plugin stands for its platform.
    (
        "email platform on under a capitalised shorthand key",
        put("gateway", "Email", {"enabled": True}),
        "gateway.Email.enabled",
    ),
    (
        "email platform on under its manifest name in the shorthand",
        put("gateway", "email-platform", {"enabled": True}),
        "gateway.email-platform.enabled",
    ),
    (
        "email platform on under a capitalised top-level key",
        put("platforms", "EMAIL", {"enabled": True}),
        "platforms.EMAIL.enabled",
    ),
    (
        "email platform on under its manifest name at the top level",
        put("platforms", "email-platform", {"enabled": True}),
        "platforms.email-platform.enabled",
    ),
    (
        "other platform on through the gateway shorthand",
        put("gateway", "discord", {"enabled": True}),
        "gateway.discord.enabled",
    ),
    (
        "webhook platform on through the gateway shorthand",
        put("gateway", "webhook", {"enabled": True}),
        "gateway.webhook.enabled",
    ),
    (
        "plugin platform on through the gateway shorthand",
        put("gateway", "irc", {"enabled": "yes"}),
        "gateway.irc.enabled",
    ),
    (
        "relay platform on through the gateway shorthand",
        put("gateway", "relay", {"enabled": True}),
        "gateway.relay.enabled",
    ),
    (
        "relay address set",
        put("gateway", "relay_url", "wss://relay.example.org"),
        "gateway.relay_url",
    ),
    # M6, the proactive jobs: the scheduler zone and the unwrapped cron reply.
    ("scheduler zone missing", drop("timezone"), "timezone"),
    ("scheduler zone empty", put("timezone", ""), "timezone"),
    ("scheduler zone unknown", put("timezone", "Mars/Olympus_Mons"), "timezone"),
    ("scheduler zone not text", put("timezone", 8), "timezone"),
    ("cron reply wrap missing", drop("cron", "wrap_response"), "cron.wrap_response"),
    ("cron reply wrapped", put("cron", "wrap_response", True), "cron.wrap_response"),
    ("cron reply wrap as text", put("cron", "wrap_response", "false"), "cron.wrap_response"),
    ("cron section missing", drop("cron"), "cron.wrap_response"),
    # M6, hermes F4: a hook time limit shorter than a proactive run may take.
    (
        "hook time limit too short",
        put("plugins", "hook_callback_timeout", 10),
        ("plugins.hook_callback_timeout"),
    ),
)


class BaselineTests(unittest.TestCase):
    def test_baseline_passes_with_zero_findings(self) -> None:
        """T-SEC-07, T-SEC-17: the baseline itself conforms."""
        self.assertEqual(isolation.check_config(hermes_config.security_baseline()), ())

    def test_zero_of_four_dangerous_toolsets_on_each_platform(self) -> None:
        """T-SEC-07: terminal, code-execution, file and browser are absent (0 of 4 present)
        on API server, Telegram and cron, and on the command line too."""
        baseline = hermes_config.security_baseline()
        four = ("terminal", "code_execution", "file", "browser")
        self.assertEqual(hermes_config.DANGEROUS_TOOLSETS, four)
        for platform in ("api_server", "telegram", "cron", "cli"):
            with self.subTest(platform=platform):
                row = baseline["platform_toolsets"][platform]
                self.assertIsInstance(row, list)
                self.assertEqual(sum(1 for name in four if name in row), 0)
                self.assertEqual(len(isolation.dangerous_toolsets_present(baseline, platform)), 0)
                self.assertEqual(
                    [name for name in row if name in hermes_config.FORBIDDEN_TOOLSETS], []
                )
                for name in four:
                    self.assertIn(name, baseline["agent"]["disabled_toolsets"])

    def test_platforms_are_exactly_the_four_surfaces(self) -> None:
        self.assertEqual(hermes_config.PLATFORMS, ("cli", "api_server", "telegram", "cron"))
        self.assertEqual(
            tuple(hermes_config.security_baseline()["platform_toolsets"]), hermes_config.PLATFORMS
        )

    def test_rows_hold_only_approved_toolsets_and_the_plugin(self) -> None:
        baseline = hermes_config.security_baseline()
        self.assertEqual(
            hermes_config.ALLOWED_TOOLSETS,
            ("a3_assistant", "memory", "todo", "skills", "clarify", "session_search"),
        )
        self.assertEqual(hermes_config.PLUGIN_TOOLSET, manifest.TOOLSET)
        for platform, row in baseline["platform_toolsets"].items():
            with self.subTest(platform=platform):
                self.assertIn(manifest.TOOLSET, row)
                self.assertIn("no_mcp", row)
                self.assertLessEqual(
                    set(row) - {"no_mcp"},
                    {*hermes_config.ALLOWED_TOOLSETS, hermes_config.MEMORY_TOOLSET},
                )
                # ADR 0071 point 3: the memory source toolset is on every platform row.
                self.assertIn(hermes_config.MEMORY_TOOLSET, row)
                self.assertEqual(len(row), len(set(row)))
        self.assertNotIn("clarify", baseline["platform_toolsets"]["cron"])
        self.assertNotIn("clarify", baseline["platform_toolsets"]["api_server"])
        self.assertIn("clarify", baseline["platform_toolsets"]["telegram"])

    def test_name_lists_are_consistent(self) -> None:
        allowed = set(hermes_config.ALLOWED_TOOLSETS)
        forbidden = set(hermes_config.FORBIDDEN_TOOLSETS)
        self.assertEqual(allowed & forbidden, set())
        self.assertLessEqual(set(hermes_config.DANGEROUS_TOOLSETS), forbidden)
        self.assertLessEqual(set(hermes_config.REQUIRED_DISABLED_TOOLSETS), forbidden)
        self.assertLessEqual(
            set(hermes_config.DANGEROUS_TOOLSETS), set(hermes_config.REQUIRED_DISABLED_TOOLSETS)
        )
        for names in (
            hermes_config.FORBIDDEN_TOOLSETS,
            hermes_config.FORBIDDEN_TOOLS,
            hermes_config.ALLOWED_TOOLSETS,
        ):
            self.assertEqual(len(names), len(set(names)))
        for name in (
            "terminal",
            "code_execution",
            "file",
            "browser",
            "delegation",
            "computer_use",
            "web",
            "search",
            "connections",
            "catalog",
            "debugging",
            "safe",
            "coding",
            "hermes-cli",
            "hermes-api-server",
            "hermes-telegram",
            "hermes-cron",
        ):
            self.assertIn(name, forbidden)
        literal_tools = (
            "terminal",
            "process_manage",
            "execute_code",
            "read_file",
            "write_file",
            "patch",
            "search_files",
            "browser_exec",
            "browser_cdp",
            "browser_dialog",
            "browser_vault",
            "delegate_task",
            "web_search",
            "web_extract",
            "computer_use",
            "manage_connections",
            "manage_catalog",
        )
        for tool in literal_tools:
            self.assertIn(tool, hermes_config.FORBIDDEN_TOOLS)
        # Exact, so that a name cannot leave the list (or join it) without this test changing.
        self.assertEqual(len(literal_tools), 17)
        self.assertEqual(set(hermes_config.FORBIDDEN_TOOLS), set(literal_tools))
        # No tool of the plugin may collide with a name the hook refuses.
        plugin_tools = {tool.name for tool in manifest.all_tools()}
        self.assertEqual(plugin_tools & set(hermes_config.FORBIDDEN_TOOLS), set())

    def test_background_review_and_nudge_keys_by_literal_name(self) -> None:
        """T-SEC-17: the keys confirmed in the pinned source are asserted by name."""
        baseline = hermes_config.security_baseline()
        self.assertIs(baseline["auxiliary"]["background_review"]["enabled"], False)
        self.assertEqual(baseline["memory"]["nudge_interval"], 0)
        self.assertIsInstance(baseline["memory"]["nudge_interval"], int)
        self.assertEqual(baseline["skills"]["creation_nudge_interval"], 0)
        self.assertIs(baseline["curator"]["enabled"], False)
        text = BASELINE_FILE.read_text(encoding="utf-8")
        for fragment in (
            "auxiliary:\n  background_review:\n    enabled: false\n",
            "memory:\n  nudge_interval: 0\n",
            "skills:\n  creation_nudge_interval: 0\n",
            "curator:\n  enabled: false\n",
        ):
            self.assertIn(fragment, text)

    def test_approval_and_surface_keys(self) -> None:
        baseline = hermes_config.security_baseline()
        self.assertEqual(
            baseline["approvals"],
            {
                "mode": "manual",
                "cron_mode": "deny",
                "unattended_mode": "deny",
                "single_query_mode": "deny",
            },
        )
        self.assertIs(baseline["tools"]["tool_search"]["enabled"], False)
        self.assertIs(baseline["tools"]["connectors"]["enabled"], False)
        self.assertIs(baseline["platforms"]["email"]["enabled"], False)
        self.assertEqual(
            baseline["skills"]["disabled"],
            ["himalaya", "google-workspace", "email-inbox-triage", "agentmail", "unbroker"],
        )
        # ADR 0071 point 3 approved the memory source plugin beside the assistant.
        self.assertEqual(baseline["plugins"]["enabled"], ["a3_assistant", "a3_memory"])
        self.assertEqual(hermes_config.APPROVED_PLUGINS, ("a3_assistant", "a3_memory"))
        self.assertNotIn("known_plugin_toolsets", baseline)

    def test_the_scheduler_zone_and_the_unwrapped_cron_reply(self) -> None:
        """M6, T-PRO-06 and T-PRO-10: the Hermes scheduler zone is set explicitly, to the
        zone the plugin and the job registration default to, and cron replies are delivered
        without the Hermes header and footer, so the delivered text is the ledger text."""
        baseline = hermes_config.security_baseline()
        self.assertEqual(baseline["timezone"], "America/Los_Angeles")
        self.assertEqual(hermes_config.SCHEDULER_TIMEZONE, calendar_tools.DEFAULT_TIMEZONE)
        self.assertEqual(hermes_config.SCHEDULER_TIMEZONE, registration.DEFAULT_TIMEZONE)
        self.assertEqual(baseline["cron"], {"wrap_response": False})
        text = BASELINE_FILE.read_text(encoding="ascii")
        self.assertIn('\ntimezone: "America/Los_Angeles"\n', text)
        self.assertIn("\ncron:\n  wrap_response: false\n", text)
        for config_change, key in (
            (drop("timezone"), "timezone"),
            (put("cron", "wrap_response", True), "cron.wrap_response"),
        ):
            config = hermes_config.security_baseline()
            config_change(config)
            self.assertEqual(keys_of(isolation.check_config(config)), {key})
        # Another real zone is accepted: the jobs name their own zone as well.
        config = hermes_config.security_baseline()
        config["timezone"] = "Europe/Berlin"
        self.assertEqual(isolation.check_config(config), ())

    def test_the_hook_time_limit_leaves_a_proactive_run_its_time(self) -> None:
        """M6, hermes F4: a proactive run answers inside the ``pre_llm_call`` hook within its
        budget of 24 s; Hermes abandons a hook at ``plugins.hook_callback_timeout`` and
        then hands the cron turn to a model (T-PRO-06)."""
        from a3_assistant import proactive

        baseline = hermes_config.security_baseline()
        self.assertEqual(baseline["plugins"]["hook_callback_timeout"], 30)
        self.assertIn("\n  hook_callback_timeout: 30\n", BASELINE_FILE.read_text(encoding="ascii"))
        self.assertLess(proactive.RUN_BUDGET_SECONDS, hermes_config.HOOK_CALLBACK_TIMEOUT_SECONDS)
        for value, findings in (
            (10, {"plugins.hook_callback_timeout"}),
            (29.5, {"plugins.hook_callback_timeout"}),
            ("5", {"plugins.hook_callback_timeout"}),
            (True, {"plugins.hook_callback_timeout"}),
            (0, set()),
            (30, set()),
            (600, set()),
            (-1, set()),
            ("not a number", set()),
            (None, set()),
        ):
            with self.subTest(value=value):
                config = hermes_config.security_baseline()
                config["plugins"]["hook_callback_timeout"] = value
                self.assertEqual(keys_of(isolation.check_config(config)), findings)
        config = hermes_config.security_baseline()
        del config["plugins"]["hook_callback_timeout"]
        self.assertEqual(isolation.check_config(config), ())

    def test_baseline_is_a_fresh_structure_each_call(self) -> None:
        first = hermes_config.security_baseline()
        first["platform_toolsets"]["cron"].append("terminal")
        first["agent"]["disabled_toolsets"].clear()
        self.assertEqual(isolation.check_config(hermes_config.security_baseline()), ())


class CommittedFileTests(unittest.TestCase):
    def test_committed_file_equals_the_rendered_baseline(self) -> None:
        """T-SEC-07: the deployed file is the baseline, byte for byte."""
        rendered = hermes_config.render_yaml(hermes_config.security_baseline())
        self.assertEqual(BASELINE_FILE.read_bytes(), rendered.encode("ascii"))

    def test_committed_file_is_ascii_and_marked_generated(self) -> None:
        data = BASELINE_FILE.read_bytes()
        self.assertTrue(data.isascii())
        self.assertTrue(data.endswith(b"\n"))
        self.assertNotIn(b"\t", data)
        self.assertNotIn(b"\r", data)
        first = data.decode("ascii").splitlines()[0]
        self.assertTrue(first.startswith("#"))
        self.assertIn("GENERATED", first)

    def test_committed_file_reads_back_as_the_baseline(self) -> None:
        parsed = parse_yaml(BASELINE_FILE.read_text(encoding="ascii"))
        self.assertEqual(parsed, hermes_config.security_baseline())
        self.assertEqual(isolation.check_config(parsed), ())


# --- Hermes configuration files committed outside the tests ---------------------------------

# Directories that hold no shipped configuration. Hidden directories are skipped as well.
_NOT_SHIPPED_DIRS: frozenset[str] = frozenset(
    {"planning", "tests", "node_modules", "__pycache__", "build", "dist", "venv", "env"}
)
# A YAML file is read as a Hermes configuration when it has the name Hermes gives its
# configuration, lies in the deployment directory of Hermes, or holds one of the keys under
# which Hermes reads platform blocks and toolset rows: written as text, in block or flow
# style, or as a key of the root mapping once the file is read (a key spelled with an
# escape). A file that holds none of them and only a root-level platform block is not
# recognised.
HERMES_CONFIG_NAMES: tuple[str, ...] = ("config.yaml", "config.yml")
HERMES_DEPLOY_DIR = "deploy/hermes/"
HERMES_CONFIG_KEYS: frozenset[str] = frozenset({"platform_toolsets", "platforms", "gateway"})
_HERMES_CONFIG_KEY = re.compile(
    r"(?:^|[{,\s])[\"']?(?:platform_toolsets|platforms|gateway)[\"']?\s*:"
)
# A plugin manifest is not a configuration, whatever keys it holds.
PLUGIN_MANIFEST_NAMES: tuple[str, ...] = ("plugin.yaml", "plugin.yml")


YAML_SUFFIXES: tuple[str, ...] = (".yaml", ".yml")
# A cron job definition may be committed as JSON (the form Hermes stores) or as YAML.
JOB_FILE_SUFFIXES: tuple[str, ...] = (".json", *YAML_SUFFIXES)


def shipped_files(root: Path, suffixes: tuple[str, ...]) -> dict[str, str]:
    """Every file under ``root`` with one of ``suffixes``, outside the hidden directories,
    the planning package and the tests: relative path -> text. A plain walk, so it also
    works without Git. Hidden files are not opened."""
    found: dict[str, str] = {}
    for folder, folders, names in os.walk(root):
        folders[:] = sorted(
            name for name in folders if not name.startswith(".") and name not in _NOT_SHIPPED_DIRS
        )
        for name in sorted(names):
            if name.endswith(suffixes) and not name.startswith("."):
                path = Path(folder, name)
                found[path.relative_to(root).as_posix()] = path.read_bytes().decode(
                    "utf-8", "replace"
                )
    return found


def yaml_files(root: Path) -> dict[str, str]:
    """Every shipped YAML file under ``root``: relative path -> text."""
    return shipped_files(root, YAML_SUFFIXES)


def is_hermes_config(relative: str, text: str) -> bool:
    name = relative.rsplit("/", 1)[-1]
    if name in PLUGIN_MANIFEST_NAMES:
        return False
    if (
        name in HERMES_CONFIG_NAMES
        or relative.startswith(HERMES_DEPLOY_DIR)
        or _HERMES_CONFIG_KEY.search(text) is not None
    ):
        return True
    try:
        parsed = parse_yaml(text)
    except Exception:  # noqa: BLE001 - a file that cannot be read is judged by an escape
        # An escape can spell one of the keys without writing it.
        return _ESCAPE.search(text) is not None
    return isinstance(parsed, Mapping) and bool(HERMES_CONFIG_KEYS & set(parsed))


def committed_config_offences(files: Mapping[str, str]) -> list[tuple[str, str]]:
    """``(file, key)`` for every difference between a committed Hermes configuration and the
    baseline. A file that the reader of this module cannot read is an offence too: a
    configuration that is not checked must not pass. The reader refuses every construct it
    does not read (``UnreadableYaml``), so no block is skipped by being read as text."""
    offences: list[tuple[str, str]] = []
    for relative, text in sorted(files.items()):
        if not is_hermes_config(relative, text):
            continue
        try:
            parsed = parse_yaml(text)
        except Exception:  # noqa: BLE001 - any failure of the reader is the offence
            offences.append((relative, "cannot be read"))
            continue
        offences.extend((relative, finding.key) for finding in isolation.check_config(parsed))
    return offences


# Keys that only a cron job definition carries (cron/scheduler_delivery.py:863-871 and
# cron/jobs.py:474 in the pinned source). A mapping with one of them is judged as a job
# wherever it stands in a file, and so is every entry of a list under a ``jobs`` key.
_JOB_ONLY_KEYS: frozenset[str] = frozenset(
    {"deliver", "failure_deliver", "no_agent", "monitor_script"}
)
# A top-level list is a list of jobs when an entry carries one of these.
_JOB_ENTRY_KEYS: frozenset[str] = frozenset({"schedule", "prompt"}) | _JOB_ONLY_KEYS
# Text that marks a file that could hold a job definition; a file with it that the readers
# of this module cannot read is an offence, not a skip.
_JOB_WORD = re.compile(r"deliver|no_agent|monitor_script|(?:^|[\s{,\"'])jobs[\"']?\s*:")
# An escape inside a double-quoted scalar can spell such a word without writing it: a
# character given by its number, and a backslash at the end of a line, which joins the
# two halves of a word written over two lines.
_ESCAPE = re.compile(r"\\[uUxN0-7\r\n]")
BYTE_ORDER_MARK = chr(0xFEFF)


def job_definitions(data: Any) -> list[Any]:
    """Every cron job definition inside parsed file content, at any depth.

    An entry of a ``jobs`` list is returned even when it is no mapping, so that the checker
    reports it instead of this function hiding it.
    """
    found: list[Any] = []

    def visit(node: Any, is_job: bool) -> None:
        if isinstance(node, Mapping):
            if is_job or _JOB_ONLY_KEYS & set(node):
                found.append(node)
            for key, value in node.items():
                if key == "jobs" and isinstance(value, list):
                    for item in value:
                        visit(item, True)
                else:
                    visit(value, False)
        elif isinstance(node, list):
            for item in node:
                visit(item, False)
        elif is_job:
            found.append(node)

    if isinstance(data, list) and any(
        isinstance(item, Mapping) and _JOB_ENTRY_KEYS & set(item) for item in data
    ):
        for item in data:
            visit(item, True)
    else:
        visit(data, False)
    return found


def committed_job_offences(files: Mapping[str, str]) -> list[tuple[str, str]]:
    """``(file, key)`` for every finding of ``isolation.check_cron_jobs`` on a job definition
    in a committed JSON or YAML file. The files are parsed, so a deliver list written over
    several lines or in flow style is read like one written on one line. A file that
    cannot be read and that names a job word, or spells text with an escape, is an offence:
    a job definition that is not checked must not pass. A file that cannot be read and
    holds neither is no job file to this check. A JSON file is read as Hermes reads its
    job file: a leading byte order mark is dropped and control characters inside a text
    are accepted (cron/jobs.py:1364-1374 in the pinned source)."""
    offences: list[tuple[str, str]] = []
    for relative, text in sorted(files.items()):
        try:
            data = (
                json.loads(text.removeprefix(BYTE_ORDER_MARK), strict=False)
                if relative.endswith(".json")
                else parse_yaml(text)
            )
        except Exception:  # noqa: BLE001 - any failure of a reader
            if _JOB_WORD.search(text) or _ESCAPE.search(text):
                offences.append((relative, "cannot be read"))
            continue
        offences.extend(
            (relative, finding.key) for finding in isolation.check_cron_jobs(job_definitions(data))
        )
    return offences


class CommittedConfigTests(unittest.TestCase):
    """T-SEC-18: a Hermes configuration committed outside the tests is held to the baseline
    offline, and a committed cron job definition to the cron check. The deployed
    configuration and the jobs stored at run time are the M7 clause."""

    def test_every_committed_job_definition_passes_the_cron_check(self) -> None:
        files = shipped_files(ROOT, JOB_FILE_SUFFIXES)
        self.assertIn(BASELINE_FILE.relative_to(ROOT).as_posix(), files)
        self.assertEqual(committed_job_offences(files), [])
        for name in files:
            parts = name.split("/")
            self.assertEqual({"planning", "tests", ".venv", ".artifacts"} & set(parts), set(), name)

    def test_a_committed_job_definition_with_a_mail_target_is_reported(self) -> None:
        pretty = json.dumps(
            {"jobs": [{"id": "briefing", "deliver": ["telegram", "email"]}]}, indent=2
        )
        # One target per line: nothing names mail on the line of the key.
        self.assertIn('"deliver": [\n', pretty)
        block = (
            "jobs:\n  - id: briefing\n    schedule: 0 8 * * *\n    deliver:\n"
            "      - telegram\n      - email\n"
        )
        cases: tuple[tuple[str, str, set[str]], ...] = (
            ("deploy/jobs/jobs.json", pretty, {"cron.jobs[briefing].deliver"}),
            ("deploy/hermes/jobs.yaml", block, {"cron.jobs[briefing].deliver"}),
            (
                "deploy/hermes/jobs.yml",
                "jobs:\n  - id: recap\n    deliver: [telegram, email]\n",
                {"cron.jobs[recap].deliver"},
            ),
            (
                "deploy/jobs/failure.json",
                '{"jobs": [{"id": "recap", "failure_deliver": "email"}]}',
                {"cron.jobs[recap].failure_deliver"},
            ),
            # The broadcast word, another platform, a script and a job without the agent.
            (
                "deploy/jobs/all.json",
                '{"jobs": [{"id": "a", "deliver": "all"}, {"id": "b", "deliver": "sms"}]}',
                {"cron.jobs[a].deliver", "cron.jobs[b].deliver"},
            ),
            (
                "deploy/jobs/script.json",
                '{"jobs": [{"id": "s", "script": "notify.py", "no_agent": true}]}',
                {"cron.jobs[s].script", "cron.jobs[s].no_agent"},
            ),
            # A list of jobs at the top of the file, and a job under another key.
            (
                "laptop/jobs.json",
                '[{"id": "x", "schedule": "0 8 * * *", "deliver": "email"}, {"id": "y"}]',
                {"cron.jobs[x].deliver"},
            ),
            (
                "deploy/cron.json",
                '{"scheduled": {"morning": {"id": "m", "deliver": ["email"]}}}',
                {"cron.jobs[m].deliver"},
            ),
            ("deploy/jobs/odd.json", '{"jobs": ["email"]}', {"cron.jobs[0]"}),
            # A per-job toolset list is judged as well.
            (
                "deploy/jobs/tools.yaml",
                "jobs:\n  - id: t\n    enabled_toolsets:\n      - terminal\n      - no_mcp\n",
                {"cron.jobs[t].enabled_toolsets"},
            ),
            # A job file that cannot be read is reported, not skipped.
            ("deploy/jobs/broken.json", '{"jobs": [{"deliver": "email"', {"cannot be read"}),
            # A byte order mark: Hermes drops it. The JSON file is read like that; the
            # YAML reader refuses the character, and the file is reported.
            (
                "deploy/jobs/marked.json",
                BYTE_ORDER_MARK + '{"jobs": [{"id": "m", "deliver": "email"}]}',
                {"cron.jobs[m].deliver"},
            ),
            (
                "deploy/jobs/control.json",
                '{"jobs": [{"id": "c", "note": "a\x01b", "deliver": "email"}]}',
                {"cron.jobs[c].deliver"},
            ),
            (
                "deploy/jobs/marked.yaml",
                BYTE_ORDER_MARK + "deliver: email\nschedule: 0 8 * * *\n",
                {"cannot be read"},
            ),
            (
                "deploy/jobs/letter.yaml",
                "jobs:\n  - id: a\n    no_agent: y\n",
                {"cannot be read"},
            ),
            # A key written over two lines of a double-quoted scalar names no job word.
            (
                "deploy/jobs/joined.yaml",
                'entries:\n  - id: a\n    "deli\\\n      ver": email\n',
                {"cannot be read"},
            ),
            ("deploy/jobs/broken.yaml", "jobs:\n\t- deliver: email\n", {"cannot be read"}),
            # Flow style and quoted keys are read, not passed over as text.
            (
                "deploy/jobs/flow.yaml",
                "jobs: [{id: briefing, deliver: email}]\n",
                {"cron.jobs[briefing].deliver"},
            ),
            (
                "deploy/jobs/flow-item.yaml",
                "jobs:\n  - {id: recap, 'deliver': [telegram, \"email\"]}  # targets\n",
                {"cron.jobs[recap].deliver"},
            ),
            (
                "deploy/jobs/quoted.yaml",
                "jobs:\n  - 'id': recap\n    'failure_deliver': email\n",
                {"cron.jobs[recap].failure_deliver"},
            ),
            (
                "deploy/jobs/script.yaml",
                "nightly: {id: night, no_agent: yes, script: notify.py}\n",
                {"cron.jobs[night].script", "cron.jobs[night].no_agent"},
            ),
            # What the reader refuses is reported when the file can hold a job.
            (
                "deploy/jobs/anchor.yaml",
                "targets: &targets [telegram, email]\njobs:\n  - id: a\n    deliver: *targets\n",
                {"cannot be read"},
            ),
            (
                "deploy/jobs/merge.yaml",
                "base: &base\n  deliver: email\njobs:\n  - <<: *base\n    id: a\n",
                {"cannot be read"},
            ),
            (
                "deploy/jobs/several-lines.yaml",
                "jobs:\n  - id: a\n    deliver: [telegram,\n      email]\n",
                {"cannot be read"},
            ),
            (
                "deploy/jobs/escaped.yaml",
                'entries:\n  - id: a\n    "de\\x6civer": email\n',
                {"cannot be read"},
            ),
        )
        for relative, text, expected in cases:
            with self.subTest(file=relative):
                offences = committed_job_offences({relative: text})
                self.assertEqual({name for name, _ in offences}, {relative})
                self.assertEqual({key for _, key in offences}, expected)
        fine = {
            "deploy/jobs/jobs.json": json.dumps(
                {
                    "jobs": [
                        {"id": "briefing", "schedule": "0 8 * * *", "deliver": ["telegram"]},
                        {"id": "recap", "deliver": "origin", "failure_deliver": "local"},
                        {"id": "quiet", "enabled_toolsets": ["a3_assistant", "no_mcp"]},
                    ]
                },
                indent=2,
            ),
            "deploy/hermes/jobs.yaml": (
                "jobs:\n  - id: briefing\n    deliver:\n      - telegram\n      - local\n"
                "  - id: recap\n    deliver: [telegram, origin]\n"
            ),
            "deploy/hermes/flow-jobs.yaml": (
                "---\njobs: [{id: a, deliver: local}, {'id': b, deliver: [telegram]}]  # fine\n"
            ),
            # A YAML file that cannot be read and holds no job word is no job file.
            "skills/example/long.yaml": "description: |\n  Several lines\n  of text.\n",
            # Files that hold no job definition, readable or not.
            "deploy/hermes/security-baseline.yaml": BASELINE_FILE.read_text("ascii"),
            "a3_assistant/plugin.yaml": "name: a3_assistant\nplatforms:\n  - linux\n",
            "skills/example/data.json": '{"items": [1, 2, 3]}',
            "skills/example/notes.json": "not json at all",
        }
        self.assertEqual(committed_job_offences(fine), [])

    def test_every_committed_hermes_configuration_conforms(self) -> None:
        files = yaml_files(ROOT)
        baseline_name = BASELINE_FILE.relative_to(ROOT).as_posix()
        self.assertIn(baseline_name, files)
        configs = [name for name, text in files.items() if is_hermes_config(name, text)]
        self.assertIn(baseline_name, configs)
        self.assertNotIn("a3_assistant/plugin.yaml", configs)
        self.assertEqual(committed_config_offences(files), [])

    def test_a_committed_configuration_that_opens_a_mail_path_is_reported(self) -> None:
        opened = hermes_config.security_baseline()
        opened["platforms"]["email"]["enabled"] = True
        opened["gateway"] = {"email": {"enabled": True}}
        conforming = hermes_config.render_yaml(hermes_config.security_baseline())
        cases: tuple[tuple[str, str, set[str]], ...] = (
            (
                "deploy/hermes/config.yaml",
                hermes_config.render_yaml(opened),
                {"platforms.email.enabled", "gateway.email.enabled"},
            ),
            # Found by its name, anywhere: a configuration without the security keys.
            ("config.yaml", "model:\n  default: some-model\n", {"platforms.email.enabled"}),
            ("ops/config.yml", "model:\n  default: some-model\n", {"skills.disabled"}),
            # A root-level platform block under the name Hermes gives its configuration,
            # beside a conforming ``platforms.email.enabled: false``.
            (
                "deploy/hermes/root-block.yaml",
                conforming + "email:\n  enabled: true\n",
                {"email.enabled"},
            ),
            ("config.yaml", conforming + "discord:\n  enabled: true\n", {"discord.enabled"}),
            # Found by its key, under any name and in any directory.
            (
                "ops/assistant.yml",
                conforming + "gateway:\n  email:\n    enabled: true\n",
                {"gateway.email.enabled"},
            ),
            (
                "laptop/hermes-local.yaml",
                conforming.replace("    - no_mcp\n", "    - terminal\n    - no_mcp\n", 1),
                {"platform_toolsets.cli"},
            ),
            # Flow style is not the form the baseline writes: it is reported, not skipped.
            (
                "deploy/hermes/flow.yaml",
                "{platforms: {email: {enabled: true}}}\n",
                {"platforms.email.enabled"},
            ),
            ("ops/flow.yml", "{gateway: {email: {enabled: true}}}\n", {"platforms.email.enabled"}),
            ("deploy/hermes/broken.yaml", "platforms:\n\temail: {}\n", {"cannot be read"}),
            ("deploy/hermes/empty.yaml", "", {"cannot be read"}),
            # A platform block in flow style or under a quoted key, beside a conforming
            # ``platforms.email.enabled: false``: read as a block, not as text.
            (
                "deploy/hermes/config.yaml",
                conforming + "email: {enabled: true}\n",
                {"email.enabled"},
            ),
            ("config.yaml", conforming + "discord: {enabled: true}\n", {"discord.enabled"}),
            (
                "ops/assistant.yml",
                conforming + "gateway: {email: {enabled: true}}\n",
                {"gateway.email.enabled"},
            ),
            (
                "ops/assistant.yaml",
                conforming + "gateway:\n  email: {enabled: true}\n",
                {"gateway.email.enabled"},
            ),
            ("config.yml", conforming + "'email':\n  enabled: true\n", {"email.enabled"}),
            ("config.yml", conforming + '"email": {"enabled": true}\n', {"email.enabled"}),
            # The words YAML 1.1 reads as true, and a trailing comment.
            ("config.yaml", conforming + "email:\n  enabled: yes\n", {"email.enabled"}),
            ("config.yaml", conforming + "email: {enabled: On}  # mail\n", {"email.enabled"}),
            # What the reader does not read is refused, never read as text.
            (
                "deploy/hermes/anchor.yaml",
                conforming + "base: &on {enabled: true}\nemail: *on\n",
                {"cannot be read"},
            ),
            (
                "deploy/hermes/merge.yaml",
                conforming + "base: &on\n  enabled: true\nemail:\n  <<: *on\n",
                {"cannot be read"},
            ),
            (
                "deploy/hermes/tag.yaml",
                conforming + "email: !!map {enabled: true}\n",
                {"cannot be read"},
            ),
            (
                "deploy/hermes/several-lines.yaml",
                conforming + "email: {\n  enabled: true}\n",
                {"cannot be read"},
            ),
            (
                "deploy/hermes/documents.yaml",
                conforming + "---\nemail:\n  enabled: true\n",
                {"cannot be read"},
            ),
            # A leading byte order mark: Hermes drops it and reads the first key; here it
            # would hide that key, so the file is refused.
            (
                "deploy/hermes/config.yaml",
                BYTE_ORDER_MARK + "email:\n  enabled: true\n" + conforming,
                {"cannot be read"},
            ),
            ("config.yaml", BYTE_ORDER_MARK + conforming, {"cannot be read"}),
            # What the loader reads differently or fails on is refused, not read.
            ("config.yaml", conforming + "email:\n  enabled: y\n", {"cannot be read"}),
            ("config.yaml", conforming + "\x0cemail:\n  enabled: true\n", {"cannot be read"}),
            ("config.yaml", conforming.replace("\n", "\r\n"), {"cannot be read"}),
            ("config.yaml", conforming + "... email:\n", {"cannot be read"}),
            # A key spelled with an escape: found once the file is read, under any name.
            (
                "deploy/cloudrun/assistant.yaml",
                'model: x\n"\\u0067ateway":\n  "\\u0065mail":\n    enabled: true\n',
                {"gateway.email.enabled"},
            ),
            (
                "ops/escaped.yml",
                '{"plat\\u0066orms": {"email": {"enabled": true}}}\n',
                {"platforms.email.enabled"},
            ),
            # The same in a file that cannot be read: reported, not skipped.
            (
                "ops/escaped-anchor.yml",
                'base: &on {enabled: true}\n"\\x67ateway": {email: *on}\n',
                {"cannot be read"},
            ),
            (
                "ops/joined.yml",
                '"gate\\\n  way":\n  email:\n    enabled: true\n',
                {"cannot be read"},
            ),
        )
        for relative, text, expected in cases:
            with self.subTest(file=relative):
                offences = committed_config_offences({relative: text})
                self.assertTrue(offences)
                self.assertEqual({name for name, _ in offences}, {relative})
                self.assertLessEqual(expected, {key for _, key in offences})
                # A file is either read or refused as a whole.
                if "cannot be read" in expected:
                    self.assertEqual(offences, [(relative, "cannot be read")])
        # A conforming configuration with other keys beside the security keys passes, and a
        # YAML file that is no Hermes configuration is not judged.
        fine = {
            "deploy/hermes/config.yaml": conforming + "model:\n  default: some-model\n",
            "a3_assistant/plugin.yaml": "name: a3_assistant\nplatforms:\n  - linux\n",
            "skills/example/meta.yaml": "name: example\nversion: 1\n",
            # Read, and no key of a Hermes configuration at its root; and one that cannot
            # be read and holds no escape.
            "skills/example/nested.yaml": "name: example\nnotes: {gateways: 1, platform: x}\n",
            "skills/example/long.yaml": "description: |\n  Several lines\n  of text.\n",
            # The same configuration with a document start, a comment after a value, a
            # quoted key and a harmless block in flow style.
            "ops/config.yaml": "---\n"
            + conforming.replace("enabled: false\n", "enabled: false  # off\n")
            + "'model': {default: some-model, fallbacks: [a, b]}\n",
        }
        self.assertIn("enabled: false  # off\n", fine["ops/config.yaml"])
        self.assertEqual(committed_config_offences(fine), [])

    def test_the_walk_reads_shipped_directories_only(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a3-config-walk-") as folder:
            root = Path(folder)
            for relative in (
                "config.yaml",
                "deploy/hermes/config.yml",
                "tests/fixtures/config.yaml",
                "planning/evidence/config.yaml",
                ".venv/lib/config.yaml",
                ".hidden.yaml",
                "deploy/notes.txt",
            ):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("gateway:\n  email:\n    enabled: true\n", encoding="ascii")
            files = yaml_files(root)
            self.assertEqual(sorted(files), ["config.yaml", "deploy/hermes/config.yml"])
            self.assertEqual(
                sorted({name for name, _ in committed_config_offences(files)}), sorted(files)
            )


# What the reader reads: (text, value). Each value is what the loader of the pinned Hermes
# (``hermes_yaml.safe_load``, ruamel.yaml 0.18.16) returned for the same text, with its C
# parser and with its pure parser, when this table was last changed (compared outside the
# repository; the package is no dependency here).
YAML_READ: tuple[tuple[str, Any], ...] = (
    ("email: {enabled: true}", {"email": {"enabled": True}}),
    ("gateway:\n  email: {enabled: true}", {"gateway": {"email": {"enabled": True}}}),
    ("'email':\n  enabled: true", {"email": {"enabled": True}}),
    ('"email":\n  "enabled": true', {"email": {"enabled": True}}),
    ("{platforms: {email: {enabled: true}}}", {"platforms": {"email": {"enabled": True}}}),
    ("a: {\"x\":1, 'y': [2, {z: no}]}", {"a": {"x": 1, "y": [2, {"z": False}]}}),
    ("a: [x, [w, {z: 1}], 'q,r', \"s]t\"]", {"a": ["x", ["w", {"z": 1}], "q,r", "s]t"]}),
    ("a: {b: [1, 2], c: {d: e}, f}", {"a": {"b": [1, 2], "c": {"d": "e"}, "f": None}}),
    ("a: {x:y}", {"a": {"x:y": None}}),
    ("a: [ ]\nb: { }\nc: [x,]", {"a": [], "b": {}, "c": ["x"]}),
    (
        "a: yes\nb: No\nc: on\nd: OFF\ne: True\nf: FALSE",
        {"a": True, "b": False, "c": True, "d": False, "e": True, "f": False},
    ),
    (
        "a: ~\nb: null\nc:\nd: NULL\ne: nUll",
        {"a": None, "b": None, "c": None, "d": None, "e": "nUll"},
    ),
    ("a: ya\nb: nn\nc: tRue\nd: Yes!", {"a": "ya", "b": "nn", "c": "tRue", "d": "Yes!"}),
    (
        "a: 1\nb: -3\nc: +1\nd: 1.5\ne: -0.25\nf: 1.",
        {"a": 1, "b": -3, "c": 1, "d": 1.5, "e": -0.25, "f": 1.0},
    ),
    (
        "a: 0.1.0\nb: 0 8 * * *\nc: 1e\nd: 08x\ne: 127.0.0.1",
        {"a": "0.1.0", "b": "0 8 * * *", "c": "1e", "d": "08x", "e": "127.0.0.1"},
    ),
    (
        "a: b # c\nb: 'b # c'\nc: \"b # c\"\nd: b#c",
        {"a": "b", "b": "b # c", "c": "b # c", "d": "b#c"},
    ),
    ("a: [1, 2] # c\nb: {c: d} # e\nf: 1 # g # h", {"a": [1, 2], "b": {"c": "d"}, "f": 1}),
    ("#c\na: 1\n  # d\nb: 2", {"a": 1, "b": 2}),
    ("---\na: 1", {"a": 1}),
    ("---\n- true\n- False", [True, False]),
    ("---\ntrue", True),
    ("yes", True),
    ("- on\n- {a: No}", [True, {"a": False}]),
    ('a: "\\u0041\\n"\nb: {"c":1}', {"a": "A\n", "b": {"c": 1}}),
    (
        "a: 'it''s'\nb: \"x\\ty\"\nc: x:y\nd: a b",
        {"a": "it's", "b": "x\ty", "c": "x:y", "d": "a b"},
    ),
    ("a b: c d\n'on': push\na : b", {"a b": "c d", "on": "push", "a": "b"}),
    ("- a\n-\n  b: 1\n-\n- c: 2\n  d: [3]", ["a", {"b": 1}, None, {"c": 2, "d": [3]}]),
    ("a:\n  - b:\n      c: 1\n    d: 2", {"a": [{"b": {"c": 1}, "d": 2}]}),
    ("a:\nb: 1", {"a": None, "b": 1}),
    ("[a, b]", ["a", "b"]),
    ("plain", "plain"),
    ("  a: 1\n  b: 2", {"a": 1, "b": 2}),
    (
        "jobs:\n  - {id: a, deliver: [telegram, email]}",
        {"jobs": [{"id": "a", "deliver": ["telegram", "email"]}]},
    ),
)
# What the reader refuses. Each text is either valid YAML that the loader reads in a way
# this reader does not follow, or no valid YAML at all.
YAML_REFUSED: tuple[str, ...] = (
    "",
    # The one-letter booleans of the loader, as a value, in a flow collection and as a key.
    "a: y",
    "a: Y",
    "a: n",
    "a: N",
    "email: {enabled: y}",
    "a: [n]",
    "a: x\ny: 1",
    "{n: 1}",
    "- y",
    # Numbers the loader resolves and this reader does not: an exponent without a dot or
    # without a sign, the octal prefix, and a sign with an underscore, on which it fails.
    "a: 1e3",
    "a: 1E3",
    "a: 1.0e3",
    "a: 5.e3",
    "a: -1e-3",
    "a: 0o17",
    "a: 0b1",
    "a: +_",
    "a: 007",
    # A character that is not printable ASCII or a line feed. The loader drops a leading
    # byte order mark, fails on a control character, and its two parsers disagree on the
    # line ends outside ASCII.
    BYTE_ORDER_MARK + "email:\n  enabled: true\n",
    "a: 1" + BYTE_ORDER_MARK,
    "a: 1\x0cb: 2",
    "a: 1\x1cb: 2",
    "a: 1\x1db: 2",
    "a: 1\x1eb: 2",
    "a: b\x00",
    "a: b\x7f",
    "a: 1" + chr(0x85) + "b: 2",
    "a: 1" + chr(0x2028) + "b: 2",
    "a: caf" + chr(0xE9),
    "a: 1\rb: 2",
    "a: 1\r\nb: 2\r\n",
    # A document end marker followed by text; a boolean word of YAML 1.1 in a text with a
    # document start; a number with a leading zero.
    "... a",
    "... a: 1",
    "a: 1\n... b",
    "---\nyes",
    "---\n  off",
    "---\na: yes",
    "--- # c\n  a:\n    - {b: [On]}",
    "---\nyes: 1",
    "a: 08",
    "---\na: 08",
    "a: -09",
    # A flow key whose colon touches the closing bracket, and a surrogate escape.
    "a: {b:}",
    "a: {b:, c: 1}",
    'a: "\\ud83d\\ude00"',
    'a: "\\ud83d"',
    "# only a comment\n",
    "a: &x {enabled: true}\nb: *x",
    "base: &b\n  enabled: true\nemail:\n  <<: *b",
    "<<: {a: 1}",
    "a: {<<: {b: 1}}",
    "a: [*x]",
    "a: {b: &y 1}",
    "a: !!str 1",
    "a: [!t x]",
    "a: |\n  text\n",
    "a: >-\n  text\n",
    "---\na: 1\n---\nb: 2",
    "a: 1\n...\n",
    "%YAML 1.1\n---\na: 1",
    "? a\n: b",
    "a: [x, y,\n  z]",
    "a: {\n  b: c}",
    "a: b\n  c",
    "a:\n- x\n- y\n",
    "- a\n- - d\n",
    "a: 1\na: 2",
    "a: {b: c, b: d}",
    "a: [x: y]",
    "a: [,]",
    "a: [-1]",
    "a: {?x}",
    "a: b: c",
    "a: - b",
    "a: @x",
    "a: `x",
    "a: 'x' y",
    "a: 'x'#c",
    "a: 'x",
    'a: "x',
    'a: "\\x41"',
    "a: b - 'c # d'",
    "true: 1",
    "1: a",
    "null: x",
    "on: push",
    "a: 0x1f",
    "a: 010",
    "a: 1_000",
    "a: 1:30",
    "a: .5",
    "a: .inf",
    "a: 1.5e+3",
    "a: 2026-01-01",
    "a: =",
    "a:\n\tb: 1",
    "a: [b]]",
    "a: {b: ]}",
    "a:\n    b: 1\n  c: 2",
    "a: 1\n  b: 2",
)


class YamlReaderTests(unittest.TestCase):
    """The reader of this module reads a construct as the loader of Hermes does, or refuses
    the whole text. ``CommittedConfigTests`` relies on this: a platform block that is read
    as plain text would be skipped by the checker."""

    def test_what_is_read_is_read_as_the_loader_reads_it(self) -> None:
        for text, value in YAML_READ:
            with self.subTest(text=text):
                read = parse_yaml(text)
                self.assertEqual(read, value)
                # 1 and True, and 1 and 1.0, compare equal: the types must match as well.
                self.assertEqual(repr(read), repr(value))

    def test_every_other_construct_is_refused(self) -> None:
        for text in YAML_REFUSED:
            with self.subTest(text=text), self.assertRaises(UnreadableYaml):
                parse_yaml(text)

    def test_no_bracket_brace_or_indicator_is_left_in_a_value_that_was_read(self) -> None:
        """Whatever was read as text is a plain or quoted scalar: never the unread source
        of a mapping, a list, an alias or a tag."""

        def texts(node: Any) -> list[str]:
            if isinstance(node, Mapping):
                return [text for pair in node.items() for item in pair for text in texts(item)]
            if isinstance(node, list):
                return [text for item in node for text in texts(item)]
            return [node] if isinstance(node, str) else []

        quoted = {"q,r", "s]t", "b # c"}
        for text, _ in YAML_READ:
            with self.subTest(text=text):
                for word in texts(parse_yaml(text)):
                    if word in quoted:
                        continue
                    self.assertFalse(word.startswith(tuple("{[&*!|>'\"")), word)
                    self.assertIsNone(re.search(r":\s|\s#", word), word)

    def test_a_refusal_never_echoes_more_than_a_short_piece_of_the_text(self) -> None:
        long = "a: &anchor " + "x" * 500
        with self.assertRaises(UnreadableYaml) as caught:
            parse_yaml(long)
        self.assertLess(len(str(caught.exception)), 120)


class MutationTests(unittest.TestCase):
    def test_table_has_at_least_twenty_distinct_mutations(self) -> None:
        self.assertGreaterEqual(len(MUTATIONS), 20)
        self.assertEqual(len({label for label, _, _ in MUTATIONS}), len(MUTATIONS))

    def test_each_single_mutation_yields_a_finding_naming_the_key(self) -> None:
        """T-SEC-07, T-SEC-17: one change away from the baseline is always reported."""
        for label, mutate, key in MUTATIONS:
            with self.subTest(mutation=label):
                config = hermes_config.security_baseline()
                mutate(config)
                findings = isolation.check_config(config)
                self.assertIn(key, keys_of(findings))
                for finding in findings:
                    self.assertTrue(finding.problem)
                    self.assertTrue(finding.problem.isascii())

    def test_each_mutation_fails_the_report(self) -> None:
        for label, mutate, key in MUTATIONS:
            with self.subTest(mutation=label):
                config = hermes_config.security_baseline()
                mutate(config)
                report = isolation.isolation_report(config, {})
                self.assertIs(report["ok"], False)
                self.assertIn(key, {item["key"] for item in report["findings"]})

    def test_unknown_hermes_prefixed_names_are_reported_as_forbidden_bundles(self) -> None:
        """T-SEC-07: a ``hermes-<anything>`` name is refused as a bundle, by the prefix."""
        for name in UNKNOWN_BUNDLES:
            self.assertNotIn(name, hermes_config.FORBIDDEN_TOOLSETS)
            self.assertNotIn(name, PINNED_TOOLSETS)
            for platform in (*hermes_config.PLATFORMS, "discord"):
                with self.subTest(name=name, platform=platform):
                    config = hermes_config.security_baseline()
                    config["platform_toolsets"].setdefault(platform, ["no_mcp"]).append(name)
                    key = f"platform_toolsets.{platform}"
                    problems = [
                        finding.problem
                        for finding in isolation.check_config(config)
                        if finding.key == key
                    ]
                    self.assertEqual(problems, [f"lists the forbidden toolset {name}"])

    def test_a_missing_row_counts_as_all_four_dangerous_toolsets(self) -> None:
        """T-SEC-07: a missing row falls back to the full bundle."""
        config = hermes_config.security_baseline()
        del config["platform_toolsets"]["telegram"]
        del config["agent"]["disabled_toolsets"]
        self.assertEqual(
            isolation.dangerous_toolsets_present(config, "telegram"),
            ("terminal", "code_execution", "file", "browser"),
        )
        self.assertEqual(isolation.dangerous_toolsets_present(config, "cron"), ())

    def test_composite_names_count_their_members(self) -> None:
        cases: tuple[tuple[str, tuple[str, ...]], ...] = (
            ("debugging", ("terminal", "file")),
            ("coding", ("terminal", "code_execution", "file", "browser")),
            ("hermes-cron", ("terminal", "code_execution", "file", "browser")),
            ("hermes", ("terminal", "code_execution", "file", "browser")),
            ("terminal_tools", ("terminal",)),
            ("hermes-webhook", ()),
            (UNKNOWN_BUNDLES[0], ("terminal", "code_execution", "file", "browser")),
            ("browser", ("browser",)),
        )
        for name, expected in cases:
            with self.subTest(name=name):
                config: Config = {"platform_toolsets": {"cron": [name]}}
                self.assertEqual(isolation.dangerous_toolsets_present(config, "cron"), expected)
        config = {
            "platform_toolsets": {"cron": ["terminal", "file"]},
            "agent": {"disabled_toolsets": ["terminal"]},
        }
        self.assertEqual(isolation.dangerous_toolsets_present(config, "cron"), ("file",))

    def test_harmless_additions_are_not_findings(self) -> None:
        config = hermes_config.security_baseline()
        config["model"] = {"default": "some-model"}
        config["agent"]["disabled_toolsets"].extend(["tts", "kanban"])
        config["plugins"]["disabled"] = ["unrelated"]
        config["platforms"]["telegram"] = {"enabled": True}
        config["platforms"]["Telegram"] = {"enabled": True}
        config["platforms"]["discord"] = {"enabled": False}
        config["command_allowlist"] = []
        config["mcp_servers"] = {}
        config["cron"]["allow_agent_scheduling"] = False
        config["platform_toolsets"]["cli"].remove("clarify")
        config["skills"]["disabled"].append("another-skill")
        config["gateway"] = {
            "email": {"enabled": False},
            "Email": {"enabled": False},
            "email-platform": {},
            # Blocks of the gateway section that are not platforms, and one that is.
            "streaming": {"enabled": True},
            "idle_timeout": 30,
            "api_server": {"enabled": True, "port": 8642},
            "discord": {"enabled": False},
            "relay_url": "",
            "platforms": {"email": {"enabled": False}, "telegram": {"enabled": True}},
        }
        self.assertEqual(isolation.check_config(config), ())

    def test_unusable_configurations_are_findings_not_errors(self) -> None:
        unusable: tuple[Any, ...] = (None, [], "text", 3)
        for bad in unusable:
            with self.subTest(config=repr(bad)):
                findings = isolation.check_config(bad)
                self.assertEqual(keys_of(findings), {"config"})
        self.assertGreater(len(isolation.check_config({})), 15)
        nested: Config = {key: "not a mapping" for key in hermes_config.security_baseline()}
        self.assertGreater(len(isolation.check_config(nested)), 15)

    def test_problem_text_never_echoes_a_raw_configuration_value(self) -> None:
        marker = "value with spaces; " + "x" * 80
        config = hermes_config.security_baseline()
        config["platform_toolsets"]["cli"].append(marker)
        config["platform_toolsets"][marker] = "bad"
        config["approvals"]["mode"] = marker
        config["platforms"][marker] = {"enabled": True}
        text = json.dumps(isolation.isolation_report(config, {}))
        self.assertNotIn(marker, text)
        self.assertNotIn("x" * 60, text)


class CronJobTests(unittest.TestCase):
    def test_jobs_without_a_list_or_with_an_approved_list_pass(self) -> None:
        """T-SEC-07: a per-job list skips the cron row, so it gets the same test."""
        jobs: list[Mapping[str, Any]] = [
            {"id": "briefing"},
            {"id": "recap", "enabled_toolsets": None},
            {"id": "silent", "enabled_toolsets": []},
            {"id": "alerts", "enabled_toolsets": ["a3_assistant", "memory", "no_mcp"]},
        ]
        self.assertEqual(isolation.check_cron_jobs(jobs), ())
        self.assertEqual(isolation.check_cron_jobs([]), ())

    def test_per_job_lists_are_checked(self) -> None:
        cases: tuple[tuple[Any, str], ...] = (
            (["terminal", "no_mcp"], "forbidden toolset terminal"),
            (["code_execution", "no_mcp"], "forbidden toolset code_execution"),
            (["file", "no_mcp"], "forbidden toolset file"),
            (["browser", "no_mcp"], "forbidden toolset browser"),
            (["web", "no_mcp"], "forbidden toolset web"),
            (["hermes-cron", "no_mcp"], "forbidden toolset hermes-cron"),
            ([UNKNOWN_BUNDLES[0], "no_mcp"], f"forbidden toolset {UNKNOWN_BUNDLES[0]}"),
            ([UNKNOWN_BUNDLES[1], "no_mcp"], f"forbidden toolset {UNKNOWN_BUNDLES[1]}"),
            (["clarify", "no_mcp"], "not approved"),
            (["cronjob", "no_mcp"], "not approved"),
            (["a3_assistant"], "no_mcp"),
            ("terminal", "not a list"),
            ([3, "no_mcp"], "not a toolset name"),
        )
        for toolsets, expected in cases:
            with self.subTest(toolsets=toolsets):
                findings = isolation.check_cron_jobs([{"id": "job1", "enabled_toolsets": toolsets}])
                self.assertEqual(keys_of(findings), {"cron.jobs[job1].enabled_toolsets"})
                self.assertTrue(any(expected in finding.problem for finding in findings))

    def test_a_job_that_runs_a_script_is_reported(self) -> None:
        """T-SEC-18: a script runs outside every toolset row; none is approved."""
        self.assertEqual(hermes_config.APPROVED_CRON_SCRIPTS, ())
        script = "notify-" + "by-mail.py"
        cases: tuple[tuple[dict[str, Any], set[str]], ...] = (
            ({"script": script}, {"script"}),
            ({"script": script, "no_agent": True}, {"script", "no_agent"}),
            ({"no_agent": True}, {"no_agent"}),
            ({"no_agent": "yes"}, {"no_agent"}),
            ({"no_agent": 1}, {"no_agent"}),
            ({"monitor_script": script}, {"monitor_script"}),
            ({"script": 7}, {"script"}),
            ({"script": ["a.py"]}, {"script"}),
            ({"script": None, "monitor_script": "", "no_agent": False}, set()),
            ({"script": "", "no_agent": None}, set()),
            ({"prompt": "Morning briefing", "deliver": "telegram"}, set()),
        )
        for fields, expected in cases:
            with self.subTest(fields=sorted(fields)):
                findings = isolation.check_cron_jobs([{"id": "job1", **fields}])
                self.assertEqual(
                    keys_of(findings), {f"cron.jobs[job1].{name}" for name in expected}
                )
                for finding in findings:
                    self.assertNotIn(script, finding.problem)
                    self.assertNotIn(script, finding.key)
        report = isolation.isolation_report(
            hermes_config.security_baseline(), {}, [{"id": "job1", "script": script}]
        )
        self.assertIs(report["ok"], False)
        self.assertNotIn(script, json.dumps(report))

    def test_job_labels_are_safe_and_fall_back_to_the_index(self) -> None:
        jobs: list[Any] = [
            {"enabled_toolsets": ["terminal"]},
            {"name": "bad name\n" + "y" * 90, "enabled_toolsets": ["terminal"]},
            "not a job",
        ]
        findings = isolation.check_cron_jobs(jobs)
        keys = keys_of(findings)
        self.assertIn("cron.jobs[0].enabled_toolsets", keys)
        self.assertIn("cron.jobs[2]", keys)
        for key in keys:
            self.assertNotIn("\n", key)
            self.assertLess(len(key), 90)

    def test_report_includes_job_findings(self) -> None:
        report = isolation.isolation_report(
            hermes_config.security_baseline(), {}, [{"id": "j", "enabled_toolsets": ["file"]}]
        )
        self.assertIs(report["ok"], False)
        self.assertEqual(
            {item["key"] for item in report["findings"]}, {"cron.jobs[j].enabled_toolsets"}
        )


class EnvironmentTests(unittest.TestCase):
    def test_clean_environment_has_no_findings(self) -> None:
        self.assertEqual(isolation.check_environment({}), ())
        self.assertEqual(
            isolation.check_environment(
                {"PATH": "/usr/bin", "A3_TIMEZONE": "UTC", "EMAIL_ADDRESS": ""}
            ),
            (),
        )

    def test_each_weakening_variable_is_a_finding(self) -> None:
        """T-SEC-07: yolo mode and the Hermes email platform are reported by variable name."""
        for name in (
            "HERMES_YOLO_MODE",
            "EMAIL_ADDRESS",
            "EMAIL_PASSWORD",
            "EMAIL_IMAP_HOST",
            "EMAIL_SMTP_HOST",
            "EMAIL_HOME_ADDRESS",
        ):
            with self.subTest(name=name):
                findings = isolation.check_environment({name: "1"})
                self.assertEqual(keys_of(findings), {name})
        self.assertEqual(
            keys_of(isolation.check_environment({"HERMES_YOLO_MODE": "false"})),
            {"HERMES_YOLO_MODE"},
        )

    def test_every_relay_variable_is_a_finding(self) -> None:
        """T-SEC-18: a relay fronts other platforms and skips their enabled flag."""
        self.assertEqual(hermes_config.RELAY_ENV_PREFIX, "GATEWAY_RELAY_")
        secret = "sentinel-" + "relay-" + "value-51c0"
        for suffix in ("URL", "PLATFORMS", "BOT_IDS", "SECRET", "ID", "ALLOW_DIRECT_PLATFORMS"):
            name = hermes_config.RELAY_ENV_PREFIX + suffix
            with self.subTest(name=name):
                findings = isolation.check_environment({name: secret})
                self.assertEqual(keys_of(findings), {name})
                self.assertNotIn(secret, json.dumps([finding.problem for finding in findings]))
        both = {"GATEWAY_RELAY_PLATFORMS": "email", "GATEWAY_RELAY_URL": secret}
        self.assertEqual(
            [finding.key for finding in isolation.check_environment(both)],
            ["GATEWAY_RELAY_PLATFORMS", "GATEWAY_RELAY_URL"],
        )
        # An empty value is not set, and a name that only resembles the prefix is not one.
        harmless = {"GATEWAY_RELAY_URL": " ", "GATEWAY_RELAYS": "x", "A3_GATEWAY_RELAY_URL": "x"}
        self.assertEqual(isolation.check_environment(harmless), ())
        # A name is printed as a safe label.
        odd = "GATEWAY_RELAY_" + "x y\n" + "z" * 80
        (finding,) = isolation.check_environment({odd: "1"})
        self.assertNotIn("\n", finding.key)
        self.assertLess(len(finding.key), 60)

    def test_token_in_the_agent_process_while_a_broker_is_configured(self) -> None:
        token = "sentinel-" + "access-" + "value-0001"
        both = {"A3_GOOGLE_ACCESS_TOKEN": token, "A3_BROKER_URL": "http://127.0.0.1:8765"}
        self.assertEqual(keys_of(isolation.check_environment(both)), {"A3_GOOGLE_ACCESS_TOKEN"})
        self.assertEqual(isolation.check_environment({"A3_GOOGLE_ACCESS_TOKEN": token}), ())
        self.assertEqual(isolation.check_environment({"A3_BROKER_URL": both["A3_BROKER_URL"]}), ())
        self.assertEqual(isolation.google_mode(both), "broker")
        self.assertEqual(
            isolation.google_mode({"A3_GOOGLE_ACCESS_TOKEN": token}), "direct_env_token"
        )
        self.assertEqual(isolation.google_mode({}), "not_configured")

    def test_unusable_environment_is_a_finding_not_an_error(self) -> None:
        findings = isolation.check_environment(None)  # type: ignore[arg-type]
        self.assertEqual(keys_of(findings), {"environment"})


# The three surfaces the M4 clause of T-SEC-18 names.
SEND_SURFACES: tuple[str, ...] = ("api_server", "telegram", "cron")

# A synthetic recipient, written in two halves so that no address-shaped literal is here.
MAIL_TARGET = "someone" + "@example.org"

# Deliver values a cron job may carry, and values the checker must refuse with the text
# the finding must hold.
ALLOWED_DELIVER: tuple[Any, ...] = (
    None,
    "",
    "local",
    "origin",
    "telegram",
    "telegram:-1001234567890",
    "telegram:-1001234567890:17",
    "telegram, local",
    "origin,telegram",
    ["telegram"],
    ["telegram", "local"],
    ("origin",),
    [],
)
REFUSED_DELIVER: tuple[tuple[Any, str], ...] = (
    ("email", "by mail"),
    ("email:" + MAIL_TARGET, "by mail"),
    ("telegram,email", "by mail"),
    (["telegram", "email:" + MAIL_TARGET], "by mail"),
    # Hermes joins a list with commas and splits it again (cron/scheduler_delivery.py:795-803),
    # so a comma inside one list item hides nothing.
    (["telegram:1,email:" + MAIL_TARGET], "by mail"),
    ("telegram:1,email:" + MAIL_TARGET, "by mail"),
    (["telegram:1, email"], "by mail"),
    # A name that only starts like an allowed platform is another platform.
    ("telegramx", "delivery target telegramx"),
    ("telegram-x:1", "delivery target telegram-x"),
    ("telegram_bot", "delivery target telegram_bot"),
    ("origins", "delivery target origins"),
    ("localhost", "delivery target localhost"),
    ("room:abc", "delivery target room"),
    ("all", "delivery target all"),
    ("sms", "delivery target sms"),
    ("sms:home", "delivery target sms"),
    ("webhook", "delivery target webhook"),
    ("discord:general", "delivery target discord"),
    ("bot-chat", "delivery target bot-chat"),
    ("bot-chat:other", "delivery target bot-chat"),
    ("Telegram", "not approved"),
    ("EMAIL", "not approved"),
    ("Local", "not approved"),
    (MAIL_TARGET, "not approved"),
    (7, "not a delivery target"),
    (True, "not a delivery target"),
    ({"platform": "email"}, "not a delivery target"),
    (["telegram", 7], "not a delivery target"),
)


class MailSendPathTests(unittest.TestCase):
    """T-SEC-18, M4 clause, Hermes side: no built-in mail path next to the gated tool.

    One test per path that was found by reading the pinned Hermes source
    (``hermes_config`` lists them with file and line; the list is what was found, not a
    proof of completeness). "Off" means the baseline writes the closing value and the
    checker reports any other value; "absent" means the pinned extract has no such tool.
    """

    def assert_finding(self, findings: tuple[isolation.Finding, ...], key: str, text: str) -> None:
        problems = [finding.problem for finding in findings if finding.key == key]
        self.assertTrue(any(text in problem for problem in problems), (key, text, findings))

    def test_path_1_the_email_platform_is_off_and_every_way_to_switch_it_on_is_a_finding(
        self,
    ) -> None:
        baseline = hermes_config.security_baseline()
        self.assertIs(baseline["platforms"]["email"]["enabled"], False)
        self.assertNotIn("gateway", baseline)
        self.assertIn(
            "platforms:\n  email:\n    enabled: false\n", BASELINE_FILE.read_text("ascii")
        )
        opened: tuple[tuple[Mutation, str], ...] = (
            (put("platforms", "email", "enabled", True), "platforms.email.enabled"),
            (put("platforms", "email", "enabled", "false"), "platforms.email.enabled"),
            (put("platforms", "email", {}), "platforms.email.enabled"),
            (drop("platforms", "email"), "platforms.email.enabled"),
            (put("gateway", "email", "enabled", True), "gateway.email.enabled"),
            (put("gateway", "email", "enabled", None), "gateway.email.enabled"),
            (
                put("gateway", "platforms", "email", "enabled", True),
                "gateway.platforms.email.enabled",
            ),
        )
        for mutate, key in opened:
            with self.subTest(key=key):
                config = hermes_config.security_baseline()
                mutate(config)
                self.assertIn(key, keys_of(isolation.check_config(config)))
        # The shorthand is merged last in the pinned source, so the explicit top-level
        # ``false`` does not make an enabling shorthand block harmless.
        config = hermes_config.security_baseline()
        config["gateway"] = {"email": {"enabled": True}}
        self.assertIs(config["platforms"]["email"]["enabled"], False)
        self.assertEqual(keys_of(isolation.check_config(config)), {"gateway.email.enabled"})
        # The fourth place: a block at the root of the file under the platform's own name.
        # Hermes writes its ``enabled`` key after the three merged places, so the explicit
        # ``platforms.email.enabled: false`` of the baseline does not make it harmless.
        fragments = pinned_fragments()
        for fragment in (
            "section = yaml_cfg.get(name)",
            'enabled_was_explicit = cfg_toplevel and "enabled" in platform_cfg',
            'plat_data["enabled"] = platform_cfg["enabled"]',
            'parents = (yaml_cfg, yaml_cfg.get("platforms"), gateway, gateway.get("platforms"))',
        ):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, fragments)
        for value in (True, None, "false", "true", 1):
            with self.subTest(root_enabled=repr(value)):
                config = hermes_config.security_baseline()
                config["email"] = {"enabled": value}
                self.assertIs(config["platforms"]["email"]["enabled"], False)
                findings = isolation.check_config(config)
                self.assertEqual(keys_of(findings), {"email.enabled"})
                self.assertEqual(len(findings), 1)
                self.assertIn("email platform", findings[0].problem)
                report = isolation.isolation_report(config, {})
                self.assertIs(report["ok"], False)
        # With the adapter keys the one-shot sender reads, the finding is the same and no
        # value is repeated.
        config = hermes_config.security_baseline()
        config["email"] = {"enabled": True, "address": MAIL_TARGET, "smtp_host": "mail.example.org"}
        report = isolation.isolation_report(config, {})
        self.assertEqual([item["key"] for item in report["findings"]], ["email.enabled"])
        self.assertNotIn("example.org", json.dumps(report))
        # A block that says nothing about ``enabled``, or says false, opens nothing.
        for block in ({}, {"enabled": False}, {"poll_interval": 60}):
            with self.subTest(block=block):
                config = hermes_config.security_baseline()
                config["gateway"] = {"email": dict(block), "platforms": {"email": dict(block)}}
                config["email"] = dict(block)
                self.assertEqual(isolation.check_config(config), ())
        # At the root only a mapping under a platform name is a platform block: the other
        # root keys of a configuration, and a platform name that holds no mapping, are not.
        for key, held in (
            ("model", {"enabled": True}),
            ("streaming", {"enabled": True}),
            ("display", {"enabled": True}),
            ("email", True),
            ("email", "enabled"),
            ("email", ["enabled"]),
            ("local", {"enabled": True}),
            ("telegram", {"enabled": True}),
            ("api_server", {"enabled": True}),
            ("discord", {"require_mention": True}),
            ("discord", {"enabled": False}),
        ):
            with self.subTest(root_key=key, value=repr(held)):
                config = hermes_config.security_baseline()
                config[key] = held
                self.assertEqual(isolation.check_config(config), ())
        # No key of the baseline is itself a platform name, so the baseline cannot trip
        # the root-level rule.
        self.assertEqual(
            {hermes_config.platform_name(key) for key in hermes_config.security_baseline()}
            & hermes_config.HERMES_PLATFORM_NAMES,
            set(),
        )
        # Hermes trims and lower-cases the key of a platform block and accepts the manifest
        # name of the bundled plugin, so each spelling is the email platform, in each place.
        self.assertEqual(hermes_config.platform_name(" Email "), "email")
        self.assertEqual(hermes_config.platform_name("email-platform"), "email")
        self.assertEqual(hermes_config.platform_name("EMAIL-PLATFORM"), "email")
        self.assertEqual(hermes_config.platform_name("streaming-platform"), "streaming-platform")
        self.assertEqual(hermes_config.platform_name(7), "")
        for spelling in ("Email", "EMAIL", " email", "email ", "email-platform", "Email-Platform"):
            for section in (("platforms",), ("gateway", "platforms"), ("gateway",), ()):
                with self.subTest(spelling=spelling, section=section):
                    config = hermes_config.security_baseline()
                    put(*section, spelling, {"enabled": True})(config)
                    findings = isolation.check_config(config)
                    self.assertEqual(len(findings), 1)
                    self.assertIn("email platform", findings[0].problem)
                    self.assertTrue(findings[0].key.startswith(".".join((*section, ""))))
                    self.assertTrue(findings[0].key.endswith(".enabled"))
                    config = hermes_config.security_baseline()
                    put(*section, spelling, {"enabled": False})(config)
                    self.assertEqual(isolation.check_config(config), ())
        # The variables of the platform are findings in the process environment.
        self.assertEqual(
            hermes_config.EMAIL_PLATFORM_ENV,
            (
                "EMAIL_ADDRESS",
                "EMAIL_PASSWORD",
                "EMAIL_IMAP_HOST",
                "EMAIL_SMTP_HOST",
                "EMAIL_HOME_ADDRESS",
            ),
        )
        for name in hermes_config.EMAIL_PLATFORM_ENV:
            with self.subTest(variable=name):
                findings = isolation.check_environment({name: "x"})
                self.assert_finding(findings, name, "email platform")
        # The email bundle is no toolset of any surface.
        for platform in SEND_SURFACES:
            with self.subTest(platform=platform):
                self.assertNotIn("hermes-email", baseline["platform_toolsets"][platform])
                config = hermes_config.security_baseline()
                config["platform_toolsets"][platform].append("hermes-email")
                self.assert_finding(
                    isolation.check_config(config),
                    f"platform_toolsets.{platform}",
                    "forbidden toolset hermes-email",
                )

    def test_path_2_and_7_a_cron_job_delivers_to_telegram_or_nowhere(self) -> None:
        self.assertEqual(hermes_config.ALLOWED_DELIVER_WORDS, ("local", "origin"))
        self.assertEqual(hermes_config.ALLOWED_DELIVER_PLATFORMS, ("telegram",))
        for field in ("deliver", "failure_deliver"):
            for value in ALLOWED_DELIVER:
                with self.subTest(field=field, allowed=repr(value)):
                    self.assertEqual(isolation.check_cron_jobs([{"id": "job1", field: value}]), ())
            for value, expected in REFUSED_DELIVER:
                with self.subTest(field=field, refused=repr(value)):
                    findings = isolation.check_cron_jobs([{"id": "job1", field: value}])
                    self.assertEqual(keys_of(findings), {f"cron.jobs[job1].{field}"})
                    self.assert_finding(findings, f"cron.jobs[job1].{field}", expected)
        # Both fields of one job are judged, each under its own key.
        findings = isolation.check_cron_jobs(
            [{"id": "job1", "deliver": "telegram", "failure_deliver": "email"}]
        )
        self.assertEqual(keys_of(findings), {"cron.jobs[job1].failure_deliver"})
        # One finding per refused target, and an allowed target beside it changes nothing.
        findings = isolation.check_cron_jobs([{"id": "job1", "deliver": "email,telegram,sms,all"}])
        self.assertEqual(len(findings), 3)

    def test_path_2_the_enabled_flag_is_not_the_only_barrier_for_a_mail_target(self) -> None:
        """Delivery refuses a platform that is not enabled, except through a shared adapter
        or a relay. Each of the other barriers is therefore a finding of its own."""
        fragments = pinned_fragments()
        for fragment in (
            "return None, f\"platform '{platform_name}' not configured/enabled\"",
            "neither its absence nor ``enabled: false`` may veto the shared transport",
            "pconfig = PlatformConfig(enabled=True)",
            'os.environ.get("GATEWAY_RELAY_PLATFORMS", "")',
            'return _env_or_cfg_url("GATEWAY_RELAY_URL", "relay_url")',
        ):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, fragments)
        # The target itself, whatever the platform flag says.
        findings = isolation.check_cron_jobs([{"id": "job1", "deliver": "email"}])
        self.assert_finding(findings, "cron.jobs[job1].deliver", "by mail")
        # The relay: its variables, its address and its platform block.
        baseline = hermes_config.security_baseline()
        self.assertNotIn("gateway", baseline)
        for name in ("GATEWAY_RELAY_PLATFORMS", "GATEWAY_RELAY_BOT_IDS", "GATEWAY_RELAY_URL"):
            with self.subTest(variable=name):
                self.assert_finding(isolation.check_environment({name: "email"}), name, "relay")
        for mutate, key in (
            (put("gateway", "relay_url", "wss://relay.example.org"), "gateway.relay_url"),
            (put("platforms", "relay", {"enabled": True}), "platforms.relay.enabled"),
            (put("gateway", "relay", {"enabled": True}), "gateway.relay.enabled"),
            (put("relay", {"enabled": True}), "relay.enabled"),
            (
                put("gateway", "platforms", "relay", {"enabled": True}),
                "gateway.platforms.relay.enabled",
            ),
        ):
            with self.subTest(key=key):
                config = hermes_config.security_baseline()
                mutate(config)
                self.assertEqual(keys_of(isolation.check_config(config)), {key})
        for harmless in (None, ""):
            with self.subTest(relay_url=harmless):
                config = hermes_config.security_baseline()
                config["gateway"] = {"relay_url": harmless}
                self.assertEqual(isolation.check_config(config), ())

    def test_path_7_origin_delivery_must_go_back_to_a_surface_of_the_deployment(self) -> None:
        for platform in hermes_config.PLATFORMS:
            with self.subTest(origin=platform):
                job = {"id": "job1", "deliver": "origin", "origin": {"platform": platform}}
                self.assertEqual(isolation.check_cron_jobs([job]), ())
        for platform in ("email", "sms", "discord", "webhook", "Email"):
            with self.subTest(origin=platform):
                origin = {"platform": platform, "chat_id": MAIL_TARGET}
                job = {"id": "job1", "deliver": "telegram,origin", "origin": origin}
                findings = isolation.check_cron_jobs([job])
                self.assertEqual(keys_of(findings), {"cron.jobs[job1].origin"})
                # The origin is not used when no lane names it.
                job = {"id": "job1", "deliver": "telegram", "origin": origin}
                self.assertEqual(isolation.check_cron_jobs([job]), ())
        # The failure lane counts as well, and an origin that is not a mapping is no origin.
        job = {"id": "job1", "failure_deliver": "origin", "origin": {"platform": "email"}}
        self.assertEqual(keys_of(isolation.check_cron_jobs([job])), {"cron.jobs[job1].origin"})
        odd_origins: tuple[Any, ...] = ("email", None, 7, {"platform": 7}, {"platform": ""}, {})
        for odd in odd_origins:
            with self.subTest(origin=repr(odd)):
                self.assertEqual(
                    isolation.check_cron_jobs([{"id": "job1", "deliver": "origin", "origin": odd}]),
                    (),
                )

    def test_path_7_a_delivery_finding_never_repeats_an_address_or_a_chat_id(self) -> None:
        chat = "-100" + "9988776655"
        jobs: list[Mapping[str, Any]] = [
            {"id": "a", "deliver": "email:" + MAIL_TARGET},
            {"id": "b", "deliver": MAIL_TARGET},
            {"id": "c", "deliver": "sms:" + chat},
            {"id": "d", "deliver": "x" * 90 + ":" + chat},
            {
                "id": "e",
                "deliver": "origin",
                "origin": {"platform": "email", "chat_id": MAIL_TARGET},
            },
            {"id": "f", "failure_deliver": [MAIL_TARGET, chat]},
        ]
        report = isolation.isolation_report(hermes_config.security_baseline(), {}, jobs)
        self.assertIs(report["ok"], False)
        self.assertEqual(
            {item["key"] for item in report["findings"]},
            {
                "cron.jobs[a].deliver",
                "cron.jobs[b].deliver",
                "cron.jobs[c].deliver",
                "cron.jobs[d].deliver",
                "cron.jobs[e].origin",
                "cron.jobs[f].failure_deliver",
            },
        )
        text = json.dumps(report)
        for private in (MAIL_TARGET, "example.org", "someone", chat, "x" * 40):
            self.assertNotIn(private, text)

    def test_path_3_hermes_has_no_send_tool_for_the_model_at_the_pinned_tag(self) -> None:
        """Absent, not switched off: nothing in the extract of the pinned source is a tool
        that sends a message or a mail, so there is no name for a row or the hook to refuse."""
        send_word = re.compile(r"send|mail|smtp|deliver|reply|forward", re.I)
        registered = [tool for tool, _, _ in PINNED_REGISTRATIONS]
        members = [tool for _, tools in PINNED_TOOLSET_TOOLS for tool in tools]
        for name in (*PINNED_CORE_TOOLS, *registered, *members):
            with self.subTest(tool=name):
                self.assertIsNone(send_word.search(name))
        fragments = pinned_fragments()
        self.assertIn("there is deliberately no agent-callable send_message tool", fragments)
        self.assertIn(
            "``send_message`` is intentionally NOT registered as an agent-callable model tool",
            fragments,
        )
        # The only toolset names of the pinned source that say mail are the email bundle and
        # the gateway union that includes it, and both are forbidden on every row.
        mail_toolsets = [name for name in PINNED_TOOLSETS if send_word.search(name)]
        self.assertEqual(mail_toolsets, ["hermes-email"])
        for name in ("hermes-email", "hermes-gateway"):
            self.assertIn(name, hermes_config.FORBIDDEN_TOOLSETS)
        # The Yuanbao toolset has a direct-message tool (a chat message, not mail). It is
        # not approved either: a row is an allowlist.
        self.assertIn("yuanbao", PINNED_TOOLSETS)
        for platform in SEND_SURFACES:
            with self.subTest(platform=platform):
                config = hermes_config.security_baseline()
                config["platform_toolsets"][platform].append("yuanbao")
                self.assert_finding(
                    isolation.check_config(config), f"platform_toolsets.{platform}", "not approved"
                )

    def test_path_4_connectors_are_off_on_every_surface(self) -> None:
        baseline = hermes_config.security_baseline()
        self.assertIs(baseline["tools"]["connectors"]["enabled"], False)
        self.assertIn("connections", baseline["agent"]["disabled_toolsets"])
        self.assertIn("manage_connections", hermes_config.FORBIDDEN_TOOLS)
        self.assertIn(
            ("manage_connections", "connections", "tools/connectors/tool.py"), PINNED_REGISTRATIONS
        )
        for platform in SEND_SURFACES:
            with self.subTest(platform=platform):
                self.assertNotIn("connections", baseline["platform_toolsets"][platform])
                config = hermes_config.security_baseline()
                config["platform_toolsets"][platform].append("connections")
                self.assert_finding(
                    isolation.check_config(config),
                    f"platform_toolsets.{platform}",
                    "forbidden toolset connections",
                )
        for mutate, key in (
            (put("tools", "connectors", "enabled", True), "tools.connectors.enabled"),
            (drop("tools", "connectors"), "tools.connectors.enabled"),
            (remove("connections", "agent", "disabled_toolsets"), "agent.disabled_toolsets"),
        ):
            with self.subTest(key=key):
                config = hermes_config.security_baseline()
                mutate(config)
                self.assertEqual(keys_of(isolation.check_config(config)), {key})
        findings = isolation.check_cron_jobs(
            [{"id": "job1", "enabled_toolsets": ["connections", "no_mcp"]}]
        )
        self.assert_finding(
            findings, "cron.jobs[job1].enabled_toolsets", "forbidden toolset connections"
        )

    def test_path_5_the_bundled_mail_skills_are_disabled_and_cannot_run(self) -> None:
        baseline = hermes_config.security_baseline()
        self.assertEqual(hermes_config.MAIL_SKILLS, ("himalaya", "google-workspace"))
        # The third skill of the bundled email category runs no command, but tells the
        # model to send after an approval given in the chat. Disabled as well.
        self.assertEqual(hermes_config.MAIL_POLICY_SKILLS, ("email-inbox-triage",))
        # Two more are in the optional catalogue of the pinned source: not installed by
        # default, disabled all the same.
        self.assertEqual(hermes_config.OPTIONAL_MAIL_SKILLS, ("agentmail", "unbroker"))
        self.assertEqual(
            hermes_config.DISABLED_SKILLS,
            hermes_config.MAIL_SKILLS
            + hermes_config.MAIL_POLICY_SKILLS
            + hermes_config.OPTIONAL_MAIL_SKILLS,
        )
        self.assertEqual(len(set(hermes_config.DISABLED_SKILLS)), 5)
        self.assertEqual(baseline["skills"]["disabled"], list(hermes_config.DISABLED_SKILLS))
        self.assertIn(
            "skills:\n  creation_nudge_interval: 0\n  disabled:\n"
            "    - himalaya\n    - google-workspace\n    - email-inbox-triage\n"
            "    - agentmail\n    - unbroker\n",
            BASELINE_FILE.read_text("ascii"),
        )
        fragments = pinned_fragments()
        self.assertIn("Send, label, archive, or create follow-ups only within approval.", fragments)
        # Every skill of the extract that sits in an email category, or whose file names
        # a mail send, is in the list.
        self.assertEqual(
            {name for _, name in PINNED_MAIL_SKILL_FILES}, set(hermes_config.DISABLED_SKILLS)
        )
        self.assertIn(
            ("optional-skills/security/unbroker/scripts/emailer.py", "import smtplib\n"),
            PINNED_FRAGMENTS,
        )
        for name in hermes_config.DISABLED_SKILLS:
            with self.subTest(skill=name):
                self.assertIn(f"name: {name}\n", fragments)
                config = hermes_config.security_baseline()
                config["skills"]["disabled"].remove(name)
                findings = isolation.check_config(config)
                self.assertEqual(keys_of(findings), {"skills.disabled"})
                self.assert_finding(findings, "skills.disabled", f"lacks the mail skill {name}")
        # A skill is instructions for shell commands. The two toolsets that could run them
        # are absent from every surface, disabled globally, and refused by tool name.
        for platform in SEND_SURFACES:
            with self.subTest(platform=platform):
                row = baseline["platform_toolsets"][platform]
                for toolset in ("terminal", "code_execution"):
                    self.assertNotIn(toolset, row)
                    self.assertIn(toolset, baseline["agent"]["disabled_toolsets"])
                self.assertEqual(isolation.dangerous_toolsets_present(baseline, platform), ())
        for tool in ("terminal", "process_manage", "execute_code"):
            self.assertIn(tool, hermes_config.FORBIDDEN_TOOLS)

    def test_path_6_no_mcp_server_reaches_any_surface(self) -> None:
        baseline = hermes_config.security_baseline()
        self.assertNotIn("mcp_servers", baseline)
        for platform in SEND_SURFACES:
            with self.subTest(platform=platform):
                self.assertIn(hermes_config.NO_MCP, baseline["platform_toolsets"][platform])
                config = hermes_config.security_baseline()
                config["platform_toolsets"][platform].remove(hermes_config.NO_MCP)
                self.assert_finding(
                    isolation.check_config(config), f"platform_toolsets.{platform}", "MCP server"
                )
                config = hermes_config.security_baseline()
                config["platform_toolsets"][platform].append("mail-mcp")
                self.assert_finding(
                    isolation.check_config(config), f"platform_toolsets.{platform}", "not approved"
                )
        config = hermes_config.security_baseline()
        config["mcp_servers"] = {"mail": {"command": "mail-mcp"}}
        self.assertEqual(keys_of(isolation.check_config(config)), {"mcp_servers"})
        findings = isolation.check_cron_jobs([{"id": "job1", "enabled_toolsets": ["a3_assistant"]}])
        self.assert_finding(findings, "cron.jobs[job1].enabled_toolsets", "MCP server")

    def test_path_8_a_cron_job_cannot_run_a_script(self) -> None:
        self.assertIn(
            '_PAYLOAD_FIELDS = frozenset({"prompt", "script", "skill", "skills", "no_agent"})',
            pinned_fragments(),
        )
        self.assertEqual(hermes_config.APPROVED_CRON_SCRIPTS, ())
        for field in ("script", "monitor_script"):
            with self.subTest(field=field):
                findings = isolation.check_cron_jobs([{"id": "job1", field: "send.py"}])
                self.assert_finding(findings, f"cron.jobs[job1].{field}", "not an approved script")
        findings = isolation.check_cron_jobs(
            [{"id": "job1", "script": "send.py", "no_agent": True}]
        )
        self.assert_finding(findings, "cron.jobs[job1].no_agent", "without the agent")

    def test_path_9_no_other_plugin_is_enabled(self) -> None:
        """The toolset of an enabled plugin is on by default on every platform."""
        self.assertIn(
            "if pts in toolset_names or (pts not in _DEFAULT_OFF_TOOLSETS "
            "and pts not in known_for_platform)",
            pinned_fragments(),
        )
        baseline = hermes_config.security_baseline()
        # The plugin list holds this plugin and, since M7, the memory source plugin (ADR 0071
        # point 3); the hook time limit of M6 sits beside it.
        self.assertEqual(
            baseline["plugins"],
            {"enabled": ["a3_assistant", "a3_memory"], "hook_callback_timeout": 30},
        )
        for extra in ("mail-plugin", "email", "a3_assistant2", 7, None, ["a3_assistant"]):
            with self.subTest(extra=repr(extra)):
                config = hermes_config.security_baseline()
                config["plugins"]["enabled"].append(extra)
                findings = isolation.check_config(config)
                self.assertEqual(keys_of(findings), {"plugins.enabled"})
                self.assert_finding(findings, "plugins.enabled", "not an approved plugin")
        # The assistant listed twice is still only the assistant.
        config = hermes_config.security_baseline()
        config["plugins"]["enabled"].append("a3_assistant")
        self.assertEqual(isolation.check_config(config), ())

    def test_the_model_cannot_schedule_a_job_with_a_deliver_target(self) -> None:
        """The cronjob toolset (its tool takes a deliver target) is on no surface."""
        baseline = hermes_config.security_baseline()
        self.assertIn(("cronjob", ("cronjob_manage",)), PINNED_TOOLSET_TOOLS)
        self.assertNotIn("cronjob", hermes_config.ALLOWED_TOOLSETS)
        for platform in SEND_SURFACES:
            with self.subTest(platform=platform):
                self.assertNotIn("cronjob", baseline["platform_toolsets"][platform])
                config = hermes_config.security_baseline()
                config["platform_toolsets"][platform].append("cronjob")
                self.assert_finding(
                    isolation.check_config(config), f"platform_toolsets.{platform}", "not approved"
                )
        config = hermes_config.security_baseline()
        config["cron"]["allow_agent_scheduling"] = True
        self.assertEqual(keys_of(isolation.check_config(config)), {"cron.allow_agent_scheduling"})

    def test_every_mail_path_fragment_is_part_of_the_pinned_extract(self) -> None:
        self.assertGreaterEqual(len(MAIL_PATH_FRAGMENTS), 15)
        self.assertEqual(len(set(MAIL_PATH_FRAGMENTS)), len(MAIL_PATH_FRAGMENTS))
        for entry in MAIL_PATH_FRAGMENTS:
            with self.subTest(fragment=entry[1]):
                self.assertIn(entry, PINNED_FRAGMENTS)
                self.assertTrue(entry[1].isascii())


class ReportTests(unittest.TestCase):
    def test_clean_report(self) -> None:
        """T-SEC-07: the startup report for a conforming configuration."""
        report = isolation.isolation_report(hermes_config.security_baseline(), {})
        self.assertIs(report["ok"], True)
        self.assertEqual(report["findings"], [])
        self.assertEqual(
            report["platform_toolsets"], hermes_config.security_baseline()["platform_toolsets"]
        )
        self.assertEqual(
            report["dangerous_toolsets_present"],
            {"cli": [], "api_server": [], "telegram": [], "cron": []},
        )
        self.assertEqual(report["google_mode"], "not_configured")
        json.dumps(report)

    def test_report_holds_names_only_and_no_secret_value(self) -> None:
        """T-SEC-07: the report may be logged; it must not carry a value from the environment."""
        secret = "sentinel-" + "secret-" + "value-9f3a7c21"
        env = {
            "HERMES_YOLO_MODE": secret,
            "EMAIL_ADDRESS": "owner@example.com",
            "EMAIL_PASSWORD": secret,
            "EMAIL_IMAP_HOST": "imap.example.com",
            "EMAIL_SMTP_HOST": "smtp.example.com",
            "A3_GOOGLE_ACCESS_TOKEN": secret,
            "A3_BROKER_URL": "http://127.0.0.1:8765",
            "A3_BROKER_KEY": secret,
        }
        report = isolation.isolation_report(hermes_config.security_baseline(), env)
        text = json.dumps(report)
        self.assertIs(report["ok"], False)
        self.assertEqual(len(report["findings"]), 6)
        for value in env.values():
            self.assertNotIn(value, text)

    def test_report_never_raises(self) -> None:
        class Explosive(Mapping[str, Any]):
            def __getitem__(self, key: str) -> Any:
                raise RuntimeError("boom")

            def __iter__(self) -> Any:
                raise RuntimeError("boom")

            def __len__(self) -> int:
                return 1

            def __contains__(self, key: object) -> bool:
                return True

        def broken_jobs() -> Any:
            raise RuntimeError("boom")
            yield {}

        broken: tuple[Any, ...] = (None, [], {}, {"platform_toolsets": 5})
        nothing: Any = None
        not_iterable: Any = 7
        for config in broken:
            with self.subTest(config=repr(config)):
                report = isolation.isolation_report(config, nothing, not_iterable)
                self.assertIs(report["ok"], False)
                json.dumps(report)
        report = isolation.isolation_report(
            hermes_config.security_baseline(), Explosive(), broken_jobs()
        )
        self.assertIs(report["ok"], False)
        keys = {item["key"] for item in report["findings"]}
        self.assertIn("cron.jobs", keys)
        self.assertNotIn("boom", json.dumps(report))


class RenderYamlTests(unittest.TestCase):
    def test_round_trip_of_the_baseline(self) -> None:
        baseline = hermes_config.security_baseline()
        self.assertEqual(parse_yaml(hermes_config.render_yaml(baseline)), baseline)

    def test_rendering_is_deterministic_and_keeps_key_order(self) -> None:
        baseline = hermes_config.security_baseline()
        first = hermes_config.render_yaml(baseline)
        self.assertEqual(first, hermes_config.render_yaml(copy.deepcopy(baseline)))
        body = [line for line in first.splitlines() if not line.startswith("#")]
        top = [line.split(":", 1)[0] for line in body if line and not line.startswith((" ", "-"))]
        self.assertEqual(top, list(baseline))

    def test_structure_of_the_text(self) -> None:
        text = hermes_config.render_yaml({"a": {"b": [1, "x", True]}, "c": False, "d": 0})
        body = "\n".join(line for line in text.splitlines() if not line.startswith("#"))
        self.assertEqual(body, "a:\n  b:\n    - 1\n    - x\n    - true\nc: false\nd: 0")
        self.assertTrue(text.endswith("\n"))
        self.assertTrue(text.startswith("# GENERATED FILE"))

    def test_strings_that_yaml_would_misread_are_quoted(self) -> None:
        """A string must stay a string: YAML 1.1 reads bare off, no, yes, ~ and 12 otherwise."""
        risky = [
            "off",
            "On",
            "no",
            "YES",
            "true",
            "False",
            "null",
            "~",
            "12",
            "-3",
            "1.5",
            "",
            " lead",
            "a: b",
            "a #b",
            "- x",
            "[x]",
            "{x}",
            "*ref",
            "&anchor",
            "!tag",
            "%dir",
            "@at",
            "`tick",
            'quote"inside',
            "back\\slash",
            "line\nbreak",
            "tab\there",
            "y",
            "N",
            "key:",
            "trailing ",
            "com,ma",
            "'single'",
            "|",
            ">",
        ]
        data: Config = {"values": risky, "map": {value: value for value in risky}}
        text = hermes_config.render_yaml(data)
        self.assertEqual(parse_yaml(text), data)
        for line in text.splitlines():
            if line.startswith("#") or line in ("values:", "map:"):
                continue
            self.assertIn('"', line)

    def test_plain_names_stay_unquoted(self) -> None:
        text = hermes_config.render_yaml({"k": ["a3_assistant", "hermes-cli", "no_mcp", "deny"]})
        self.assertNotIn('"', "\n".join(t for t in text.splitlines() if not t.startswith("#")))

    def test_non_ascii_input_is_escaped(self) -> None:
        word = "caf" + chr(0xE9) + " " + chr(0x200B)
        text = hermes_config.render_yaml({"name": word})
        self.assertTrue(text.isascii())
        self.assertEqual(parse_yaml(text), {"name": word})

    def test_nested_and_empty_containers(self) -> None:
        data: Config = {
            "empty_list": [],
            "empty_map": {},
            "jobs": [{"id": "a", "toolsets": ["x", "y"]}, {"id": "b", "toolsets": []}, [], {}],
            "matrix": [[1, 2], [3]],
            "flags": {"on_start": True, "count": -4},
        }
        self.assertEqual(parse_yaml(hermes_config.render_yaml(data)), data)
        self.assertEqual(parse_yaml(hermes_config.render_yaml({})), {})

    def test_booleans_are_not_written_as_integers(self) -> None:
        text = hermes_config.render_yaml({"a": True, "b": False, "c": 1, "d": 0})
        for line in ("a: true", "b: false", "c: 1", "d: 0"):
            self.assertIn(line, text.splitlines())

    def test_values_the_emitter_cannot_write_exactly_are_refused(self) -> None:
        bad_values: tuple[Any, ...] = (1.5, None, b"x", {1, 2}, object())
        for value in bad_values:
            with self.subTest(value=repr(value)):
                with self.assertRaises(TypeError):
                    hermes_config.render_yaml({"k": value})
                with self.assertRaises(TypeError):
                    hermes_config.render_yaml({"k": [value]})
        with self.assertRaises(TypeError):
            hermes_config.render_yaml({1: "x"})  # type: ignore[dict-item]
        with self.assertRaises(TypeError):
            hermes_config.render_yaml(["x"])  # type: ignore[arg-type]


# --- Extract of the pinned Hermes source --------------------------------------------------
#
# Facts read from the Hermes Agent source at the tag and commit below: registered tool
# names, toolset names and members, and the literal text of the configuration defaults the
# baseline overrides. Names and short literal fragments only; no Hermes code is copied.
# ``PinnedExtractTests`` checks the baseline against this extract on every run.
# ``PinnedSourceTests.test_committed_extract_equals_the_source_tree`` recomputes the extract
# from a source tree and fails when the two differ, so the extract cannot drift unnoticed
# wherever ``A3_HERMES_SOURCE`` is set. Paths are relative to the Hermes source tree.

PINNED_TAG = "v0.22.7"
PINNED_COMMIT = "b200f5bc60e31588ba2cb60e288029c4a54ba5fa"

# toolsets.py: ``_HERMES_CORE_TOOLS``, then the keys of ``TOOLSETS`` in source order, then
# every entry outside the hermes- bundles whose tool list is written as a literal list.
# model_tools.py: the keys of ``_LEGACY_TOOLSET_MAP``. tools/: every ``registry.register``
# call with a literal name and toolset, as (tool, registry toolset, file).
PINNED_CORE_TOOLS: tuple[str, ...] = (
    "web_search",
    "web_extract",
    "terminal",
    "process_manage",
    "read_file",
    "write_file",
    "patch",
    "search_files",
    "vision_analyze",
    "image_generate",
    "skills_list",
    "skill_view",
    "skill_manage",
    "browser_exec",
    "browser_cdp",
    "browser_dialog",
    "browser_vault",
    "text_to_speech",
    "todo_list",
    "memory",
    "session_search",
    "clarify",
    "execute_code",
    "delegate_task",
    "cronjob_manage",
    "kanban_show",
    "kanban_list",
    "kanban_complete",
    "kanban_block",
    "kanban_request_review",
    "kanban_request_changes",
    "kanban_heartbeat",
    "kanban_comment",
    "kanban_create",
    "kanban_link",
    "kanban_unblock",
    "kanban_attach",
    "kanban_attach_url",
    "kanban_attachments",
    "computer_use",
    "manage_connections",
)
PINNED_TOOLSETS: tuple[str, ...] = (
    "web",
    "search",
    "x_search",
    "vision",
    "video",
    "image_gen",
    "video_gen",
    "computer_use",
    "terminal",
    "skills",
    "browser",
    "cronjob",
    "file",
    "tts",
    "todo",
    "memory",
    "context_engine",
    "session_search",
    "connections",
    "project",
    "bot_room",
    "desktop_ui",
    "onboarding",
    "catalog",
    "clarify",
    "code_execution",
    "delegation",
    "kanban",
    "discord",
    "discord_admin",
    "yuanbao",
    "feishu_doc",
    "feishu_drive",
    "debugging",
    "safe",
    "coding",
    "hermes-acp",
    "hermes-api-server",
    "hermes-cli",
    "hermes-cron",
    "hermes-telegram",
    "hermes-discord",
    "hermes-whatsapp",
    "hermes-slack",
    "hermes-signal",
    "hermes-bluebubbles",
    "hermes-email",
    "hermes-mattermost",
    "hermes-matrix",
    "hermes-dingtalk",
    "hermes-feishu",
    "hermes-weixin",
    "hermes-qqbot",
    "hermes-wecom",
    "hermes-wecom-callback",
    "hermes-yuanbao",
    "hermes-sms",
    "hermes-webhook",
    "hermes-gateway",
)
PINNED_TOOLSET_TOOLS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("web", ("web_search", "web_extract")),
    ("search", ("web_search",)),
    ("x_search", ("x_search",)),
    ("vision", ("vision_analyze",)),
    ("video", ("video_analyze",)),
    ("image_gen", ("image_generate",)),
    ("video_gen", ("video_generate", "xai_video_edit", "xai_video_extend")),
    ("computer_use", ("computer_use",)),
    ("terminal", ("terminal", "process_manage")),
    ("skills", ("skills_list", "skill_view", "skill_manage")),
    ("cronjob", ("cronjob_manage",)),
    ("file", ("read_file", "write_file", "patch", "search_files")),
    ("tts", ("text_to_speech",)),
    ("todo", ("todo_list",)),
    ("memory", ("memory",)),
    ("session_search", ("session_search",)),
    ("connections", ("manage_connections",)),
    ("project", ("desktop_project",)),
    (
        "desktop_ui",
        (
            "read_terminal",
            "close_terminal",
            "desktop_preview",
            "drive_preview",
            "annotate_preview",
            "read_window_below",
            "focus_pane",
            "react_to_message",
            "gui_tour",
            "show_tip",
            "set_theme",
        ),
    ),
    ("onboarding", ("setup_beat",)),
    ("catalog", ("manage_catalog",)),
    ("clarify", ("clarify",)),
    ("code_execution", ("execute_code",)),
    ("delegation", ("delegate_task",)),
    ("discord", ("discord",)),
    ("discord_admin", ("discord_admin",)),
    ("feishu_doc", ("feishu_doc_read",)),
    ("debugging", ("terminal", "process_manage")),
    ("safe", ()),
)
PINNED_REGISTRATIONS: tuple[tuple[str, str, str], ...] = (
    ("annotate_preview", "desktop_ui", "tools/annotate_preview_tool.py"),
    ("browser_cdp", "browser-cdp", "tools/browser_cdp_tool.py"),
    ("browser_dialog", "browser-cdp", "tools/browser_dialog_tool.py"),
    ("browser_exec", "browser-use", "tools/browser_use_cli.py"),
    ("browser_vault", "browser", "tools/browser_vault_tool.py"),
    ("clarify", "clarify", "tools/clarify_tool.py"),
    ("close_terminal", "desktop_ui", "tools/close_terminal_tool.py"),
    ("execute_code", "code_execution", "tools/code_execution_tool.py"),
    ("computer_use", "computer_use", "tools/computer_use_tool.py"),
    ("manage_connections", "connections", "tools/connectors/tool.py"),
    ("manage_catalog", "catalog", "tools/connectors/tool.py"),
    ("cronjob_manage", "cronjob", "tools/cronjob_tools.py"),
    ("delegate_task", "delegation", "tools/delegate_tool.py"),
    ("drive_preview", "desktop_ui", "tools/drive_preview_tool.py"),
    ("feishu_doc_read", "feishu_doc", "tools/feishu_doc_tool.py"),
    ("read_file", "file", "tools/file_tools.py"),
    ("write_file", "file", "tools/file_tools.py"),
    ("patch", "file", "tools/file_tools.py"),
    ("search_files", "file", "tools/file_tools.py"),
    ("focus_pane", "desktop_ui", "tools/focus_pane_tool.py"),
    ("image_generate", "image_gen", "tools/image_generation_tool.py"),
    ("memory", "memory", "tools/memory_tool.py"),
    ("desktop_preview", "desktop_ui", "tools/preview_tool.py"),
    ("process_manage", "terminal", "tools/process_registry.py"),
    ("desktop_project", "project", "tools/project_tools.py"),
    ("react_to_message", "desktop_ui", "tools/react_to_message_tool.py"),
    ("read_terminal", "desktop_ui", "tools/read_terminal_tool.py"),
    ("read_window_below", "desktop_ui", "tools/read_window_tool.py"),
    ("session_search", "session_search", "tools/session_search_tool.py"),
    ("set_theme", "desktop_ui", "tools/set_theme_tool.py"),
    ("setup_beat", "onboarding", "tools/setup_beat_tool.py"),
    ("skill_manage", "skills", "tools/skill_manager_tool.py"),
    ("skills_list", "skills", "tools/skills_tool.py"),
    ("skill_view", "skills", "tools/skills_tool.py"),
    ("terminal", "terminal", "tools/terminal_tool.py"),
    ("show_tip", "desktop_ui", "tools/tip_tool.py"),
    ("todo_list", "todo", "tools/todo_tool.py"),
    ("gui_tour", "desktop_ui", "tools/tour_tool.py"),
    ("text_to_speech", "tts", "tools/tts_tool.py"),
    ("video_generate", "video_gen", "tools/video_generation_tool.py"),
    ("vision_analyze", "vision", "tools/vision_tools.py"),
    ("video_analyze", "video", "tools/vision_tools.py"),
    ("web_search", "web", "tools/web_tools.py"),
    ("web_extract", "web", "tools/web_tools.py"),
    ("x_search", "x_search", "tools/x_search_tool.py"),
)
PINNED_LEGACY_TOOLSETS: tuple[str, ...] = (
    "web_tools",
    "terminal_tools",
    "vision_tools",
    "image_tools",
    "skills_tools",
    "cronjob_tools",
    "file_tools",
    "tts_tools",
)
# Posture and scenario toolsets whose members are computed, not written as a literal list
# (toolsets.py:171-183): they re-list tools of the base toolsets above.
PINNED_COMPUTED_TOOLSETS: tuple[str, ...] = ("coding",)

# gateway/config.py: the values of the ``Platform`` enum in source order. plugins/platforms:
# every directory with an ``__init__.py`` and a manifest, as (directory, manifest name).
PINNED_PLATFORM_VALUES: tuple[str, ...] = (
    "local",
    "telegram",
    "discord",
    "whatsapp",
    "whatsapp_cloud",
    "slack",
    "signal",
    "mattermost",
    "matrix",
    "email",
    "sms",
    "dingtalk",
    "api_server",
    "webhook",
    "msgraph_webhook",
    "feishu",
    "wecom",
    "wecom_callback",
    "weixin",
    "bluebubbles",
    "qqbot",
    "yuanbao",
    "relay",
)
PINNED_PLATFORM_PLUGINS: tuple[tuple[str, str], ...] = (
    ("a2a", "a2a-platform"),
    ("bluebubbles", "bluebubbles-platform"),
    ("buzz", "buzz-platform"),
    ("dingtalk", "dingtalk-platform"),
    ("discord", "discord-platform"),
    ("email", "email-platform"),
    ("feishu", "feishu-platform"),
    ("google_chat", "google_chat-platform"),
    ("irc", "irc-platform"),
    ("line", "line-platform"),
    ("matrix", "matrix-platform"),
    ("mattermost", "mattermost-platform"),
    ("ntfy", "ntfy-platform"),
    ("photon", "photon-platform"),
    ("qqbot", "qqbot-platform"),
    ("raft", "raft-platform"),
    ("signal", "signal-platform"),
    ("simplex", "simplex-platform"),
    ("slack", "slack-platform"),
    ("sms", "sms-platform"),
    ("teams", "teams-platform"),
    ("telegram", "telegram-platform"),
    ("wecom", "wecom-platform"),
    ("weixin", "weixin-platform"),
    ("whatsapp", "whatsapp-platform"),
    ("whatsapp_cloud", "whatsapp_cloud-platform"),
    ("yuanbao", "yuanbao-platform"),
)

# Configuration keys of the baseline, the default the pinned source gives each, and the
# source text that sets it: (dotted key, default, file, fragment).
PINNED_DEFAULTS: tuple[tuple[str, Any, str, str], ...] = (
    ("agent.disabled_toolsets", [], "hermes_cli/config_defaults.py", '"disabled_toolsets": []'),
    (
        "auxiliary.background_review.enabled",
        True,
        "hermes_cli/config_defaults.py",
        '"background_review": {"enabled": True',
    ),
    ("memory.nudge_interval", 10, "hermes_cli/config_defaults.py", '"nudge_interval": 10'),
    (
        "skills.creation_nudge_interval",
        10,
        "agent/agent_init.py",
        '.get("skills", {}).get("creation_nudge_interval", 10)',
    ),
    (
        "curator.enabled",
        True,
        "hermes_cli/config_defaults.py",
        '"curator": {\n        "enabled": True,',
    ),
    ("approvals.mode", "smart", "hermes_cli/config_defaults.py", '"mode": "smart"'),
    ("approvals.cron_mode", "deny", "hermes_cli/config_defaults.py", '"cron_mode": "deny"'),
    (
        "approvals.single_query_mode",
        "deny",
        "hermes_cli/config_defaults.py",
        '"single_query_mode": "deny"',
    ),
    (
        "approvals.unattended_mode",
        "deny",
        "hermes_cli/config_defaults.py",
        '"unattended_mode": "deny"',
    ),
    ("tools.tool_search.enabled", "auto", "hermes_cli/config_defaults.py", '"enabled": "auto"'),
    (
        "tools.connectors.enabled",
        True,
        "hermes_cli/config_defaults.py",
        '"connectors": {"enabled": True}',
    ),
    # M6: the scheduler zone (empty: the server's local time) and the cron reply wrapper.
    ("timezone", "", "hermes_cli/config_defaults.py", '"timezone": ""'),
    ("cron.wrap_response", True, "hermes_cli/config_defaults.py", '"wrap_response": True'),
)

# T-SEC-18: source text that shows each built-in mail path of Hermes and what closes it:
# (file, fragment). Line numbers are those of the pinned tag.
MAIL_PATH_FRAGMENTS: tuple[tuple[str, str], ...] = (
    # No send tool for the model: toolsets.py:186 and tools/send_message_tool.py:28.
    ("toolsets.py", "there is deliberately no agent-callable send_message tool"),
    (
        "tools/send_message_tool.py",
        "``send_message`` is intentionally NOT registered as an agent-callable model tool",
    ),
    # The email platform sends by SMTP, also outside the gateway, and names the variable a
    # bare ``email`` deliver target resolves to: plugins/platforms/email/adapter.py:1025.
    (
        "plugins/platforms/email/adapter.py",
        'cron_deliver_env_var="EMAIL_HOME_ADDRESS", standalone_sender_fn=_standalone_send',
    ),
    # Platform blocks: the later merge wins, and the gateway shorthand is merged last
    # (gateway/config_loader.py:163, :171-172).
    ("gateway/config_loader.py", "merged = {**existing, **plat_block}"),
    ("gateway/config_loader.py", "merge({k: v for k, v in nested_gateway.items()"),
    # Cron delivery: the two fields, the words, and the gate that refuses a platform that
    # is not enabled (cron/scheduler_delivery.py:871, :868, :603, :613, :809, :1212).
    ("cron/scheduler_delivery.py", 'return job.get("deliver", "local")'),
    ("cron/scheduler_delivery.py", 'failure_deliver = job.get("failure_deliver")'),
    ("cron/scheduler_delivery.py", 'if deliver_value == "local":'),
    ("cron/scheduler_delivery.py", 'if deliver_value == "origin":'),
    ("cron/scheduler_delivery.py", '_ROUTING_TOKENS = frozenset({"all"})'),
    (
        "cron/scheduler_delivery.py",
        "return None, f\"platform '{platform_name}' not configured/enabled\"",
    ),
    # A job created over HTTP takes its deliver value from the request
    # (gateway/platforms/api_server.py:3372).
    ("gateway/platforms/api_server.py", '"deliver": body.get("deliver", "local")'),
    # Bundled mail skills and the key that removes a skill on every platform
    # (agent/skill_utils.py:289).
    ("skills/email/himalaya/SKILL.md", "name: himalaya\n"),
    ("skills/email/himalaya/SKILL.md", "IMAP/SMTP email from terminal"),
    ("skills/productivity/google-workspace/SKILL.md", "name: google-workspace\n"),
    ("skills/productivity/google-workspace/SKILL.md", "$GAPI gmail send --to"),
    ("agent/skill_utils.py", 'disabled = _normalize_string_set(skills_cfg.get("disabled"))'),
    # Connectors are one tool in one toolset (tools/connectors/tool.py:153-155).
    ("tools/connectors/tool.py", 'name="manage_connections",\n    toolset="connections",'),
    # The two exceptions to the enabled gate of cron delivery: a shared adapter and a relay
    # or live adapter without a platform block (cron/scheduler_delivery.py:1176, :1210).
    (
        "cron/scheduler_delivery.py",
        "neither its absence nor ``enabled: false`` may veto the shared transport",
    ),
    ("cron/scheduler_delivery.py", "pconfig = PlatformConfig(enabled=True)"),
    # What switches the relay on and names the platforms it fronts
    # (gateway/relay/__init__.py:148, :157).
    ("gateway/relay/__init__.py", 'return _env_or_cfg_url("GATEWAY_RELAY_URL", "relay_url")'),
    ("gateway/relay/__init__.py", 'os.environ.get("GATEWAY_RELAY_PLATFORMS", "")'),
    # The third skill of the bundled email category: no command of its own, a send rule
    # that rests on an approval in the chat (skills/email/email-inbox-triage/SKILL.md:2,
    # :16, :70).
    ("skills/email/email-inbox-triage/SKILL.md", "name: email-inbox-triage\n"),
    (
        "skills/email/email-inbox-triage/SKILL.md",
        "connector skills (`himalaya`, `google-workspace`) own provider commands",
    ),
    (
        "skills/email/email-inbox-triage/SKILL.md",
        "Send, label, archive, or create follow-ups only within approval.",
    ),
    # Mail skills of the optional catalogue.
    ("optional-skills/email/agentmail/SKILL.md", "name: agentmail\n"),
    ("optional-skills/security/unbroker/SKILL.md", "name: unbroker\n"),
    ("optional-skills/security/unbroker/scripts/emailer.py", "import smtplib\n"),
    # A cron job may carry a script, and run it without the agent (cron/jobs.py:474).
    (
        "cron/jobs.py",
        '_PAYLOAD_FIELDS = frozenset({"prompt", "script", "skill", "skills", "no_agent"})',
    ),
    # The toolset of an enabled plugin is on by default (hermes_cli/tools_config.py:526).
    (
        "hermes_cli/tools_config.py",
        "if pts in toolset_names or (pts not in _DEFAULT_OFF_TOOLSETS "
        "and pts not in known_for_platform)",
    ),
    # A key of the gateway section is a platform block when it is a platform name, read
    # trimmed and lower-cased (gateway/config_loader.py:172, gateway/config.py:249).
    (
        "gateway/config_loader.py",
        'if k != "platforms" and isinstance(v, dict) and (k in also or _is_platform_name(k))',
    ),
    ("gateway/config.py", "value = value.strip().lower()"),
    # The fourth place of a platform block: the root of the file, looked up by the name of
    # the platform, its ``enabled`` key written after the three merged places
    # (gateway/config_loader.py:188, :354, :356, :373, :379; gateway/platform_activation.py:41).
    ("gateway/config_loader.py", "section = yaml_cfg.get(name)"),
    ("gateway/config_loader.py", "if plat == Platform.LOCAL:"),
    (
        "gateway/config_loader.py",
        "platform_cfg, cfg_toplevel = platform_section(yaml_cfg, plat.value, gateway_platforms)",
    ),
    (
        "gateway/config_loader.py",
        'enabled_was_explicit = cfg_toplevel and "enabled" in platform_cfg',
    ),
    ("gateway/config_loader.py", 'plat_data["enabled"] = platform_cfg["enabled"]'),
    (
        "gateway/platform_activation.py",
        'parents = (yaml_cfg, yaml_cfg.get("platforms"), gateway, gateway.get("platforms"))',
    ),
)

# The two calls of the loader in the order that makes the root-level block win
# (gateway/config_loader.py:526, :550): the merge of the three places, then the step that
# writes the ``enabled`` key of a root-level block.
PINNED_LOADER_ORDER: tuple[str, str] = (
    "platforms_data = merge_platform_sections(yaml_cfg, gateway_section, gw_data)",
    "bridge_platform_shared_keys(\n        yaml_cfg, gateway_platforms, gw_data, platforms_data, "
    "targets, warned=warned, authored=authored)",
)

# Every skill file of the pinned source, bundled or optional, that sits in an email
# category or whose text matches ``MAIL_SKILL_TEXT``: (file, skill name).
MAIL_SKILL_TEXT = re.compile(
    r"smtp|sendmail|msmtp|gmail|\bmutt\b|send (?:an |a )?e-?mail|email send", re.I
)
MAIL_SKILL_CATEGORIES: tuple[str, ...] = ("skills/email", "optional-skills/email")
PINNED_MAIL_SKILL_FILES: tuple[tuple[str, str], ...] = (
    ("optional-skills/email/agentmail/SKILL.md", "agentmail"),
    ("optional-skills/security/unbroker/SKILL.md", "unbroker"),
    ("skills/email/email-inbox-triage/SKILL.md", "email-inbox-triage"),
    ("skills/email/himalaya/SKILL.md", "himalaya"),
    ("skills/productivity/google-workspace/SKILL.md", "google-workspace"),
)

# Other source text the baseline and the checker rely on: (file, fragment).
PINNED_FRAGMENTS: tuple[tuple[str, str], ...] = (
    ("hermes_cli/config_defaults.py", '"tool_search": {'),
    ("hermes_cli/config_defaults.py", '"command_allowlist": []'),
    ("hermes_cli/config_defaults.py", '"allow_agent_scheduling": False'),
    ("hermes_cli/tools_config.py", 'if "no_mcp" in toolset_names'),
    ("hermes_cli/tools_config.py", '"hermes": ("hermes-cli", "hermes-api-server")'),
    ("hermes_cli/tools_config.py", 'else f"hermes-{platform}"'),
    ("cron/scheduler.py", 'if "no_mcp" in per_job'),
    ("toolsets.py", '[t for t in _HERMES_CORE_TOOLS if t.startswith("browser_")]'),
    ("agent/curator.py", 'get("enabled", True)'),
    ("tools/approval.py", 'os.getenv("HERMES_YOLO_MODE", "")'),
    (
        "plugins/platforms/email/gateway_env.py",
        '("EMAIL_ADDRESS", "EMAIL_PASSWORD", "EMAIL_IMAP_HOST", "EMAIL_SMTP_HOST")',
    ),
    # T-SEC-18: the mail paths of Hermes itself (see MAIL_PATH_FRAGMENTS).
    *MAIL_PATH_FRAGMENTS,
)


# How the pinned Hermes loads its YAML configuration (see the comment above the reader of
# this module): (file, fragment). Read in the source tree only; not part of the extract.
PINNED_YAML_LOADER: tuple[tuple[str, str], ...] = (
    ("hermes_yaml.py", "from ruamel.yaml import YAML\n"),
    ("hermes_yaml.py", '    yaml = YAML(typ="safe", pure=pure)\n    yaml.version = (1, 1)\n'),
    (
        "hermes_yaml.py",
        "    try:\n        return _load(document, pure=False)\n"
        "    except YAMLError:\n        return _load(document, pure=True)\n",
    ),
    ("utils.py", "\nimport hermes_yaml as yaml\n"),
    ("utils.py", "def fast_safe_load(stream: Any) -> Any:\n"),
    ("utils.py", "    return yaml.safe_load(stream)\n"),
    (
        "hermes_cli/config_backend.py",
        "        from utils import fast_safe_load\n"
        '        with open(path, encoding="utf-8-sig") as f:\n'
        "            return fast_safe_load(f)\n",
    ),
    ("hermes_cli/config_backend.py", "        return self.read_path(self.config_path(home))\n"),
    (
        "gateway/config_loader.py",
        '    with open(gateway_config_file, encoding="utf-8-sig") as f:\n'
        "        return GatewayConfig.from_dict(yaml.safe_load(f) or {})\n",
    ),
    ("gateway/config_loader.py", "    import hermes_yaml as yaml\n"),
    ("pyproject.toml", "\"ruamel.yaml==0.18.16; python_version >= '3.14'\""),
    (
        "cron/jobs.py",
        '    with open(jobs_file, "r", encoding="utf-8-sig") as f:\n        raw = f.read()\n'
        "    try:\n        return json.loads(raw), False\n"
        "    except json.JSONDecodeError:\n        return json.loads(raw, strict=False), True\n",
    ),
)
# Files on the way from the configuration file to the parser. None of them imports PyYAML.
PINNED_YAML_LOADER_FILES: tuple[str, ...] = (
    "hermes_yaml.py",
    "utils.py",
    "hermes_cli/config_backend.py",
    "hermes_cli/config.py",
    "gateway/config_loader.py",
)


def pinned_fragments() -> tuple[str, ...]:
    return tuple(fragment for _, fragment in PINNED_FRAGMENTS)


def pinned_toolset_tools() -> dict[str, tuple[str, ...]]:
    """Toolset to tools, from the extract; ``browser`` is the browser_ part of the core list."""
    tools = dict(PINNED_TOOLSET_TOOLS)
    tools["browser"] = tuple(name for name in PINNED_CORE_TOOLS if name.startswith("browser_"))
    return tools


def _assigned(tree: ast.Module, name: str) -> ast.expr:
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == name
        ):
            return node.value
    raise AssertionError(f"{name} is not assigned at module level")


def read_source_extract(source: Path) -> dict[str, Any]:
    """Recompute the name tables of the extract from a Hermes source tree (parsed, not run)."""
    toolsets = ast.parse((source / "toolsets.py").read_text(encoding="utf-8"))
    table = _assigned(toolsets, "TOOLSETS")
    assert isinstance(table, ast.Dict)
    names: list[str] = []
    members: list[tuple[str, tuple[str, ...]]] = []
    for key, value in zip(table.keys, table.values, strict=True):
        assert isinstance(key, ast.Constant) and isinstance(key.value, str)
        names.append(key.value)
        if (
            not key.value.startswith("hermes-")
            and isinstance(value, ast.Call)
            and len(value.args) > 1
            and isinstance(value.args[1], ast.List)
        ):
            members.append((key.value, tuple(ast.literal_eval(value.args[1]))))
    legacy = _assigned(
        ast.parse((source / "model_tools.py").read_text(encoding="utf-8")), "_LEGACY_TOOLSET_MAP"
    )
    registrations: list[tuple[str, str, str]] = []
    for path in sorted((source / "tools").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and ast.unparse(node.func) == "registry.register"):
                continue
            keywords = {keyword.arg: keyword.value for keyword in node.keywords}
            tool, toolset = keywords.get("name"), keywords.get("toolset")
            if isinstance(tool, ast.Constant) and isinstance(toolset, ast.Constant):
                registrations.append(
                    (str(tool.value), str(toolset.value), path.relative_to(source).as_posix())
                )
    platform_values: list[str] = []
    for node in ast.parse((source / "gateway" / "config.py").read_text(encoding="utf-8")).body:
        if isinstance(node, ast.ClassDef) and node.name == "Platform":
            for item in node.body:
                if (
                    isinstance(item, ast.Assign)
                    and isinstance(item.value, ast.Constant)
                    and isinstance(item.value.value, str)
                ):
                    platform_values.append(item.value.value)
    platform_plugins: list[tuple[str, str]] = []
    for folder in sorted((source / "plugins" / "platforms").iterdir()):
        manifests = [folder / name for name in ("plugin.yaml", "plugin.yml")]
        manifest_file = next((path for path in manifests if path.is_file()), None)
        if not folder.is_dir() or not (folder / "__init__.py").is_file() or manifest_file is None:
            continue
        named = re.search(r"^name:[ \t]*(\S+)[ \t]*$", manifest_file.read_text("utf-8"), re.M)
        assert named is not None, folder.name
        platform_plugins.append((folder.name.lower(), named.group(1).strip("\"'").lower()))
    mail_skill_files: list[tuple[str, str]] = []
    for catalogue in ("optional-skills", "skills"):
        for path in sorted((source / catalogue).rglob("SKILL.md")):
            relative = path.relative_to(source).as_posix()
            text = path.read_text(encoding="utf-8")
            if not (relative.startswith(MAIL_SKILL_CATEGORIES) or MAIL_SKILL_TEXT.search(text)):
                continue
            named = re.search(r"^name:[ \t]*(\S+)[ \t]*$", text, re.M)
            assert named is not None, relative
            mail_skill_files.append((relative, named.group(1).strip("\"'")))
    return {
        "core_tools": tuple(ast.literal_eval(_assigned(toolsets, "_HERMES_CORE_TOOLS"))),
        "toolsets": tuple(names),
        "toolset_tools": tuple(members),
        "legacy_toolsets": tuple(ast.literal_eval(legacy)),
        "registrations": tuple(registrations),
        "platform_values": tuple(platform_values),
        "platform_plugins": tuple(platform_plugins),
        "mail_skill_files": tuple(mail_skill_files),
    }


class PinnedExtractTests(unittest.TestCase):
    """T-SEC-07, T-SEC-17: the baseline agrees with the committed extract of the pinned
    Hermes source. Runs everywhere: it needs no source tree and no environment variable."""

    def test_extract_names_the_pinned_release(self) -> None:
        self.assertEqual(PINNED_TAG, "v0.22.7")
        self.assertRegex(PINNED_COMMIT, r"\A[0-9a-f]{40}\Z")
        doc = hermes_config.__doc__ or ""
        self.assertIn(f"tag {PINNED_TAG}, commit {PINNED_COMMIT[:8]}", doc)
        self.assertIn(PINNED_TAG, BASELINE_FILE.read_text(encoding="ascii"))

    def test_extract_is_well_formed(self) -> None:
        tools = pinned_toolset_tools()
        registered = [tool for tool, _, _ in PINNED_REGISTRATIONS]
        for names in (PINNED_CORE_TOOLS, PINNED_TOOLSETS, PINNED_LEGACY_TOOLSETS, registered):
            self.assertEqual(len(names), len(set(names)))
        self.assertEqual(len(PINNED_CORE_TOOLS), 41)
        self.assertEqual(len(PINNED_TOOLSETS), 59)
        self.assertLessEqual(set(tools), set(PINNED_TOOLSETS))
        self.assertLessEqual(set(PINNED_COMPUTED_TOOLSETS), set(PINNED_TOOLSETS) - set(tools))
        self.assertEqual(
            tools["browser"], ("browser_exec", "browser_cdp", "browser_dialog", "browser_vault")
        )
        self.assertEqual(len({key for key, _, _, _ in PINNED_DEFAULTS}), len(PINNED_DEFAULTS))

    def test_toolset_names_are_defined(self) -> None:
        """Every toolset name the baseline allows or forbids exists at the pinned tag."""
        defined = {*PINNED_TOOLSETS, *PINNED_LEGACY_TOOLSETS, "hermes"}
        builtin = [n for n in hermes_config.ALLOWED_TOOLSETS if n != manifest.TOOLSET]
        self.assertEqual(len(builtin), len(hermes_config.ALLOWED_TOOLSETS) - 1)
        for name in (*builtin, *hermes_config.FORBIDDEN_TOOLSETS):
            with self.subTest(toolset=name):
                self.assertIn(name, defined)
        self.assertNotIn(manifest.TOOLSET, defined)
        self.assertIn('"hermes": ("hermes-cli", "hermes-api-server")', pinned_fragments())
        for name in hermes_config.REQUIRED_DISABLED_TOOLSETS:
            with self.subTest(disabled=name):
                self.assertIn(name, PINNED_TOOLSETS)

    def test_platform_names_are_those_of_the_pinned_source(self) -> None:
        """T-SEC-07, T-SEC-18: the table that tells a platform block of the gateway section
        from its other blocks holds every platform name of the extract and nothing else."""
        self.assertEqual(len(PINNED_PLATFORM_VALUES), 23)
        self.assertEqual(len(PINNED_PLATFORM_PLUGINS), 27)
        folders = [folder for folder, _ in PINNED_PLATFORM_PLUGINS]
        manifests = [named for _, named in PINNED_PLATFORM_PLUGINS]
        self.assertEqual(len(set(folders)), len(folders))
        for folder, named in PINNED_PLATFORM_PLUGINS:
            with self.subTest(plugin=folder):
                self.assertEqual(named, folder + hermes_config.PLATFORM_MANIFEST_SUFFIX)
                self.assertEqual(hermes_config.platform_name(named), folder)
                self.assertEqual(hermes_config.platform_name(f" {named.upper()} "), folder)
        self.assertEqual(
            hermes_config.HERMES_PLATFORM_NAMES,
            frozenset((*PINNED_PLATFORM_VALUES, *folders, *manifests)),
        )
        self.assertEqual(len(hermes_config.HERMES_PLATFORM_NAMES), 60)
        for name in ("email", "email-platform", "relay", "webhook", "sms", "discord", "irc"):
            self.assertIn(name, hermes_config.HERMES_PLATFORM_NAMES)
        for name in ("streaming", "platforms", "cli", "cron", "a3_assistant"):
            self.assertNotIn(name, hermes_config.HERMES_PLATFORM_NAMES)
        # Each name outside the deployment is a finding when the gateway shorthand switches
        # it on, in the spelling of the table and in upper case.
        expected = {"telegram", "api_server"}
        outside = sorted(
            name
            for name in hermes_config.HERMES_PLATFORM_NAMES
            if hermes_config.platform_name(name) not in expected
        )
        self.assertEqual(len(outside), 57)
        for name in outside:
            for key in (name, name.upper()):
                with self.subTest(key=key):
                    config = hermes_config.security_baseline()
                    config["gateway"] = {key: {"enabled": True}}
                    self.assertEqual(
                        keys_of(isolation.check_config(config)), {f"gateway.{key}.enabled"}
                    )
                # The same name as a block at the root of the file. ``local`` is the one
                # platform Hermes skips there.
                with self.subTest(root_key=key):
                    config = hermes_config.security_baseline()
                    config[key] = {"enabled": True}
                    expected_keys = set() if name == "local" else {f"{key}.enabled"}
                    self.assertEqual(keys_of(isolation.check_config(config)), expected_keys)
        for name in ("telegram", "api_server", "telegram-platform", "TELEGRAM"):
            with self.subTest(expected=name):
                config = hermes_config.security_baseline()
                config["gateway"] = {name: {"enabled": True}}
                config[name] = {"enabled": True}
                self.assertEqual(isolation.check_config(config), ())

    def test_every_bundle_of_the_pinned_source_is_forbidden(self) -> None:
        bundles = [name for name in PINNED_TOOLSETS if name.startswith("hermes-")]
        self.assertEqual(len(bundles), 23)
        self.assertEqual(set(bundles) - set(hermes_config.FORBIDDEN_TOOLSETS), set())
        for name in bundles:
            with self.subTest(bundle=name):
                findings = isolation.check_cron_jobs(
                    [{"id": "job1", "enabled_toolsets": [name, "no_mcp"]}]
                )
                self.assertEqual(
                    [finding.problem for finding in findings],
                    [f"lists the forbidden toolset {name}"],
                )

    def test_forbidden_tool_names_are_registered(self) -> None:
        """Every tool name the hook refuses is the name of a registry call at the pinned tag."""
        registered = {tool for tool, _, _ in PINNED_REGISTRATIONS}
        for name in hermes_config.FORBIDDEN_TOOLS:
            with self.subTest(tool=name):
                self.assertIn(name, registered)

    def test_forbidden_tools_are_exactly_the_tools_of_the_forbidden_toolsets(self) -> None:
        """T-SEC-07: no tool of a forbidden toolset is missing from the list the hook refuses,
        and the list names nothing else."""
        tools = pinned_toolset_tools()
        base = [
            name
            for name in hermes_config.FORBIDDEN_TOOLSETS
            if name != "hermes"
            and not name.startswith("hermes-")
            and name not in PINNED_LEGACY_TOOLSETS
        ]
        self.assertEqual(len(base), 13)
        expected: set[str] = set()
        for name in base:
            with self.subTest(toolset=name):
                if name in PINNED_COMPUTED_TOOLSETS:
                    continue
                self.assertIn(name, tools)
                missing = set(tools[name]) - set(hermes_config.FORBIDDEN_TOOLS)
                self.assertEqual(missing, set())
                expected.update(tools[name])
        self.assertEqual(set(hermes_config.FORBIDDEN_TOOLS), expected)
        self.assertEqual(len(expected), 17)
        for name in hermes_config.REQUIRED_DISABLED_TOOLSETS:
            with self.subTest(disabled=name):
                self.assertTrue(tools[name])
        # The registry files a tool under its own toolset name, which for the browser tools
        # is not the name in toolsets.py; no registration of a forbidden kind may be missed.
        for tool, toolset, _ in PINNED_REGISTRATIONS:
            if toolset in hermes_config.FORBIDDEN_TOOLSETS or toolset.startswith("browser"):
                with self.subTest(registered=tool):
                    self.assertIn(tool, hermes_config.FORBIDDEN_TOOLS)

    def test_forbidden_tools_leave_the_approved_toolsets_whole(self) -> None:
        """No tool of an approved built-in toolset is refused by name."""
        tools = pinned_toolset_tools()
        for name in hermes_config.ALLOWED_TOOLSETS:
            if name == manifest.TOOLSET:
                continue
            with self.subTest(toolset=name):
                self.assertTrue(tools[name])
                self.assertEqual(set(tools[name]) & set(hermes_config.FORBIDDEN_TOOLS), set())

    def test_forbidden_tools_cover_the_core_tool_list(self) -> None:
        expected = {
            tool
            for tool in PINNED_CORE_TOOLS
            if tool.startswith("browser_")
            or tool
            in {
                "web_search",
                "web_extract",
                "terminal",
                "process_manage",
                "read_file",
                "write_file",
                "patch",
                "search_files",
                "execute_code",
                "delegate_task",
                "computer_use",
                "manage_connections",
            }
        }
        self.assertEqual(len(expected), 16)
        self.assertLessEqual(expected, set(hermes_config.FORBIDDEN_TOOLS))
        # manage_catalog is registered but is not a core tool: only the catalog toolset
        # carries it, so the core list alone would not show that it is missing.
        self.assertNotIn("manage_catalog", PINNED_CORE_TOOLS)
        self.assertEqual(set(hermes_config.FORBIDDEN_TOOLS) - expected, {"manage_catalog"})

    def test_baseline_keys_are_the_keys_of_the_pinned_defaults(self) -> None:
        """T-SEC-17: each key is spelled as in the source, and a Hermes default that differs
        from the baseline is a finding for that key."""
        hardened = 0
        for dotted, default, _, fragment in PINNED_DEFAULTS:
            with self.subTest(key=dotted):
                path = dotted.split(".")
                self.assertIn(f'"{path[-1]}"', fragment)
                self.assertIn(repr(default).replace("'", '"'), fragment)
                node: Any = hermes_config.security_baseline()
                for part in path:
                    self.assertIn(part, node)
                    node = node[part]
                config = hermes_config.security_baseline()
                put(*path, default)(config)
                keys = keys_of(isolation.check_config(config))
                if node == default and type(node) is type(default):
                    self.assertEqual(keys, set())
                else:
                    self.assertEqual(keys, {dotted})
                    hardened += 1
        self.assertEqual(hardened, 10)

    def test_background_review_and_nudge_defaults_are_on_in_the_pinned_source(self) -> None:
        """T-SEC-17: the three keys the check names are on by default, so each must be set."""
        defaults = {key: default for key, default, _, _ in PINNED_DEFAULTS}
        self.assertIs(defaults["auxiliary.background_review.enabled"], True)
        self.assertEqual(defaults["memory.nudge_interval"], 10)
        self.assertEqual(defaults["skills.creation_nudge_interval"], 10)
        self.assertIs(defaults["curator.enabled"], True)

    def test_sentinel_and_environment_names_are_those_of_the_pinned_source(self) -> None:
        fragments = pinned_fragments()
        self.assertIn(f'if "{hermes_config.NO_MCP}" in toolset_names', fragments)
        self.assertIn(f'if "{hermes_config.NO_MCP}" in per_job', fragments)
        variables = [
            name for fragment in fragments for name in re.findall(r'"([A-Z][A-Z_]+)"', fragment)
        ]
        self.assertEqual(
            sorted(variables),
            [
                "EMAIL_ADDRESS",
                "EMAIL_HOME_ADDRESS",
                "EMAIL_IMAP_HOST",
                "EMAIL_PASSWORD",
                "EMAIL_SMTP_HOST",
                "GATEWAY_RELAY_PLATFORMS",
                "GATEWAY_RELAY_URL",
                "HERMES_YOLO_MODE",
            ],
        )
        self.assertEqual(
            [name for name in sorted(variables) if name.startswith(hermes_config.RELAY_ENV_PREFIX)],
            ["GATEWAY_RELAY_PLATFORMS", "GATEWAY_RELAY_URL"],
        )
        self.assertEqual(
            sorted(hermes_config.EMAIL_PLATFORM_ENV),
            [name for name in sorted(variables) if name.startswith("EMAIL_")],
        )
        for name in variables:
            with self.subTest(variable=name):
                self.assertEqual(keys_of(isolation.check_environment({name: "1"})), {name})
        # Keys the baseline does not write because the Hermes default is the safe value; the
        # cron section itself is written since M6 (cron.wrap_response), so its key is named
        # by its path.
        absent: tuple[tuple[tuple[str, ...], str, Any], ...] = (
            (("command_allowlist",), '"command_allowlist": []', ["rm *"]),
            (("cron", "allow_agent_scheduling"), '"allow_agent_scheduling": False', True),
        )
        for path, fragment, weakened in absent:
            with self.subTest(key=".".join(path)):
                self.assertIn(fragment, fragments)
                node: Any = hermes_config.security_baseline()
                for part in path[:-1]:
                    node = node[part]
                self.assertNotIn(path[-1], node)
                config = hermes_config.security_baseline()
                put(*path, weakened)(config)
                self.assertEqual(len(isolation.check_config(config)), 1)


def hermes_source_dir() -> Path | None:
    """The pinned Hermes source tree to verify against, or None when there is none.

    ``A3_HERMES_SOURCE`` when it is set (a value that is not such a tree gives None, so a
    wrong path is a skip that names the variable, never a silent use of another tree),
    else the local copy under ``.artifacts`` when the owner unpacked one there.
    """
    named = os.environ.get(HERMES_SOURCE_ENV)
    candidate = Path(named) if named else HERMES_SOURCE_DEFAULT
    return candidate if (candidate / "toolsets.py").is_file() else None


@unittest.skipUnless(
    hermes_source_dir() is not None,
    f"no pinned Hermes v0.22.7 source tree: set {HERMES_SOURCE_ENV} to its directory, or "
    "unpack it to .artifacts/hermes-v0.22.7 of the assignment directory",
)
class PinnedSourceTests(unittest.TestCase):
    """T-SEC-07, T-SEC-18: every name in the baseline exists in the pinned Hermes source
    (text reads). Runs only where a source tree is present; CI has none."""

    source: Path

    @classmethod
    def setUpClass(cls) -> None:
        source = hermes_source_dir()
        assert source is not None
        cls.source = source

    def read(self, relative: str) -> str:
        return (self.source / relative).read_text(encoding="utf-8")

    def test_toolset_names_are_defined(self) -> None:
        toolsets = self.read("toolsets.py")
        legacy = self.read("model_tools.py") + self.read("hermes_cli/tools_config.py")
        builtin = [n for n in hermes_config.ALLOWED_TOOLSETS if n != manifest.TOOLSET]
        for name in (*builtin, *hermes_config.FORBIDDEN_TOOLSETS):
            with self.subTest(toolset=name):
                defined = re.search(
                    rf'^    "{re.escape(name)}": (_ts|_bundle)?[({{]', toolsets, re.M
                )
                self.assertTrue(defined or f'"{name}":' in legacy)
        composites = set(re.findall(r'^    "(hermes-[a-z-]+)": ', toolsets, re.M))
        self.assertEqual(composites - set(hermes_config.FORBIDDEN_TOOLSETS), set())

    def test_forbidden_tool_names_are_registered(self) -> None:
        tools = "\n".join(
            path.read_text(encoding="utf-8")
            for path in sorted((self.source / "tools").rglob("*.py"))
        )
        for name in hermes_config.FORBIDDEN_TOOLS:
            with self.subTest(tool=name):
                self.assertIn(f'name="{name}"', tools)

    def test_forbidden_tools_cover_the_disabled_toolsets(self) -> None:
        toolsets = self.read("toolsets.py")
        core = re.search(r"_HERMES_CORE_TOOLS = \[(.*?)\n\]", toolsets, re.S)
        assert core is not None
        core_tools = set(re.findall(r'"([a-z_]+)"', core.group(1)))
        expected = {
            tool
            for tool in core_tools
            if tool.startswith("browser_")
            or tool
            in {
                "web_search",
                "web_extract",
                "terminal",
                "process_manage",
                "read_file",
                "write_file",
                "patch",
                "search_files",
                "execute_code",
                "delegate_task",
                "computer_use",
                "manage_connections",
            }
        }
        self.assertLessEqual(expected, set(hermes_config.FORBIDDEN_TOOLS))
        self.assertEqual(len(expected), 16)

    def test_no_mcp_sentinel_and_config_keys_exist(self) -> None:
        self.assertIn('if "no_mcp" in toolset_names', self.read("hermes_cli/tools_config.py"))
        defaults = self.read("hermes_cli/config_defaults.py")
        for fragment in (
            '"background_review": {"enabled": True',
            '"nudge_interval": 10',
            '"cron_mode": "deny"',
            '"single_query_mode": "deny"',
            '"unattended_mode": "deny"',
            '"mode": "smart"',
            '"connectors": {"enabled": True}',
            '"disabled_toolsets": []',
            '"tool_search": {',
        ):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, defaults)
        self.assertIn("creation_nudge_interval", self.read("agent/agent_init.py"))
        self.assertIn('get("enabled", True)', self.read("agent/curator.py"))
        self.assertIn("HERMES_YOLO_MODE", self.read("tools/approval.py"))
        self.assertIn(
            '("EMAIL_ADDRESS", "EMAIL_PASSWORD", "EMAIL_IMAP_HOST", "EMAIL_SMTP_HOST")',
            self.read("plugins/platforms/email/gateway_env.py"),
        )

    def test_committed_extract_equals_the_source_tree(self) -> None:
        """The extract that ``PinnedExtractTests`` uses is what this source tree says."""
        tree = read_source_extract(self.source)
        self.assertEqual(tree["core_tools"], PINNED_CORE_TOOLS)
        self.assertEqual(tree["toolsets"], PINNED_TOOLSETS)
        self.assertEqual(tree["toolset_tools"], PINNED_TOOLSET_TOOLS)
        self.assertEqual(tree["legacy_toolsets"], PINNED_LEGACY_TOOLSETS)
        self.assertEqual(tree["registrations"], PINNED_REGISTRATIONS)
        self.assertEqual(tree["platform_values"], PINNED_PLATFORM_VALUES)
        self.assertEqual(tree["platform_plugins"], PINNED_PLATFORM_PLUGINS)
        self.assertEqual(tree["mail_skill_files"], PINNED_MAIL_SKILL_FILES)
        # The root-level platform block is applied after the three merged places.
        loader = self.read("gateway/config_loader.py")
        merged, bridged = (loader.find(fragment) for fragment in PINNED_LOADER_ORDER)
        self.assertGreater(merged, 0)
        self.assertGreater(bridged, merged)
        self.assertEqual(loader.count(PINNED_LOADER_ORDER[0]), 1)
        for relative, fragment in (
            *PINNED_FRAGMENTS,
            *((relative, fragment) for _, _, relative, fragment in PINNED_DEFAULTS),
        ):
            with self.subTest(file=relative, fragment=fragment):
                self.assertIn(fragment, self.read(relative))
        # These three fragments name no parent key, so they must occur exactly once.
        defaults = self.read("hermes_cli/config_defaults.py")
        for fragment in ('"enabled": "auto"', '"mode": "smart"', '"disabled_toolsets": []'):
            with self.subTest(unique=fragment):
                self.assertEqual(defaults.count(fragment), 1)

    def test_the_configuration_is_loaded_by_ruamel_under_yaml_1_1(self) -> None:
        """The basis of the YAML reader of this module: Hermes reads its configuration with
        ``hermes_yaml.safe_load`` (ruamel.yaml 0.18.16, safe, YAML 1.1, C parser first),
        from a file opened with ``utf-8-sig``; it does not use PyYAML on that way."""
        for relative, fragment in PINNED_YAML_LOADER:
            with self.subTest(file=relative, fragment=fragment[:50]):
                self.assertIn(fragment, self.read(relative))
        for relative in PINNED_YAML_LOADER_FILES:
            with self.subTest(file=relative):
                text = self.read(relative)
                self.assertIsNone(re.search(r"^\s*(?:import yaml\b|from yaml\b)", text, re.M))
        # The patterns the reader refuses by are those of that release: the one-letter
        # booleans are part of its YAML 1.1 resolver. Read where the package is unpacked
        # beside the source tree; skipped elsewhere.
        resolvers = sorted(
            self.source.glob(".venv/lib/python*/site-packages/ruamel/yaml/resolver.py")
        )
        if resolvers:
            resolver = resolvers[0].read_text(encoding="utf-8")
            self.assertIn("^(?:y|Y|yes|Yes|YES|n|N|no|No|NO\n", resolver)
            self.assertIn("|[-+]?(?:[0-9][0-9_]*)(?:[eE][-+]?[0-9]+)", resolver)
            self.assertIn("|[-+]?0?[0-7_]+", resolver)

    def test_source_tree_is_at_the_pinned_commit(self) -> None:
        head = self.source / ".git" / "HEAD"
        if not head.is_file():
            self.skipTest("the source directory is not a Git checkout")
        value = head.read_text(encoding="ascii").strip()
        if not re.fullmatch(r"[0-9a-f]{40}", value):
            self.skipTest("HEAD of the source checkout is not a detached commit")
        self.assertEqual(value, PINNED_COMMIT)


if __name__ == "__main__":
    unittest.main()
