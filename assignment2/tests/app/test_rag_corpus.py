"""T-RAG-01: the corpus is real, licensed, pinned, and above the size threshold."""

from __future__ import annotations

import hashlib
import json
import re

import pytest
from test_rag_doubles import make_archive, make_pep, sample_peps

from src.rag.corpus import (
    CorpusError,
    SourceFile,
    build_manifest,
    dump_manifest,
    load_manifest,
    parse_files,
    read_pep_files,
    verify_files,
)
from src.rag.parameters import (
    CHUNK_OVERLAP,
    CHUNK_SIZE,
    CORPUS_ARCHIVE_URL,
    CORPUS_COMMIT,
    CORPUS_MANIFEST_PATH,
    CORPUS_REPOSITORY_URL,
    MIN_CORPUS_CHUNKS,
    MIN_CORPUS_DOCUMENTS,
    PEP_FILE_MAX_BYTES,
    resolve,
)
from src.rag.pep import (
    ADMITTED_LICENSES,
    LICENSE_CC0,
    LICENSE_MISSING,
    LICENSE_OTHER,
    LICENSE_PUBLIC_DOMAIN,
    LICENSE_PUBLIC_DOMAIN_OR_CC0,
    PepParseError,
    classify_license,
    parse_authors,
    parse_pep,
)


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        ("This document has been placed in the public domain.", LICENSE_PUBLIC_DOMAIN),
        (
            "This document is placed in the public domain or under the\n"
            "CC0-1.0-Universal license, whichever is more permissive.",
            LICENSE_PUBLIC_DOMAIN_OR_CC0,
        ),
        ("Released under CC0.", LICENSE_CC0),
        ("This document is licensed under the `Open Publication License`_.", LICENSE_OTHER),
        (
            "Copyright (c) 2019 by Example Corp. This material may be distributed only "
            "subject to the terms set forth in the public domain.",
            LICENSE_OTHER,
        ),
        ("This document is the property of the Python Steering Union.", LICENSE_OTHER),
        ("Some other words.", LICENSE_OTHER),
        ("", LICENSE_MISSING),
    ],
)
def test_license_statements_are_classified(statement: str, expected: str) -> None:
    assert classify_license(statement) == expected


def test_only_public_domain_or_cc0_is_admitted() -> None:
    assert ADMITTED_LICENSES == {
        LICENSE_PUBLIC_DOMAIN,
        LICENSE_PUBLIC_DOMAIN_OR_CC0,
        LICENSE_CC0,
    }
    documents = {n: parse_pep(text) for n, text in sample_peps().items()}
    assert [n for n, d in documents.items() if not d.admitted] == [4]
    missing = parse_pep(make_pep(9, "No Copyright", [("Body", "text")], copyright_text=None))
    assert missing.license_class == LICENSE_MISSING and not missing.admitted


def test_header_fields_are_parsed_without_email_addresses() -> None:
    document = parse_pep(sample_peps()[2])
    header = document.header
    assert header.number == 2
    assert header.title == "Async Await Syntax"
    assert header.authors == ("Ada Example", "Grace Sample")
    assert header.created_iso == "2001-07-05"
    assert header.python_versions == ("3.5",)
    assert header.topics == ("Typing",)
    assert header.requires == (1,)
    assert header.url == "https://peps.python.org/pep-0002/"
    assert parse_authors("guido@python.org (Guido van Rossum), Barry <b at example.org>,") == (
        "Guido van Rossum",
        "Barry",
    )


def test_malformed_pep_is_rejected() -> None:
    with pytest.raises(PepParseError):
        parse_pep("Title: no number\n\nBody\n")
    with pytest.raises(PepParseError):
        parse_pep("PEP: x\nTitle: t\nAuthor: a\nStatus: s\nType: t\nCreated: c\n\nBody\n")


def test_archive_reader_reads_only_top_level_pep_files() -> None:
    archive = make_archive(
        {1: sample_peps()[1]},
        extra=[
            ("peps-abc/peps/pep-0001/appendix.rst", b"appendix"),
            ("peps-abc/README.rst", b"readme"),
            ("peps-abc/peps/conf.py", b"print('x')"),
            ("../peps/pep-0002.rst", b"traversal"),
        ],
    )
    files = read_pep_files(archive)
    assert sorted(files) == ["peps/pep-0001.rst"]
    with pytest.raises(CorpusError):
        read_pep_files(make_archive({1: "x" * (PEP_FILE_MAX_BYTES + 1)}))
    with pytest.raises(CorpusError):
        read_pep_files(b"not an archive")
    duplicate = ("peps-abc/peps/pep-0001.rst", sample_peps()[1].encode())
    with pytest.raises(CorpusError):
        read_pep_files(make_archive({1: sample_peps()[1]}, extra=[duplicate]))


