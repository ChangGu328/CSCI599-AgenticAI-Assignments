"""Section-aware chunking with stable chunk IDs.

Each PEP is first split at its RST headings (`src.rag.pep.split_sections`).
Inside a section, LangChain's recursive character splitter cuts the body into
pieces of at most `chunk_size` characters with up to `chunk_overlap` characters
of overlap, preferring paragraph, then line, then word boundaries. A chunk never
crosses a section boundary.

Each chunk's embedded text starts with a short context prefix (PEP number,
title, and section path). The size limit applies to the body only; the prefix
is added on top.

Chunk ID: `pep-NNNN#sSS-cCC`, where SS is the section index (00 is text before
the first heading) and CC is the 1-based chunk number inside that section, for
example `pep-0008#s04-c02`. IDs depend only on the source text and the two size
parameters, so a rebuild from the pinned source reproduces them.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from langchain_text_splitters import RecursiveCharacterTextSplitter

from src.rag.parameters import CHUNK_OVERLAP, CHUNK_SIZE, EXCLUDED_SECTION_TITLES
from src.rag.pep import PepDocument, Section

PREAMBLE_LABEL = "Preamble"


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    pep_number: int
    title: str
    section_index: int
    chunk_index: int
    section_path: str
    body: str
    text: str
    url: str

    def metadata(self) -> dict[str, str | int]:
        """Flat metadata for the vector store (scalar values only)."""
        return {
            "pep": self.pep_number,
            "title": self.title,
            "section_index": self.section_index,
            "chunk_index": self.chunk_index,
            "section_path": self.section_path,
            "url": self.url,
        }


def chunk_id(pep_number: int, section_index: int, chunk_index: int) -> str:
    return f"pep-{pep_number:04d}#s{section_index:02d}-c{chunk_index:02d}"


def section_label(section: Section) -> str:
    parts = [part for part in section.path if part]
    return " > ".join(parts) if parts else PREAMBLE_LABEL


def section_anchor(heading: str) -> str:
    """Approximate the docutils section ID used by peps.python.org."""
    out = []
    previous_dash = False
    for character in heading.lower():
        if character.isascii() and character.isalnum():
            out.append(character)
            previous_dash = False
        elif not previous_dash:
            out.append("-")
            previous_dash = True
    return "".join(out).strip("-")


def make_splitter(
    chunk_size: int = CHUNK_SIZE, chunk_overlap: int = CHUNK_OVERLAP
) -> RecursiveCharacterTextSplitter:
    if chunk_size <= 0 or not 0 <= chunk_overlap < chunk_size:
        raise ValueError("Chunk size must be positive and larger than the overlap.")
    return RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        length_function=len,
        separators=["\n\n", "\n", " ", ""],
        keep_separator=True,
        strip_whitespace=True,
    )


def is_excluded(section: Section) -> bool:
    return section.heading.strip().lower() in {t.lower() for t in EXCLUDED_SECTION_TITLES}


def chunk_document(
    document: PepDocument,
    chunk_size: int = CHUNK_SIZE,
    chunk_overlap: int = CHUNK_OVERLAP,
) -> list[Chunk]:
    splitter = make_splitter(chunk_size, chunk_overlap)
    header = document.header
    chunks: list[Chunk] = []
    for section in document.sections:
        if is_excluded(section) or not section.text.strip():
            continue
        label = section_label(section)
        anchor = section_anchor(section.heading) if section.heading else ""
        url = header.url + (f"#{anchor}" if anchor else "")
        prefix = f"PEP {header.number}: {header.title}\nSection: {label}\n\n"
        for position, body in enumerate(splitter.split_text(section.text), start=1):
            if not body.strip():
                continue
            chunks.append(
                Chunk(
                    chunk_id=chunk_id(header.number, section.index, position),
                    pep_number=header.number,
                    title=header.title,
                    section_index=section.index,
                    chunk_index=position,
                    section_path=label,
                    body=body,
                    text=prefix + body,
                    url=url,
                )
            )
    return chunks


def chunk_documents(
    documents: Iterable[PepDocument],
    chunk_size: int = CHUNK_SIZE,
    chunk_overlap: int = CHUNK_OVERLAP,
) -> list[Chunk]:
    chunks: list[Chunk] = []
    for document in sorted(documents, key=lambda d: d.header.number):
        chunks.extend(chunk_document(document, chunk_size, chunk_overlap))
    ids = [chunk.chunk_id for chunk in chunks]
    if len(ids) != len(set(ids)):
        raise ValueError("Chunk IDs are not unique; check for duplicate PEP numbers.")
    return chunks


def ids_digest(chunks: Sequence[Chunk]) -> str:
    """SHA-256 over the sorted chunk IDs, one per line."""
    payload = "\n".join(sorted(chunk.chunk_id for chunk in chunks)) + "\n"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def texts_digest(chunks: Sequence[Chunk]) -> str:
    """SHA-256 over each chunk ID and its embedded text, in ID order."""
    digest = hashlib.sha256()
    for chunk in sorted(chunks, key=lambda c: c.chunk_id):
        digest.update(chunk.chunk_id.encode("utf-8") + b"\0")
        digest.update(chunk.text.encode("utf-8") + b"\0")
    return digest.hexdigest()
