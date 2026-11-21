"""A failure is described without local paths: relative to the output directory inside it, else [local path].

Every path here is built at run time from a temporary directory or the home directory, so no file
holds a path of this machine.
"""

import errno
import tempfile
from pathlib import Path

from ..keys import REDACTED, Redactor, Secret
from ..localpaths import LOCAL_PATH, LocalPaths
from .fakes import CLAUDE_URL, SENTINEL_ANTHROPIC, OfflineTestCase


class UnreadableError(Exception):
    """Test double of an exception whose text cannot be built."""

    def __str__(self) -> str:
        raise RuntimeError("no text")


class LocalPathsTest(OfflineTestCase):
    def setUp(self) -> None:
        super().setUp()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.out_dir = self.root / "run"
        self.out_dir.mkdir()
        self.redact = Redactor([Secret(SENTINEL_ANTHROPIC)], self.out_dir)

    def test_a_file_inside_the_output_directory_is_shown_relative_to_it(self) -> None:
        moved = IsADirectoryError(
            errno.EISDIR,
            "Is a directory",
            str(self.out_dir / ".x.json.0a1b.partial"),
            None,
            str(self.out_dir / "x.json"),
        )
        expected = f"IsADirectoryError: [Errno {errno.EISDIR}] Is a directory: '.x.json.0a1b.partial' -> 'x.json'"
        self.assertEqual(self.redact.describe(moved), expected)
        denied = PermissionError(errno.EACCES, "Permission denied", str(self.out_dir))
        self.assertEqual(
            self.redact.describe(denied), f"PermissionError: [Errno {errno.EACCES}] Permission denied: '.'"
        )
        written = RuntimeError(f"cannot write {self.out_dir / 'x.json'} (disk full)")
        self.assertEqual(self.redact.describe(written), "RuntimeError: cannot write x.json (disk full)")

    def test_a_relative_output_directory_and_one_reached_through_a_link_are_recognized(self) -> None:
        relative = Path("artifacts") / "run"
        missing = FileNotFoundError(errno.ENOENT, "No such file or directory", str(relative / "x.json"))
        expected = f"FileNotFoundError: [Errno {errno.ENOENT}] No such file or directory: 'x.json'"
        self.assertEqual(Redactor([], relative).describe(missing), expected)
        link = self.root / "link"
        link.symlink_to(self.out_dir, target_is_directory=True)
        resolved = FileNotFoundError(errno.ENOENT, "No such file or directory", str(self.out_dir.resolve() / "x.json"))
        self.assertEqual(Redactor([], link).describe(resolved), expected)

    def test_any_other_path_is_a_placeholder_and_a_url_is_kept(self) -> None:
        elsewhere = self.root / "elsewhere" / "notes.txt"
        failure = RuntimeError(f"cannot open {elsewhere}: denied; see {CLAUDE_URL}/v1/messages")
        expected = f"RuntimeError: cannot open {LOCAL_PATH}: denied; see {CLAUDE_URL}/v1/messages"
        self.assertEqual(self.redact.describe(failure), expected)
        missing = FileNotFoundError(errno.ENOENT, "No such file or directory", str(elsewhere))
        self.assertEqual(
            self.redact.describe(missing),
            f"FileNotFoundError: [Errno {errno.ENOENT}] No such file or directory: '{LOCAL_PATH}'",
        )

    def test_the_home_directory_never_shows(self) -> None:
        home = str(self.root / "home" / "someone")
        paths = LocalPaths(self.out_dir, homes=[home])
        for text in (f"at {home}", f"x={home}/notes.txt", f"file://{home}/notes.txt", f"prefix{home}/notes.txt"):
            with self.subTest(text):
                self.assertNotIn(home, paths.scrub(text))
                self.assertIn(LOCAL_PATH, paths.scrub(text))
        real_home = Path.home()
        self.assertNotIn(str(real_home), self.redact.describe(RuntimeError(f"bad file {real_home / 'notes.txt'}")))

    def test_an_output_directory_that_holds_a_home_directory_shows_nothing_relative(self) -> None:
        home = self.root / "home" / "someone"
        paths = LocalPaths(self.root, homes=[str(home)])
        self.assertEqual(paths.place(str(home / "notes.txt")), LOCAL_PATH)
        self.assertEqual(paths.place(str(self.root / "x.json")), LOCAL_PATH)

    def test_key_values_are_redacted_as_well(self) -> None:
        failure = RuntimeError(f"{SENTINEL_ANTHROPIC} refused at {self.root / 'keys.env'}")
        self.assertEqual(self.redact.describe(failure), f"RuntimeError: {REDACTED} refused at {LOCAL_PATH}")

    def test_every_exception_is_described_even_without_a_readable_message(self) -> None:
        self.assertEqual(self.redact.describe(KeyboardInterrupt()), "KeyboardInterrupt")
        self.assertEqual(self.redact.describe(UnreadableError()), "UnreadableError: (its message could not be read)")
        full = OSError(errno.ENOSPC, "No space left on device")
        self.assertEqual(self.redact.describe(full), f"OSError: [Errno {errno.ENOSPC}] No space left on device")
        descriptor = OSError(errno.EBADF, "Bad file descriptor", 7)
        self.assertEqual(self.redact.describe(descriptor), f"OSError: [Errno {errno.EBADF}] Bad file descriptor: 7")
