"""Writes the deploy and teardown records so that they are safe to keep as evidence.

Adapted from the M1 spike's evidence writer. The writer replaces the project id, the project number
and the service URLs and hosts with placeholders, replaces any account address that is not a service
identity, writes local paths relative to the assignment directory (a path under the home directory
becomes <home>/..., any other absolute local path <local-path>), refuses a record that holds anything
shaped like a credential, refuses to overwrite a file and writes ASCII only. When the project number
could not be read, every run of 10 or more digits is replaced instead. Records are built field by
field; no raw describe output is written.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

SCHEMA = "a4-deploy-record/1"
# The assignment directory: deploy/cloud/records.py sits two levels below it.
ASSIGNMENT_DIR = Path(__file__).resolve().parent.parent.parent

_CREDENTIAL_SHAPES = (
    re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\."),  # a JSON web token, such as an identity token
    re.compile(r"\bya29\.[A-Za-z0-9_-]{8,}"),  # an OAuth access token
)
_ADDRESS = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_SERVICE_IDENTITY_SUFFIX = ".gserviceaccount.com"
_LOCAL_PATH = re.compile(
    r"(?<![\w.:/~-])/(?:Users|home|private|var|tmp|opt|Volumes|root|usr|etc|Library|System|Applications|mnt)"
    r"(?:/[^\s'\"<>|,;:()\[\]]*)?"
)
_LONG_NUMBER = re.compile(r"(?<!\d)\d{10,}(?!\d)")


class CredentialShapeError(ValueError):
    """The record holds a value shaped like a credential, so nothing was written."""


def holds_credential_shape(text: str) -> bool:
    return any(shape.search(text) for shape in _CREDENTIAL_SHAPES)


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _address_placeholder(match: re.Match[str]) -> str:
    address = match.group(0)
    return address if address.endswith(_SERVICE_IDENTITY_SUFFIX) else "<account>"


def _is_deep(directory: Path) -> bool:
    return directory.is_absolute() and len(directory.parts) >= 2


def _local_directories() -> list[tuple[str, str]]:
    pairs = [(f"{ASSIGNMENT_DIR}/", ""), (str(ASSIGNMENT_DIR), ".")] if _is_deep(ASSIGNMENT_DIR) else []
    try:
        home = Path.home()
    except RuntimeError:
        return pairs
    if _is_deep(home):
        pairs.append((str(home), "<home>"))
    return pairs


class Redactor:
    """Replaces known literals with placeholders, then local paths, then personal account addresses."""

    def __init__(self, replacements: Mapping[str, str], *, scrub_long_numbers: bool = False) -> None:
        pairs = [(literal, placeholder) for literal, placeholder in replacements.items() if literal]
        self._pairs = sorted(pairs, key=lambda pair: -len(pair[0]))  # a URL before the id inside it
        self._directories = _local_directories()
        self._scrub_long_numbers = scrub_long_numbers

    def text(self, value: str) -> str:
        for literal, placeholder in self._pairs:
            value = value.replace(literal, placeholder)
        for directory, placeholder in self._directories:
            value = value.replace(directory, placeholder)
        value = _LOCAL_PATH.sub("<local-path>", value)
        value = _ADDRESS.sub(_address_placeholder, value)
        if self._scrub_long_numbers:
            value = _LONG_NUMBER.sub("<number>", value)
        return value

    def excerpt(self, value: str, limit: int) -> str:
        """Redacted first and only then cut, so that an identifier across the cut is replaced whole."""
        text = self.text(value)
        if holds_credential_shape(value) or holds_credential_shape(text):
            return text
        return text[:limit]

    def value(self, data: Any) -> Any:
        if isinstance(data, str):
            return self.text(data)
        if isinstance(data, Mapping):
            return {self.text(str(key)): self.value(item) for key, item in data.items()}
        if isinstance(data, list | tuple):
            return [self.value(item) for item in data]
        return data


def project_redactor(project: str, project_number: str | None, urls: Mapping[str, str] | None = None) -> Redactor:
    """The redactor of every record: the project id, the project number and the service URLs and
    hosts (keyed by the label of their placeholder). Without the number, every run of 10 or more
    digits that no other digit touches is replaced instead."""
    replacements = {project: "<project>"}
    if project_number:
        replacements[project_number] = "<project-number>"
    for label, url in (urls or {}).items():
        replacements[url.rstrip("/")] = f"<{label}-url>"
        replacements[urlsplit(url).netloc] = f"<{label}-host>"
    return Redactor(replacements, scrub_long_numbers=not project_number)


def render(record: Mapping[str, Any], redactor: Redactor) -> str:
    """The redacted record as ASCII JSON; raises CredentialShapeError if a credential shape remains."""
    text = json.dumps(redactor.value(record), indent=2, sort_keys=True, ensure_ascii=True, default=str) + "\n"
    if holds_credential_shape(text):
        raise CredentialShapeError("the record holds a value shaped like a credential; nothing was written")
    return text


def write_record(path: Path, record: Mapping[str, Any], redactor: Redactor) -> None:
    """Writes the record to a new file; an existing file is never overwritten."""
    text = render(record, redactor)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="ascii") as handle:
        handle.write(text)
