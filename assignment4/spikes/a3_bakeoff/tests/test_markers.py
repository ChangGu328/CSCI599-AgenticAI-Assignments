"""The marker file on its own: exclusive create, ASCII text, its syncs and what a failed write leaves. No network."""

import errno
import os
import stat
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

from .. import markers as markers_module
from ..markers import IncompleteMarkerError, create_marker, has_marker, marker_path, marker_text
from ..results import PREREGISTRATION_NAME, RESULT_SCHEMA, recorded_spend, write_json
from .fakes import OfflineTestCase

SHA = "a" * 64


class MarkerTest(OfflineTestCase):
    def setUp(self) -> None:
        super().setUp()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.path = marker_path(self.directory, "claude-haiku-5-5")
        self.text = marker_text("claude-haiku-5-5", "2026-11-21T10:00:00Z", SHA)

    def failing_on_call(self, number: int, failure: BaseException) -> tuple[Callable[[int], None], list[int]]:
        """A stand-in for os.fsync that raises failure on its number-th call (from 1) and syncs on every other call;
        the list it returns receives each descriptor it was given."""
        real_fsync = os.fsync
        seen: list[int] = []

        def fsync(descriptor: int) -> None:
            seen.append(descriptor)
            if len(seen) == number:
                raise failure
            real_fsync(descriptor)

        return fsync, seen

    def test_a_marker_is_created_once_and_holds_ascii_text_without_any_local_path(self) -> None:
        self.assertEqual(self.path.name, ".claude-haiku-5-5.started")
        self.assertFalse(self.path.name.endswith(".json"))
        self.assertFalse(has_marker(self.directory, "claude-haiku-5-5"))
        create_marker(self.path, self.text)
        self.assertTrue(has_marker(self.directory, "claude-haiku-5-5"))
        data = self.path.read_bytes()
        self.assertTrue(data.isascii())
        text = data.decode("ascii")
        self.assertEqual(text, self.text)
        for expected in (
            "a run took claude-haiku-5-5 into this directory, and its paid requests may have been sent",
            "started_at: 2026-11-21T10:00:00Z",
            f"preregistration_sha256: {SHA}",
            "only the run that took it writes its result",
        ):
            self.assertIn(expected, text)
        self.assertNotIn(str(self.directory), text)
        self.assertNotIn(str(Path.home()), text)
        with self.assertRaises(FileExistsError):  # exclusive create: a second marker never replaces the first
            create_marker(self.path, marker_text("claude-haiku-5-5", "2026-11-22T00:00:00Z", "b" * 64))
        self.assertEqual(self.path.read_text(encoding="ascii"), self.text)

    def test_anything_at_the_name_of_a_marker_counts_as_one_a_dangling_link_included(self) -> None:
        self.path.symlink_to(self.directory / "nowhere")
        self.assertFalse(self.path.exists())
        self.assertTrue(has_marker(self.directory, "claude-haiku-5-5"))
        with self.assertRaises(FileExistsError):
            create_marker(self.path, self.text)

    def test_a_marker_syncs_its_own_file_first_and_then_its_directory(self) -> None:
        real_fsync = os.fsync
        synced: list[tuple[bool, bool, int]] = []  # per call: a regular file, a directory, its inode

        def recording_fsync(descriptor: int) -> None:
            status = os.fstat(descriptor)
            synced.append((stat.S_ISREG(status.st_mode), stat.S_ISDIR(status.st_mode), status.st_ino))
            real_fsync(descriptor)

        with mock.patch.object(os, "fsync", side_effect=recording_fsync):
            create_marker(self.path, self.text)
        file_inode, directory_inode = self.path.stat().st_ino, self.directory.stat().st_ino
        expected = [(True, False, file_inode)]
        if os.name == "posix":
            expected.append((False, True, directory_inode))
        self.assertEqual(synced, expected)

    def test_a_marker_that_cannot_be_created_leaves_nothing_and_raises_the_failure(self) -> None:
        real_open = os.open

        def no_space_for_the_marker(path: Any, flags: int, mode: int = 0o777, **options: Any) -> int:
            if Path(path) == self.path:
                raise OSError(errno.ENOSPC, "No space left on device", str(path))
            return real_open(path, flags, mode, **options)

        with mock.patch.object(os, "open", side_effect=no_space_for_the_marker), self.assertRaises(OSError) as caught:
            create_marker(self.path, self.text)
        self.assertNotIsInstance(caught.exception, FileExistsError)
        self.assertEqual(caught.exception.errno, errno.ENOSPC)
        self.assertFalse(has_marker(self.directory, "claude-haiku-5-5"))

    def test_a_marker_whose_write_or_sync_fails_stays_and_still_holds_its_name(self) -> None:
        def short_write(descriptor: int, data: bytes) -> int:
            return 1

        file_sync, _ = self.failing_on_call(1, OSError(errno.EIO, "Input/output error"))
        input_output_error = OSError(errno.EIO, "Input/output error")
        for index, (name, target, side_effect, expected) in enumerate(
            (
                ("a full disk", "write", OSError(errno.ENOSPC, "No space left on device"), errno.ENOSPC),
                ("a short write", "write", short_write, errno.EIO),
                ("a failed sync of the file", "fsync", file_sync, errno.EIO),
                ("a failed sync of the directory", "sync_directory", input_output_error, errno.EIO),
            )
        ):
            with self.subTest(name=name):
                candidate_id = f"candidate-{index}"
                path = marker_path(self.directory, candidate_id)
                owner: Any = markers_module if target == "sync_directory" else os
                with (
                    mock.patch.object(owner, target, side_effect=side_effect),
                    self.assertRaises(IncompleteMarkerError) as caught,
                ):
                    create_marker(path, marker_text(candidate_id, "2026-11-21T10:00:00Z", SHA))
                self.assertEqual(caught.exception.failure.errno, expected)
                self.assertTrue(has_marker(self.directory, candidate_id))  # it stays, and holds the candidate
                with self.assertRaises(FileExistsError):
                    create_marker(path, self.text)

    def test_an_interrupt_or_an_exit_request_during_the_write_removes_the_marker(self) -> None:
        for name, target, failure in (
            ("an interrupt during the write", "write", KeyboardInterrupt()),
            ("an interrupt during the file's own sync", "fsync", KeyboardInterrupt()),
            ("an exit request during the sync of the directory", "sync_directory", SystemExit(3)),
        ):
            with self.subTest(name=name):
                if target == "fsync":  # only the first call, which syncs the file; the directory's sync must not come
                    fsync, seen = self.failing_on_call(1, failure)
                    with (
                        mock.patch.object(os, "fsync", side_effect=fsync),
                        mock.patch.object(markers_module, "sync_directory") as directory_sync,
                        self.assertRaises(type(failure)),
                    ):
                        create_marker(self.path, self.text)
                    self.assertEqual(len(seen), 1)
                    directory_sync.assert_not_called()
                else:
                    owner: Any = markers_module if target == "sync_directory" else os
                    with mock.patch.object(owner, target, side_effect=failure), self.assertRaises(type(failure)):
                        create_marker(self.path, self.text)
                self.assertFalse(has_marker(self.directory, "claude-haiku-5-5"))

    def test_markers_and_partial_writes_are_never_read_as_results(self) -> None:
        write_json(self.directory / PREREGISTRATION_NAME, {"schema": "preregistration"})
        document = {
            "schema": RESULT_SCHEMA,
            "candidate": {"id": "claude-haiku-5-5", "provider": "claude_api"},
            "preregistration": {"sha256": SHA},
            "summary": {"cost_usd": 0.25},
        }
        write_json(self.directory / "claude-haiku-5-5.json", document)
        create_marker(self.path, self.text)
        create_marker(marker_path(self.directory, "claude-sonnet-5-5"), self.text)  # a marker without a result
        (self.directory / ".claude-opus-5-5.json.0123456789ab.partial").write_text("{", encoding="ascii")
        self.assertEqual(recorded_spend(self.directory, SHA), {"claude_api": 0.25})
