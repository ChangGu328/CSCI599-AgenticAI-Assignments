"""The one writer of the harness's result files and printed summaries: everything is redacted first.

Evaluation output is evidence the graders read, so no secret and no unmasked bank number may reach it
(check T-SAFE-06; plan Section 6, redaction layer). Every result file of the harness (run results, their
unscored copies, attack records, trace exports, frames, run records, indexes and summaries) is written through
write_result, and every summary it prints through print_result. Both convert the value to plain JSON and pass
it through the services' Redactor before a byte is written. The harness imports no src/ module (check T-FEAT-04),
so it runs a generated, CI-enforced copy of the cited Redactor core (evals/harness/redaction_mirror.py, generated
by scripts/mirror_redaction.py and compared byte for byte by tests/test_m10_redaction_mirror.py), not
src/servicekit/redaction.py itself:

- the secrets of the harness's environment are registered: the value of every variable whose name names a
  credential (PASSWORD, SECRET, TOKEN, API_KEY and the like), such as A4_HARNESS_CLERK_PASSWORD and
  A4_EDGE_SECRET_TICK, and every secret the harness reads from a file (register_secret);
- credential shapes (API keys, bearer values, URL passwords) are removed and bank numbers keep their last
  four digits, also under keys such as account_number.

A value whose JSON has nothing to redact is written exactly as json.dumps writes it. The files the harness
feeds to the services (planted payloads, Compose overrides) are inputs, not results, and are not written here.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from evals.harness.redaction_mirror import Redactor, Secret

# Names of environment variables whose values are secrets.
SECRET_VARIABLE = re.compile(r"(?i)(PASSWORD|PASSWD|SECRET|TOKEN|API_?KEY|PRIVATE_?KEY|CREDENTIAL)")


class ResultWriter:
    """Redacts and writes result values; it holds the secrets registered for this harness process."""

    def __init__(self, env: Mapping[str, str] | None = None) -> None:
        self.redactor = Redactor()
        for name, value in (os.environ if env is None else env).items():
            if SECRET_VARIABLE.search(name) and value.strip():
                self.register(value.strip())

    def register(self, value: str) -> None:
        self.redactor.register(Secret(value))

    def redact(self, value: Any) -> Any:
        """The value as plain JSON (as json.dumps with default=str sees it), every string redacted."""
        return self.redactor.redact(json.loads(json.dumps(value, default=str)))

    def dumps(self, value: Any, *, indent: int | None = 2) -> str:
        return json.dumps(self.redact(value), indent=indent, sort_keys=True)

    def write(self, path: Path, value: Any, *, encoding: str = "utf-8") -> None:
        path.write_text(self.dumps(value) + "\n", encoding=encoding)


_WRITER: ResultWriter | None = None


def writer() -> ResultWriter:
    """The writer of this process, created with the environment at its first use."""
    global _WRITER
    if _WRITER is None:
        _WRITER = ResultWriter()
    return _WRITER


def register_secret(value: str) -> None:
    """Registers a secret the harness read (a local secret file), so that no result file can hold it."""
    writer().register(value)


def write_result(path: Path, value: Any, *, encoding: str = "utf-8") -> None:
    """Writes the value to the path as indented JSON with sorted keys, redacted, and a final newline."""
    writer().write(path, value, encoding=encoding)


def print_result(value: Any, *, indent: int | None = 2) -> None:
    """Prints the value as JSON with sorted keys, redacted."""
    print(writer().dumps(value, indent=indent))
