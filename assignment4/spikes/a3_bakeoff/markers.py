"""The marker that holds a candidate in an output directory for the run that created it.

A result file records what a candidate spent, but a run can stop without writing it: a stop that runs no
Python cleanup (SIGKILL, power loss, an interpreter crash) or a result write that fails. The marker closes
that gap, and it decides which run writes a candidate's result. The command line creates it in the output
directory with exclusive create (O_CREAT | O_EXCL): right before the candidate's first paid request (after its
client is built and its admission is final), or right before it writes the result of a candidate that sends no
paid request (one whose client cannot be built for a reason other than a refused environment variable, or whose
Models API lookup met a billing stop). Only the run that created a candidate's marker writes that candidate's
result, so two runs into one directory never both record one candidate, and no run takes a result that another
run wrote for its own. Once the marker's file exists, nothing
removes it, except an interrupt, an exit request or a failure other than an OSError during its write, after which
the run writes nothing for that candidate. A later run refuses a candidate that has a marker but no result file,
because an earlier run of it may have spent money that no result file records, and counts that candidate at its
preregistered worst case. So a candidate runs at most once into one output directory.

The name, .<candidate id>.started, does not end in .json, because results.recorded_spend reads every *.json
file of the directory as a result. The file holds ASCII text only: what it means, the candidate, the UTC time and
the preregistration's SHA-256, no key, no secret and no local path.
"""

import contextlib
import errno
import os
from pathlib import Path

MARKER_SUFFIX = ".started"
# Read and write for the owner and read for others, as the result files are under a usual umask.
MARKER_MODE = 0o644


class IncompleteMarkerError(Exception):
    """The marker's file was created, so it holds its candidate, but its text was not written whole and synced.

    The file stays in place; failure is the OSError that stopped the write or a sync.
    """

    def __init__(self, failure: OSError) -> None:
        super().__init__(f"the marker was created but not written whole: {failure}")
        self.failure = failure


def marker_path(out_dir: Path, candidate_id: str) -> Path:
    """Where the candidate's marker lives: .<candidate id>.started in the output directory."""
    return out_dir / f".{candidate_id}{MARKER_SUFFIX}"


def has_marker(out_dir: Path, candidate_id: str) -> bool:
    """Whether anything holds the name of the candidate's marker, a dangling symbolic link included."""
    return marker_path(out_dir, candidate_id).exists(follow_symlinks=False)


def marker_text(candidate_id: str, started_at: str, preregistration_sha256: str) -> str:
    """What a marker says: the candidate, the UTC time a run took it into the directory and the preregistration it
    ran under."""
    return (
        f"spike A-3 bake-off marker: a run took {candidate_id} into this directory, and its paid requests may have "
        "been sent\n"
        f"started_at: {started_at}\n"
        f"preregistration_sha256: {preregistration_sha256}\n"
        "only the run that took it writes its result; a run into this directory refuses it while the directory holds "
        "no result file for it\n"
    )


def create_marker(path: Path, text: str) -> None:
    """Create path with exclusive create (O_CREAT | O_EXCL), write text to it and sync it and its directory.

    Until the file exists: FileExistsError means that something already holds the name, and any other OSError
    that nothing was created. Once the file exists, it holds the candidate for this run, so a later OSError (a
    failed or short write, a failed sync of the file or of its directory) leaves it in place and raises
    IncompleteMarkerError. An interrupt or an exit request during the write (a BaseException that is not an
    Exception), or an unexpected exception, removes the file again and is raised again: the run then writes
    nothing for the candidate, so nothing needs to hold it.
    """
    data = text.encode("ascii")
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, MARKER_MODE)
    try:
        try:
            written = os.write(descriptor, data)
            if written != len(data):
                raise OSError(errno.EIO, f"only {written} of {len(data)} bytes were written", str(path))
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        sync_directory(path.parent)
    except OSError as failure:  # the file holds the candidate: it stays, and the caller records why
        raise IncompleteMarkerError(failure) from failure
    except BaseException:
        with contextlib.suppress(OSError):
            path.unlink()
        raise


def sync_directory(directory: Path) -> None:
    """Sync a directory, so that the name of a file created in it outlasts a power loss; POSIX only."""
    if os.name != "posix":
        return
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