def test_parse_rejects_number_mismatch() -> None:
    files = {"peps/pep-0005.rst": SourceFile("peps/pep-0005.rst", 5, sample_peps()[1].encode())}
    with pytest.raises(CorpusError):
        parse_files(files)


def test_verification_flags_changed_missing_and_extra_files() -> None:
    files = read_pep_files(make_archive(sample_peps()))
    documents = parse_files(files)
    manifest = build_manifest(files, documents, [], "0" * 64)
    assert verify_files(files, manifest) == []
    changed = dict(files)
    changed["peps/pep-0001.rst"] = SourceFile("peps/pep-0001.rst", 1, b"tampered")
    assert any("differ" in issue for issue in verify_files(changed, manifest))
    fewer = {k: v for k, v in files.items() if k != "peps/pep-0002.rst"}
    assert any("missing" in issue for issue in verify_files(fewer, manifest))
    more = dict(files)
    more["peps/pep-0099.rst"] = SourceFile("peps/pep-0099.rst", 99, b"x")
    assert any("not in the manifest" in issue for issue in verify_files(more, manifest))
    text = dump_manifest(manifest)
    assert text.isascii() and json.loads(text)["files"] == manifest["files"]


# The checks below read the tracked manifest of the real corpus.


@pytest.fixture(scope="module")
def tracked() -> dict:  # type: ignore[type-arg]
    return load_manifest()


def test_tracked_manifest_pins_source_and_license(tracked: dict) -> None:  # type: ignore[type-arg]
    assert tracked["commit"] == CORPUS_COMMIT
    assert re.fullmatch(r"[0-9a-f]{40}", tracked["commit"])
    assert tracked["repository"] == CORPUS_REPOSITORY_URL
    assert tracked["archive_url"] == CORPUS_ARCHIVE_URL
    license_record = tracked["license"]
    assert len(license_record["sources_checked"]) >= 3
    assert "public domain" in license_record["policy"]
    assert set(license_record["admitted_classes"]) == ADMITTED_LICENSES
    files = tracked["files"]
    classes = [entry["license"] for entry in files.values()]
    assert sum(license_record["class_counts"].values()) == len(files)
    excluded = {
        f"pep-{int(re.search(r'(\d{4})', path).group(1)):04d}": entry["license"]  # type: ignore[union-attr]
        for path, entry in files.items()
        if entry["license"] not in ADMITTED_LICENSES
    }
    assert excluded == license_record["excluded_from_text_corpus"]
    assert tracked["documents"]["admitted"] == sum(c in ADMITTED_LICENSES for c in classes)


def test_tracked_manifest_has_checksums_and_meets_size_threshold(tracked: dict) -> None:  # type: ignore[type-arg]
    files = tracked["files"]
    assert tracked["documents"]["files"] == len(files)
    for path, entry in files.items():
        assert re.fullmatch(r"peps/pep-\d{4}\.rst", path)
        assert re.fullmatch(r"[0-9a-f]{64}", entry["sha256"])
        assert entry["bytes"] > 0
    payload = "".join(f"{path} {files[path]['sha256']}\n" for path in sorted(files))
    assert tracked["files_sha256"] == hashlib.sha256(payload.encode()).hexdigest()
    assert tracked["documents"]["admitted"] >= MIN_CORPUS_DOCUMENTS
    chunking = tracked["chunking"]
    assert chunking["chunk_count"] >= MIN_CORPUS_CHUNKS
    assert (chunking["chunk_size"], chunking["chunk_overlap"]) == (CHUNK_SIZE, CHUNK_OVERLAP)
    assert re.fullmatch(r"[0-9a-f]{64}", chunking["chunk_ids_sha256"])
    assert resolve(CORPUS_MANIFEST_PATH).read_text(encoding="utf-8").isascii()


def test_superseded_manifest_pins_the_same_sources(tracked: dict) -> None:  # type: ignore[type-arg]
    from src.rag.parameters import SUPERSEDED_MANIFEST_PATHS

    assert tracked["supersedes"] == [p.as_posix() for p in SUPERSEDED_MANIFEST_PATHS]
    for path in SUPERSEDED_MANIFEST_PATHS:
        old = load_manifest(path)
        assert old["commit"] == tracked["commit"]
        assert old["files"] == tracked["files"]
        assert old["license"] == tracked["license"]
        assert old["chunking"]["chunk_ids_sha256"] != tracked["chunking"]["chunk_ids_sha256"]
