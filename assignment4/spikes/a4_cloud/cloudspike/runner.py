"""Runs local commands (gcloud, uv) for the deploy and teardown scripts and the probe clients.

This module captures standard output and standard error and never echoes them: some commands print
a credential (an access token, an identity token, a secret value) that the caller keeps in memory
only. Prompts are disabled, so a command that would ask a question fails instead of waiting. A
runner can be given a working directory, so that the commands name local paths relative to it and
no absolute local path enters a command line, a printed plan or a record.

When a command cannot run to its end (it is not found, cannot be executed or exceeds the time
limit), the runner makes up the outcome itself, with its own message and the exit status a shell
gives such a command. Outcome.ran tells such an outcome from the answer of a command that ran.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

# Above the 3600-second wait of `gcloud sql instances create`, the longest step.
COMMAND_TIMEOUT_SECONDS = 4000

# The exit statuses by which a shell reports a command that did not run to its end: a time limit
# stopped it (124), it could not be executed (126) or it was not found (127).
TIMED_OUT = 124
NOT_EXECUTABLE = 126
NOT_FOUND = 127
NOT_RUN_STATUSES = frozenset({TIMED_OUT, NOT_EXECUTABLE, NOT_FOUND})
# The messages of the outcomes that the runner makes up, which no command prints itself.
_RUNNER_MESSAGE = re.compile(r"command not found: \S+|timed out after \d+ seconds|could not run \S+: \w+")


@dataclass(frozen=True)
class Outcome:
    returncode: int
    stdout: str
    stderr: str
    synthesized: bool = False  # made up by the runner: the command did not run to its end

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    @property
    def ran(self) -> bool:
        """Whether the command ran to its end, so that its exit status and output are its own answer.

        False for an outcome the runner made up, for an exit status by which a shell reports a
        command that it could not find or execute or that a time limit stopped, and for standard
        error that is one of the runner's own messages, whatever the exit status."""
        return (
            not self.synthesized
            and self.returncode not in NOT_RUN_STATUSES
            and _RUNNER_MESSAGE.fullmatch(self.stderr.strip()) is None
        )

    def error_tail(self, lines: int = 12) -> str:
        """The last lines of standard error, for a message about a failed command."""
        return "\n".join(self.stderr.strip().splitlines()[-lines:])


class Runner(Protocol):
    def run(self, argv: Sequence[str], *, stdin: str | None = None) -> Outcome: ...


class SubprocessRunner:
    """The live runner. Tests use a fake with the same method instead."""

    def __init__(self, cwd: Path | None = None) -> None:
        self.cwd = cwd  # where relative paths in the commands are resolved; None keeps the caller's

    def run(self, argv: Sequence[str], *, stdin: str | None = None) -> Outcome:
        env = {**os.environ, "CLOUDSDK_CORE_DISABLE_PROMPTS": "1"}
        command = list(argv)
        try:
            if stdin is None:
                completed = subprocess.run(
                    command,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    check=False,
                    env=env,
                    cwd=self.cwd,
                    timeout=COMMAND_TIMEOUT_SECONDS,
                )
            else:
                completed = subprocess.run(
                    command,
                    input=stdin,
                    capture_output=True,
                    text=True,
                    check=False,
                    env=env,
                    cwd=self.cwd,
                    timeout=COMMAND_TIMEOUT_SECONDS,
                )
        except FileNotFoundError:
            return not_run(NOT_FOUND, f"command not found: {command[0]}")
        except subprocess.TimeoutExpired:
            return not_run(TIMED_OUT, f"timed out after {COMMAND_TIMEOUT_SECONDS} seconds")
        except OSError as error:  # for example a command that is not executable
            return not_run(NOT_EXECUTABLE, f"could not run {command[0]}: {type(error).__name__}")
        return Outcome(completed.returncode, completed.stdout, completed.stderr)


def not_run(status: int, message: str) -> Outcome:
    """An outcome the runner makes up for a command that did not run to its end."""
    return Outcome(status, "", message, synthesized=True)


def shown(argv: Sequence[str]) -> str:
    """A command as a shell would read it, for printing."""
    return shlex.join(argv)
