"""Local paths kept out of what the harness records and prints about a failure.

The text of an exception can name files on this machine, and such a path can hold an account name:
the home directory, or a temporary directory named after the account. When a failure is described
(keys.Redactor.describe), a path inside the output directory is shown relative to it, any other path
as [local path], and the home directory never shows.
"""

import contextlib
import os
import re
from collections.abc import Iterable
from pathlib import Path

LOCAL_PATH = "[local path]"
# What ends a path in running text, and what may stand right before one: white space, control
# characters, quotes, brackets and the separators of a message.
_ENDS = r"\s\x00-\x1f'\"`<>|,;:=()\[\]{}"
# An absolute path in running text: a slash that no path character stands right before, and what follows it.
_ABSOLUTE_PATH = re.compile(rf"(?<![^{_ENDS}])/[^{_ENDS}]+")
# The scheme of a URL that ends right where a match starts, as in https://host/...
_SCHEME = re.compile(r"(?<![A-Za-z0-9+.-])([A-Za-z][A-Za-z0-9+.-]*):\Z")


class LocalPaths:
    """Shows the paths in a failure's text without their place on this machine."""

    def __init__(self, out_dir: Path | None, homes: Iterable[str] | None = None) -> None:
        """out_dir is the output directory; homes are the home directories to keep out (by default this account's)."""
        forms = {form for home in (home_directories() if homes is None else homes) for form in _forms(home)}
        self._homes = sorted(
            (form for form in forms if Path(form).is_absolute() and form != "/"), key=len, reverse=True
        )
        roots = [] if out_dir is None else _forms(os.fspath(out_dir))
        # A directory that holds a home directory would show that home's path inside a relative one.
        self._roots = [
            root
            for root in roots
            if root != "/" and not any(_inside(home, root) not in (None, ".") for home in self._homes)
        ]

    def place(self, path: str) -> str:
        """path relative to the output directory when it is that directory or lies inside it, else [local path]."""
        if not path:
            return path
        for form in _forms(path):
            for root in self._roots:
                inside = _inside(form, root)
                if inside is not None:
                    return inside
        return LOCAL_PATH

    def message(self, failure: BaseException) -> str:
        """The exception's text, with the files that an OSError names placed (see place)."""
        if isinstance(failure, OSError) and failure.filename is not None:
            text = f"[Errno {failure.errno}] {failure.strerror}: {self._file(failure.filename)!r}"
            if failure.filename2 is not None:
                text += f" -> {self._file(failure.filename2)!r}"
            return text
        return str(failure)

    def scrub(self, text: str) -> str:
        """text with every absolute path placed (see place) and every mention of a home directory removed."""
        text = _ABSOLUTE_PATH.sub(self._placed, text)
        for home in self._homes:
            text = re.sub(rf"{re.escape(home)}(?![^/{_ENDS}])[^{_ENDS}]*", LOCAL_PATH, text)
        return text

    def _placed(self, match: re.Match[str]) -> str:
        path = match.group()
        if path.startswith("//"):
            scheme = _SCHEME.search(match.string, max(match.start() - 40, 0), match.start())
            if scheme is not None:  # the authority of a URL such as https://host/..., which names no local file
                return path if scheme.group(1).lower() != "file" else "//" + self.place(path[2:])
        return self.place(path)

    def _file(self, name: object) -> object:
        """A file name that an OSError carries: placed when it is a path, kept when it is a file descriptor."""
        if isinstance(name, str | bytes | os.PathLike):
            return self.place(os.fsdecode(name))
        return name


def home_directories() -> list[str]:
    """This account's home directory, as the environment and the password database give it."""
    homes: list[str] = []
    with contextlib.suppress(RuntimeError, KeyError):
        homes.append(str(Path.home()))
    with contextlib.suppress(ImportError, KeyError, AttributeError):  # the password database exists on POSIX only
        import pwd

        homes.append(pwd.getpwuid(os.getuid()).pw_dir)
    return homes


def _forms(path: str) -> list[str]:
    """path as written, made absolute and with its symbolic links resolved, each normalized, without repeats."""
    forms = [os.path.normpath(path)]
    with contextlib.suppress(OSError, ValueError, RuntimeError):  # no working directory, or a name no file can have
        forms.append(os.path.normpath(Path(path).absolute()))
        forms.append(str(Path(path).resolve()))
    return list(dict.fromkeys(forms))


def _inside(path: str, root: str) -> str | None:
    """path relative to root when it is root or lies inside it, else None; both are normalized."""
    if path == root:
        return "."
    prefix = root.rstrip("/") + "/"
    return path[len(prefix) :] if path.startswith(prefix) else None
