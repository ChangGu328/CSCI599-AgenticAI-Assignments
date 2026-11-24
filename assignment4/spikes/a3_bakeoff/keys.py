"""Model keys, read at run time only, from the process environment or from a dotenv-style file.

Every route authenticates with an API key (ADR 0036): ANTHROPIC_API_KEY for the Claude API and
GEMINI_API_KEY for the Gemini API. Only the variables that the selected candidates need are read,
and only names in KEY_VARIABLES can be read at all. A value is never printed, logged or stored:
Secret keeps it out of every repr and str, and Redactor removes it from any text before the harness
prints or records that text. The Redactor also describes a failure without the local paths its text
may name (localpaths.py).
"""

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .config import ConfigError
from .localpaths import LocalPaths

KEY_VARIABLES = ("ANTHROPIC_API_KEY", "GEMINI_API_KEY")
REDACTED = "[redacted]"


class Secret:
    """A key value that never shows in a repr, a str or a format string."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        """The value itself, for the client library and nothing else."""
        return self._value

    def __repr__(self) -> str:
        return f"Secret({REDACTED!r})"

    def __str__(self) -> str:
        return self.__repr__()


@dataclass(frozen=True)
class FoundKey:
    secret: Secret
    source: Literal["environment", "env file"]


def load_keys(names: Collection[str], environ: Mapping[str, str], env_file: Path | None) -> dict[str, FoundKey]:
    """The named variables that hold a value; a variable set in env_file wins over the environment.

    A name that is not in KEY_VARIABLES is a programming error. An unreadable env_file is a
    ConfigError whose message never quotes the file's content.
    """
    unknown = sorted(set(names) - set(KEY_VARIABLES))
    if unknown:
        raise ValueError(f"not a model key variable: {', '.join(unknown)}")
    from_file = read_env_file(env_file, names) if env_file is not None else {}
    found: dict[str, FoundKey] = {}
    for name in names:
        if from_file.get(name):
            found[name] = FoundKey(Secret(from_file[name]), "env file")
        elif environ.get(name):
            found[name] = FoundKey(Secret(environ[name]), "environment")
    return found


def read_env_file(path: Path, wanted: Collection[str]) -> dict[str, str]:
    """The wanted variables of a dotenv-style file; every other line is skipped.

    A line reads NAME=VALUE, optionally after "export ". Lines without "=" and lines whose name is
    not wanted, comments included, are skipped. A value in matching single or double quotes loses
    the quotes; an unquoted value ends before " #".
    """
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise ConfigError(f"cannot read the env file {path}: it is not UTF-8 text") from None
    except OSError as error:
        raise ConfigError(f"cannot read the env file {path}: {error.strerror}") from None
    values: dict[str, str] = {}
    for line in text.splitlines():
        name, separator, raw = line.strip().removeprefix("export ").partition("=")
        if separator and name.strip() in wanted:
            values[name.strip()] = _unquote(raw.strip())
    return values


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value.split(" #", 1)[0].rstrip()


class Redactor:
    """Replaces every known key value in a text with [redacted].

    describe() writes a failure for a record or a message: key values redacted, and no local path
    (localpaths.LocalPaths): a path inside out_dir, the output directory, is shown relative to it,
    any other path as [local path], and the home directory never shows.
    """

    def __init__(self, secrets: Iterable[Secret], out_dir: Path | None = None) -> None:
        values = {secret.reveal() for secret in secrets}
        self._values = sorted((value for value in values if value), key=len, reverse=True)
        self._paths = LocalPaths(out_dir)

    def __call__(self, text: str) -> str:
        for value in self._values:
            text = text.replace(value, REDACTED)
        return text

    def describe(self, failure: BaseException) -> str:
        """The exception as "Type: message", or its type alone when it has no message, fit for a record."""
        try:
            message = self._paths.message(failure)
        except Exception:  # a message that cannot even be built still leaves the type to report
            message = "(its message could not be read)"
        name = type(failure).__name__
        return self._paths.scrub(self(f"{name}: {message}" if message else name))
