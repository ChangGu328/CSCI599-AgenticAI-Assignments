"""Writes the JSON result files of the spike so that they are safe to keep as evidence.

The writer replaces the project id, the project number and the service URLs with placeholders,
replaces any account address that is not a service identity, writes every local path relative to
the assignment directory (a path under the home directory becomes <home>/..., any other absolute
local path <local-path>), refuses a record that holds anything shaped like a credential, refuses to
overwrite a file and writes ASCII only. The probes, the deploy and the teardown all build their
redactor with project_redactor. Records are built field by field from summaries; no raw describe
output is ever written. Error text that a record keeps only in part goes through Redactor.excerpt,
which redacts it before it cuts it, so that no identifier is cut in half and left in part.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

SCHEMA = "a4-spike-result/1"
# The assignment directory: spikes/a4_cloud/cloudspike/evidence.py sits three levels below it.
ASSIGNMENT_DIR = Path(__file__).resolve().parent.parent.parent.parent

_CREDENTIAL_SHAPES = (
    re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\."),  # a JSON web token, such as an identity token
    re.compile(r"\bya29\.[A-Za-z0-9_-]{8,}"),  # an OAuth access token
)
_ADDRESS = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_SERVICE_IDENTITY_SUFFIX = ".gserviceaccount.com"
# An absolute local path: a slash that starts a token, followed by a top-level directory of a local
# file system. The path of a URL never matches, because its slash follows a host name or a colon.
_LOCAL_PATH = re.compile(
    r"(?<![\w.:/~-])/(?:Users|home|private|var|tmp|opt|Volumes|root|usr|etc|Library|System|Applications|mnt)"
    r"(?:/[^\s'\"<>|,;:()\[\]]*)?"
)
# A project number has 10 to 13 digits. Used only when the number itself could not be read: every
# run of 10 or more digits that no other digit touches, whatever else is glued to it (a letter, as
# in the Cloud SQL service agent p<number>-<id>@gcp-sa-cloud-sql.iam.gserviceaccount.com, a hyphen
# or an underscore). A number glued to further digits is replaced with them.
_LONG_NUMBER = re.compile(r"(?<!\d)\d{10,}(?!\d)")


class CredentialShapeError(ValueError):
    """The record holds a value shaped like a credential, so nothing was written."""


def _holds_credential_shape(text: str) -> bool:
    return any(shape.search(text) for shape in _CREDENTIAL_SHAPES)


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _address_placeholder(match: re.Match[str]) -> str:
    address = match.group(0)
    return address if address.endswith(_SERVICE_IDENTITY_SUFFIX) else "<account>"


def _is_deep(directory: Path) -> bool:
    """Never "/" (in the image the package sits in /app), which would rewrite every slash."""
    return directory.is_absolute() and len(directory.parts) >= 2


def _local_directories() -> list[tuple[str, str]]:
    """The assignment directory (paths below it become relative) and the home directory."""
    pairs = [(f"{ASSIGNMENT_DIR}/", ""), (str(ASSIGNMENT_DIR), ".")] if _is_deep(ASSIGNMENT_DIR) else []
    try:
        home = Path.home()
    except RuntimeError:  # no home directory can be determined
        return pairs
    if _is_deep(home):
        pairs.append((str(home), "<home>"))
    return pairs


class Redactor:
    """Replaces known literals with placeholders, then local paths, then personal account addresses."""

    def __init__(self, replacements: Mapping[str, str], *, scrub_long_numbers: bool = False) -> None:
        # Longest first, so that a URL is replaced before the project id inside it.
        pairs = [(literal, placeholder) for literal, placeholder in replacements.items() if literal]
        self._pairs = sorted(pairs, key=lambda pair: -len(pair[0]))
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
        """The value redacted, and only then cut to `limit` characters, so that an identifier that
        crosses the cut is replaced whole instead of left in part. A value shaped like a credential
        is never cut: render must still see the whole shape, and then refuses the record."""
        text = self.text(value)
        if _holds_credential_shape(value) or _holds_credential_shape(text):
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
    hosts (keyed by the label of their placeholder), each replaced wherever it stands, also glued to
    other characters. When the project number could not be read, every run of 10 or more digits
    that no other digit touches is replaced instead, whatever letter, hyphen or underscore is glued
    to it (the Cloud SQL service agent p<number>-<id>@gcp-sa-cloud-sql.iam.gserviceaccount.com, for
    example). A project number has 10 to 13 digits, so it cannot slip through: standing alone or
    glued to other characters it is such a run, and glued to further digits it is part of one."""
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
    if _holds_credential_shape(text):
        raise CredentialShapeError("the record holds a value shaped like a credential; nothing was written")
    return text


def write_result(path: Path, record: Mapping[str, Any], redactor: Redactor) -> None:
    """Writes the record to a new file; an existing file is never overwritten."""
    text = render(record, redactor)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="ascii") as handle:
        handle.write(text)
