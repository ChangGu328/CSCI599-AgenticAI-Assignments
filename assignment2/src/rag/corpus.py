"""Fetch the pinned PEP source, verify it against the tracked manifest, and parse it.

The tracked manifest (`data/corpus/manifest.json`) pins the source commit and
lists the SHA-256 digest and license class of every top-level PEP file. Ingestion
refuses to continue when a downloaded file differs from it. The archive is read
in memory; nothing from it is extracted to disk, and only regular files named
`peps/pep-NNNN.rst` are read.

Command line (no paid calls; it downloads the public source archive):

    uv run --frozen python -m src.rag.corpus pin       # write the tracked manifest
    uv run --frozen python -m src.rag.corpus verify    # re-fetch and compare (T-RAG-07)
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import sys
import tarfile
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from src.rag.chunking import Chunk, chunk_documents, ids_digest, texts_digest
from src.rag.parameters import (
    ARCHIVE_CACHE_DIR,
    ARCHIVE_MAX_BYTES,
    CHUNK_OVERLAP,
    CHUNK_SIZE,
    CORPUS_ARCHIVE_URL,
    CORPUS_COMMIT,
    CORPUS_COMMIT_DATE_UTC,
    CORPUS_MANIFEST_PATH,
    CORPUS_NAME,
    CORPUS_REPOSITORY_URL,
    DOWNLOAD_TIMEOUT_SECONDS,
    EXCLUDED_SECTION_TITLES,
    MIN_CORPUS_CHUNKS,
    MIN_CORPUS_DOCUMENTS,
    PEP_FILE_MAX_BYTES,
    SUPERSEDED_MANIFEST_PATHS,
    resolve,
)
from src.rag.pep import ADMITTED_LICENSES, PepDocument, parse_pep

MANIFEST_SCHEMA_VERSION = 1
# GitHub archives have one root directory named "<repo>-<commit>".
_PEP_MEMBER = re.compile(r"^peps-[0-9A-Za-z]+/(peps/pep-(\d{4})\.rst)$")

LICENSE_SOURCES_CHECKED = [
    "Repository root at the pinned commit: no LICENSE, COPYING, or NOTICE file; "
    "the GitHub API reports no detected license; README.rst states no license.",
    "Packaged notices: pep_sphinx_extensions/LICENCE.rst and "
    "release_management/LICENCE.rst place those directories' files in the public "
    "domain or under CC0-1.0-Universal, whichever is more permissive. They cover "
    "tooling, not PEP texts.",
    "Each PEP's own Copyright section, classified by src/rag/pep.py classify_license "
    "for every top-level peps/pep-NNNN.rst file.",
]
LICENSE_POLICY = (
    "Only PEPs whose Copyright section places the text in the public domain and/or "
    "under CC0 are chunked and embedded. PEPs with another license, a restrictive "
    "statement, or no statement are excluded from the vector index; their header "
    "facts (number, title, status, type, dates, author names) still go into the "
    "metadata database, flagged as not in the text corpus."
)


class CorpusError(RuntimeError):
    """The source could not be fetched or does not match the pinned manifest."""


@dataclass(frozen=True)
class SourceFile:
    path: str
    pep_number: int
    content: bytes

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.content).hexdigest()


def fetch_archive(url: str = CORPUS_ARCHIVE_URL, max_bytes: int = ARCHIVE_MAX_BYTES) -> bytes:
    """Download the archive with a size bound. Raises CorpusError on failure."""
    try:
        with httpx.Client(timeout=DOWNLOAD_TIMEOUT_SECONDS, follow_redirects=True) as client:
            with client.stream("GET", url) as response:
                response.raise_for_status()
                buffer = bytearray()
                for block in response.iter_bytes():
                    buffer.extend(block)
                    if len(buffer) > max_bytes:
                        raise CorpusError("The source archive exceeds the size bound.")
    except httpx.HTTPError as error:
        raise CorpusError(
            f"Downloading the source archive failed: {type(error).__name__}"
        ) from None
    return bytes(buffer)


def cached_archive(commit: str = CORPUS_COMMIT, refresh: bool = False) -> bytes:
    """Return the archive from the generated cache, downloading it when needed.

    The cache is a convenience only; every file is verified against the tracked
    manifest after reading, whichever way the bytes arrived.
    """
    cache = resolve(ARCHIVE_CACHE_DIR) / f"peps-{commit}.tar.gz"
    if cache.is_file() and not refresh:
        return cache.read_bytes()
    data = fetch_archive(CORPUS_ARCHIVE_URL.replace(CORPUS_COMMIT, commit))
    cache.parent.mkdir(parents=True, exist_ok=True)
    temporary = cache.with_suffix(".partial")
    temporary.write_bytes(data)
    temporary.replace(cache)
    return data


def read_pep_files(archive: bytes) -> dict[str, SourceFile]:
    """Read top-level PEP files from a .tar.gz held in memory."""
    files: dict[str, SourceFile] = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
            for member in tar:
                match = _PEP_MEMBER.match(member.name)
                if not match or not member.isreg():
                    continue
                if member.size > PEP_FILE_MAX_BYTES:
                    raise CorpusError(f"{match.group(1)} exceeds the per-file size bound.")
                stream = tar.extractfile(member)
                if stream is None:
                    continue
                path = match.group(1)
                if path in files:
                    raise CorpusError(f"{path} appears more than once in the archive.")
                files[path] = SourceFile(path, int(match.group(2)), stream.read())
    except (tarfile.TarError, OSError, EOFError) as error:
        raise CorpusError(f"The source archive is unreadable: {type(error).__name__}") from None
    if not files:
        raise CorpusError("The source archive contains no PEP files.")
    return files


def parse_files(files: Mapping[str, SourceFile]) -> dict[str, PepDocument]:
    documents = {}
    for path, source in sorted(files.items()):
        try:
            text = source.content.decode("utf-8")
            document = parse_pep(text)
        except (UnicodeDecodeError, ValueError) as error:
            raise CorpusError(f"{path} could not be parsed: {error}") from None
        if document.header.number != source.pep_number:
            raise CorpusError(f"{path} declares a different PEP number.")
        documents[path] = document
    return documents


def files_digest(files: Mapping[str, SourceFile]) -> str:
    payload = "".join(f"{path} {files[path].sha256}\n" for path in sorted(files))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def admitted_documents(documents: Mapping[str, PepDocument]) -> list[PepDocument]:
    return [document for document in documents.values() if document.admitted]


def build_manifest(
    files: Mapping[str, SourceFile],
    documents: Mapping[str, PepDocument],
    chunks: list[Chunk],
    archive_sha256: str,
    chunk_size: int = CHUNK_SIZE,
    chunk_overlap: int = CHUNK_OVERLAP,
) -> dict[str, Any]:
    classes = Counter(document.license_class for document in documents.values())
    admitted = sorted(d.header.number for d in documents.values() if d.admitted)
    excluded = {
        f"pep-{d.header.number:04d}": d.license_class
        for d in sorted(documents.values(), key=lambda d: d.header.number)
        if not d.admitted
    }
    return {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "corpus": CORPUS_NAME,
        "repository": CORPUS_REPOSITORY_URL,
        "commit": CORPUS_COMMIT,
        "commit_date_utc": CORPUS_COMMIT_DATE_UTC,
        "archive_url": CORPUS_ARCHIVE_URL,
        "supersedes": [path.as_posix() for path in SUPERSEDED_MANIFEST_PATHS],
        "archive_sha256_observed": archive_sha256,
        "archive_note": "GitHub regenerates archives, so the archive digest may change; "
        "the per-file digests below are the verified contract.",
        "file_selection": "Regular files named peps/pep-NNNN.rst directly under peps/. "
        "Appendix files in per-PEP subdirectories, images, and build tooling are not read.",
        "license": {
            "policy": LICENSE_POLICY,
            "sources_checked": LICENSE_SOURCES_CHECKED,
            "admitted_classes": sorted(ADMITTED_LICENSES),
            "class_counts": dict(sorted(classes.items())),
            "excluded_from_text_corpus": excluded,
        },
        "documents": {
            "files": len(files),
            "admitted": len(admitted),
            "excluded": len(excluded),
            "min_required": MIN_CORPUS_DOCUMENTS,
        },
        "files_sha256": files_digest(files),
        "files": {
            path: {
                "sha256": files[path].sha256,
                "bytes": len(files[path].content),
                "license": documents[path].license_class,
            }
            for path in sorted(files)
        },
        "chunking": {
            "method": "section-aware: split at RST headings, then "
            "RecursiveCharacterTextSplitter inside each section",
            "chunk_size": chunk_size,
            "chunk_overlap": chunk_overlap,
            "excluded_sections": list(EXCLUDED_SECTION_TITLES),
            "chunk_id_format": "pep-NNNN#sSS-cCC",
            "chunk_count": len(chunks),
            "min_required": MIN_CORPUS_CHUNKS,
            "chunk_ids_sha256": ids_digest(chunks),
            "chunk_texts_sha256": texts_digest(chunks),
        },
    }


def dump_manifest(manifest: Mapping[str, Any]) -> str:
    """Serialize deterministically, one line per file entry to keep the file small."""
    head = {key: value for key, value in manifest.items() if key != "files"}
    text = json.dumps(head, indent=2, sort_keys=True, ensure_ascii=True)
    lines = [
        f"    {json.dumps(path)}: {json.dumps(entry, sort_keys=True)}"
        for path, entry in sorted(manifest["files"].items())
    ]
    files_block = '  "files": {\n' + ",\n".join(lines) + "\n  }"
    return text[:-2] + ",\n" + files_block + "\n}\n"


def load_manifest(path: Path = CORPUS_MANIFEST_PATH) -> dict[str, Any]:
    location = resolve(path)
    if not location.is_file():
        raise CorpusError("The tracked corpus manifest is missing; run `src.rag.corpus pin`.")
    manifest = json.loads(location.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("schema_version") != MANIFEST_SCHEMA_VERSION:
        raise CorpusError("The tracked corpus manifest has an unknown schema.")
    return manifest


def verify_files(files: Mapping[str, SourceFile], manifest: Mapping[str, Any]) -> list[str]:
    """Compare downloaded files with the manifest. Returns human-readable issues."""
    issues: list[str] = []
    expected: Mapping[str, Mapping[str, Any]] = manifest["files"]
    if manifest.get("commit") != CORPUS_COMMIT:
        issues.append("The manifest pins a different commit than src/rag/parameters.py.")
    missing = sorted(set(expected) - set(files))
    extra = sorted(set(files) - set(expected))
    if missing:
        issues.append(f"{len(missing)} manifest files are missing, first: {missing[0]}")
    if extra:
        issues.append(f"{len(extra)} files are not in the manifest, first: {extra[0]}")
    changed = [
        p for p in sorted(set(files) & set(expected)) if files[p].sha256 != expected[p]["sha256"]
    ]
    if changed:
        issues.append(
            f"{len(changed)} files differ from their manifest digest, first: {changed[0]}"
        )
    return issues


def verify_documents(
    documents: Mapping[str, PepDocument], manifest: Mapping[str, Any]
) -> list[str]:
    issues = []
    for path, document in sorted(documents.items()):
        recorded = manifest["files"].get(path, {}).get("license")
        if recorded != document.license_class:
            issues.append(f"{path}: license class {document.license_class} != manifest {recorded}")
    return issues


def verify_chunks(chunks: list[Chunk], manifest: Mapping[str, Any]) -> list[str]:
    plan = manifest["chunking"]
    issues = []
    if plan["chunk_count"] != len(chunks):
        issues.append(f"Chunk count {len(chunks)} != manifest {plan['chunk_count']}.")
    if plan["chunk_ids_sha256"] != ids_digest(chunks):
        issues.append("Chunk ID digest differs from the manifest.")
    if plan["chunk_texts_sha256"] != texts_digest(chunks):
        issues.append("Chunk text digest differs from the manifest.")
    return issues


@dataclass(frozen=True)
class VerifiedCorpus:
    files: dict[str, SourceFile]
    documents: dict[str, PepDocument]
    archive_sha256: str
    manifest: dict[str, Any]


def load_verified_corpus(
    refresh: bool = False, manifest_path: Path = CORPUS_MANIFEST_PATH
) -> VerifiedCorpus:
    """Fetch (or reuse the cache), verify every file and license class, and parse."""
    manifest = load_manifest(manifest_path)
    archive = cached_archive(refresh=refresh)
    files = read_pep_files(archive)
    issues = verify_files(files, manifest)
    documents = parse_files(files) if not issues else {}
    issues += verify_documents(documents, manifest)
    if issues:
        raise CorpusError("Source verification failed: " + "; ".join(issues[:5]))
    return VerifiedCorpus(files, documents, hashlib.sha256(archive).hexdigest(), manifest)


def _pin(args: argparse.Namespace) -> int:
    archive = cached_archive(refresh=args.refresh)
    files = read_pep_files(archive)
    documents = parse_files(files)
    chunks = chunk_documents(admitted_documents(documents))
    manifest = build_manifest(files, documents, chunks, hashlib.sha256(archive).hexdigest())
    if manifest["documents"]["admitted"] < MIN_CORPUS_DOCUMENTS or len(chunks) < MIN_CORPUS_CHUNKS:
        print("The admitted corpus is below the size threshold; manifest not written.")
        return 1
    target = resolve(CORPUS_MANIFEST_PATH)
    if target.exists():
        # Evidence cites manifests by digest; a new plan needs a new versioned file.
        print("The tracked manifest already exists and is never overwritten.")
        return 1
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(dump_manifest(manifest), encoding="utf-8")
    print(
        json.dumps(
            {
                "written": CORPUS_MANIFEST_PATH.as_posix(),
                **manifest["documents"],
                "chunk_count": len(chunks),
            },
            sort_keys=True,
        )
    )
    return 0


def reproducibility_report(refresh: bool) -> dict[str, Any]:
    """Rebuild the chunk plan from the pinned source and compare it (T-RAG-07)."""
    started = datetime.now(UTC)
    report: dict[str, Any] = {
        "captured_at_utc": started.isoformat(),
        "check": "T-RAG-07 reproducible ingestion (chunk plan; no embeddings)",
        "source": "fresh download" if refresh else "generated archive cache",
        "commit": CORPUS_COMMIT,
    }
    try:
        corpus = load_verified_corpus(refresh=refresh)
        chunks = chunk_documents(admitted_documents(corpus.documents))
        issues = verify_chunks(chunks, corpus.manifest)
        report.update(
            {
                "archive_sha256_observed": corpus.archive_sha256,
                "archive_sha256_matches_manifest": corpus.archive_sha256
                == corpus.manifest["archive_sha256_observed"],
                "files_verified": len(corpus.files),
                "files_sha256": files_digest(corpus.files),
                "chunk_count": len(chunks),
                "chunk_ids_sha256": ids_digest(chunks),
                "chunk_texts_sha256": texts_digest(chunks),
                "issues": issues,
                "passed": not issues,
            }
        )
    except CorpusError as error:
        report.update({"issues": [str(error)], "passed": False})
    return report


def _verify(args: argparse.Namespace) -> int:
    report = reproducibility_report(refresh=args.refresh)
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.report:
        path = Path(args.report)
        if path.exists():
            raise SystemExit("Refusing to overwrite existing evidence; choose a fresh path.")
        path.write_text(text, encoding="utf-8")
    print(text, end="")
    return 0 if report["passed"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    sub = parser.add_subparsers(dest="action", required=True)
    pin = sub.add_parser("pin", help="Write the tracked manifest for the pinned commit.")
    pin.add_argument("--refresh", action="store_true", help="Download even when cached.")
    verify = sub.add_parser("verify", help="Rebuild the chunk plan and compare (T-RAG-07).")
    verify.add_argument("--refresh", action="store_true", help="Download a fresh archive.")
    verify.add_argument("--report", help="Fresh evidence path to write.")
    args = parser.parse_args(argv)
    try:
        return _pin(args) if args.action == "pin" else _verify(args)
    except CorpusError as error:
        print(f"Corpus error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
