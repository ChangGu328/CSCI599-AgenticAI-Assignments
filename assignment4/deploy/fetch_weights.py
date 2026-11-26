"""Fetches the pinned embedding weights once into the build cache and checks their digests.

The pins (repository, revision, files, SHA-256 and size) are in src/desk/embedding/pins.py. The
cache is build/embedding-weights/<revision>/ under the assignment directory, ignored by Git and
skipped by the repository check; deploy/build_context.py copies the files from there into the
desk image's context. Nothing at run time downloads anything (plan Section 8).

For each pinned file:

- present and matching its pin: kept, with no network access;
- present and not matching: refused; delete it and run again;
- missing: copied from --from DIRECTORY when given (no network access), otherwise downloaded from
  https://huggingface.co/<repository>/resolve/<revision>/<path>, the pinned commit and never a
  branch, into a temporary file beside the target. It takes its name only after its size and
  SHA-256 match the pin; a file that does not match is deleted.

Usage, from the assignment directory:

    python3 -m deploy.fetch_weights [--from DIRECTORY]

Exit status 0 when every file is present and matches its pin, 1 otherwise.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import urllib.request
from collections.abc import Callable, Sequence
from pathlib import Path

ASSIGNMENT_DIR = Path(__file__).resolve().parent.parent
if str(ASSIGNMENT_DIR / "src") not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_DIR / "src"))

from desk.embedding import pins  # noqa: E402

TIMEOUT_SECONDS = 120
USER_AGENT = "countersign-weights-fetch/1"
# Returns the bytes at a URL; tests pass a fake that never opens a connection.
Downloader = Callable[[str], bytes]


def urllib_downloader(url: str) -> bytes:
    """GET url over HTTPS with no credentials and no cookies; redirects to the file host are followed."""
    if not url.startswith("https://huggingface.co/"):
        raise pins.WeightsError(f"refusing to download from anywhere but huggingface.co: {url}")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        data: bytes = response.read()
    return data


def _install(target: Path, pinned: pins.PinnedFile, data: bytes) -> None:
    """Write data beside target and give it the target's name only when it matches the pin."""
    pins.check_bytes(pinned, data)
    descriptor, temporary = tempfile.mkstemp(dir=target.parent, prefix=f".{pinned.name}.", suffix=".partial")
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        # mkstemp creates the file for its owner only; the image's non-root user must read it.
        Path(temporary).chmod(0o644)
        Path(temporary).replace(target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def fetch(
    cache: Path,
    *,
    source: Path | None = None,
    downloader: Downloader = urllib_downloader,
    files: tuple[pins.PinnedFile, ...] = pins.FILES,
) -> list[dict[str, str]]:
    """Make every pinned file present and verified in cache; one report entry per file."""
    cache.mkdir(parents=True, exist_ok=True)
    report: list[dict[str, str]] = []
    for pinned in files:
        target = cache / pinned.name
        if target.exists():
            pins.read_verified(cache, (pinned,))
            report.append({"file": pinned.name, "sha256": pinned.sha256, "action": "present"})
            continue
        if source is not None:
            data = pins.read_verified(source, (pinned,))[pinned.name]
            action = "copied"
        else:
            try:
                data = downloader(pins.download_url(pinned))
            except OSError as error:
                raise pins.WeightsError(f"{pinned.name} could not be downloaded: {error}") from None
            action = "downloaded"
        _install(target, pinned, data)
        report.append({"file": pinned.name, "sha256": pinned.sha256, "action": action})
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch the pinned embedding weights into the build cache.")
    parser.add_argument("--from", dest="source", type=Path, help="copy the files from this directory instead")
    args = parser.parse_args(argv)
    cache = ASSIGNMENT_DIR / pins.CACHE_DIR
    try:
        report = fetch(cache, source=args.source)
    except (pins.WeightsError, OSError) as error:
        print(f"fetch failed: {error}", file=sys.stderr)
        return 1
    print(f"{pins.REPOSITORY} at {pins.REVISION} in {pins.CACHE_DIR.as_posix()}/")
    for entry in report:
        print(f"{entry['file']}: {entry['action']}, sha256 {entry['sha256']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
