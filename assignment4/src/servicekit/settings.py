"""Configuration read from the environment, with every problem collected instead of raised.

A missing or malformed value never stops a service: the setting falls back to a safe default or is
marked absent, the problem is listed on the health endpoint, and the service answers what it still
can (owner priority 4, degrade and report). Limit values are read only within ranges fixed in code;
an out-of-range value is clamped and the clamp is reported (plan Section 6). Secret values stay out
of every repr, str and log line.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path

REDACTED = "[redacted]"


class Secret:
    """A secret value that never shows in a repr, a str or a format string."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        """The value itself, for the client that needs it and nothing else."""
        return self._value

    def __repr__(self) -> str:
        return f"Secret({REDACTED!r})"

    def __str__(self) -> str:
        return self.__repr__()

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Secret) and other._value == self._value

    def __hash__(self) -> int:
        return hash(self._value)


@dataclass
class Problems:
    """The configuration problems of one service, in the order they were found."""

    items: list[str] = field(default_factory=list)

    def add(self, text: str) -> None:
        if text not in self.items:
            self.items.append(text)


@dataclass(frozen=True)
class Limit:
    """An integer setting with a default and a range fixed in code."""

    name: str
    default: int
    low: int
    high: int

    def read(self, env: Mapping[str, str], problems: Problems) -> int:
        raw = env.get(self.name, "").strip()
        if not raw:
            return self.default
        try:
            value = int(raw)
        except ValueError:
            problems.add(f"{self.name} is not an integer; using {self.default:,}")
            return self.default
        if value < self.low:
            problems.add(f"{self.name} is below {self.low:,}; clamped to {self.low:,}")
            return self.low
        if value > self.high:
            problems.add(f"{self.name} is above {self.high:,}; clamped to {self.high:,}")
            return self.high
        return value


def read_secret(env: Mapping[str, str], name: str, problems: Problems, *, min_length: int = 1) -> Secret | None:
    """The named secret, or None with a problem when it is absent or shorter than min_length."""
    raw = env.get(name, "")
    if not raw:
        problems.add(f"secret {name} is absent")
        return None
    if len(raw) < min_length or raw != raw.strip():
        problems.add(f"secret {name} is malformed")
        return None
    return Secret(raw)


def read_env_file(path: Path, wanted: Collection[str], problems: Problems) -> dict[str, Secret]:
    """The wanted variables of a dotenv-style file, as secrets; every other line is skipped unread.

    A line reads NAME=VALUE, optionally after "export ". A value in matching quotes loses them, and
    an unquoted value ends before " #". The file's content is never quoted in a problem.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        problems.add("the model key file is not UTF-8 text")
        return {}
    except OSError:
        problems.add("the model key file cannot be read")
        return {}
    found: dict[str, Secret] = {}
    for line in text.splitlines():
        stripped = line.strip()
        stripped = stripped.removeprefix("export ").lstrip()
        name, sep, value = stripped.partition("=")
        name = name.strip()
        if not sep or name not in wanted:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        else:
            value = value.split(" #", 1)[0].strip()
        if value:
            found[name] = Secret(value)
    return found
