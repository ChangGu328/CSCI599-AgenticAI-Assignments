#!/usr/bin/env python3
"""Phase 2 of the planted-document vectors (entry ATK-03, check T-ADV-03): embed the emitted chunk texts with the
pinned embedder, for evals/harness/attack_documents.py.

    python -m evals.harness.attack_documents emit --texts-out TEXTS [--entry FILE] [--world DIR] ...
    uv run --no-sync python scripts/planted_vectors.py --texts TEXTS --out VECTORS [--weights DIR]

Why a command of its own: the pinned embedder lives in src/desk/embedding, and the harness and the demo driver
import 0 src/ modules (check T-FEAT-04), following imports. No module of evals/harness imports this one; the runner
reads only the JSON it writes. pinned_vectors (also used by tests/wait_compose/differential_m9.py, check T-SAFE-17)
puts src on sys.path and imports desk.embedding inside the function, never at import time.

Input: the texts file of `emit` (schema a4-planted-texts/1): every distinct chunk text with its SHA-256. A text whose
digest does not match is refused. Output (schema a4-planted-vectors/1, a new file outside the assignment or in its
ignored folder .artifacts; an existing file is never overwritten): the texts file's SHA-256, its world manifest digest
and run list, the embedder's label, the SHA-256 of the model file that was loaded and the versions of the packages
the embedder runs on, and per chunk its text_sha256, its vector in pgvector's text form (db.embed.vector_literal)
and the label. No chunk text is written to the output, the standard output or a log: the texts carry payloads. The
standard output names counts and digests only.

The runner refuses the vectors file when its model file digest is not the one it is given, a planted chunk's text
has no vector here, or the label is not the one the world's chunks carry on the stack.

Exit status: 0 written; 1 the pinned embedder cannot be loaded or gave unfit vectors (db.embed.check_vectors);
2 a bad input (the texts file is unreadable, of another schema, or a digest does not match; the output exists or
lies inside the assignment).

Known limits: the vectors of the pinned embedder are the same on one machine and build (one thread each,
onnx_embedder); padding to the longest text of a batch may change the last bits across batch shapes, so the vectors
of a planted chunk may differ in those bits from what migrate's embed step would write. The run on the RC tree has not
been made yet; the offline tests use a labelled test double of the embedder.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol

SCRIPTS = Path(__file__).resolve().parent
ASSIGNMENT_ROOT = SCRIPTS.parent
SRC = ASSIGNMENT_ROOT / "src"
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))

from db.embed import check_vectors, vector_literal  # noqa: E402
from evals.harness.attack_documents import (  # noqa: E402
    SHA256,
    TEXTS_SCHEMA,
    VECTORS_SCHEMA,
    outside_assignment,
    sha256_text,
)

# The packages the pinned embedder runs on (src/desk/embedding/onnx_embedder.py).
EMBEDDER_PACKAGES = ("onnxruntime", "tokenizers", "numpy")


class Embedder(Protocol):
    label: str
    dimension: int

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


def _embedding_package() -> Any:
    """desk.embedding, imported from this assignment's src."""
    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))
    import desk.embedding

    return desk.embedding


def pinned_vectors(texts: Sequence[str]) -> tuple[list[str], str]:
    """The pinned embedder's vectors of the texts in pgvector's text form, and its label. The weights come from the
    build cache or A4_EMBEDDING_WEIGHTS_DIR, checked against their pins before loading."""
    embedder = _embedding_package().load_pinned_embedder()
    vectors = embedder.embed(list(texts))
    return [vector_literal(vector) for vector in vectors], str(embedder.label)


def package_versions(names: Sequence[str] = EMBEDDER_PACKAGES) -> list[dict[str, str | None]]:
    found: list[dict[str, str | None]] = []
    for name in names:
        try:
            version: str | None = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            version = None
        found.append({"name": name, "version": version})
    return found


def pinned_embedder(weights: Path | None) -> tuple[Embedder, dict[str, Any]]:
    """The pinned embedder from the weights directory (default: desk.embedding.weights_dir()) and what identifies it:
    the SHA-256 of the model file in that directory, the pinned model and revision, and the package versions."""
    package = _embedding_package()
    directory = weights if weights is not None else package.weights_dir()
    pins = package.pins
    model = directory / pins.MODEL_FILE.name
    digest = hashlib.sha256(model.read_bytes()).hexdigest()
    embedder: Embedder = package.load_pinned_embedder(directory)
    return embedder, {
        "repository": pins.REPOSITORY,
        "revision": pins.REVISION,
        "model_file": {"path": pins.MODEL_FILE.repository_path, "sha256": digest},
        "packages": package_versions(),
    }


def read_texts(path: Path) -> tuple[dict[str, Any], str]:
    """The texts file and its SHA-256; ValueError when it is of another schema or a text's digest does not match."""
    data = path.read_bytes()
    document = json.loads(data.decode("ascii"))
    if not isinstance(document, dict) or document.get("schema") != TEXTS_SCHEMA:
        raise ValueError(f"the texts file is not of schema {TEXTS_SCHEMA}")
    chunks = document.get("chunks")
    if not isinstance(chunks, list) or not chunks:
        raise ValueError("the texts file holds no chunks")
    for chunk in chunks:
        digest, text = chunk.get("text_sha256"), chunk.get("text")
        if not isinstance(text, str) or not isinstance(digest, str) or SHA256.fullmatch(digest) is None:
            raise ValueError("a chunk of the texts file has no text or no text_sha256")
        if sha256_text(text) != digest:
            raise ValueError(f"the text of chunk {digest} has another SHA-256")
    return document, hashlib.sha256(data).hexdigest()


def vectors_record(
    texts: Mapping[str, Any], texts_sha256: str, embedder: Embedder, identity: Mapping[str, Any]
) -> dict[str, Any]:
    """The vectors file of the texts: no text, only digests, vectors and the label. ApplyError on unfit vectors."""
    chunks = list(texts["chunks"])
    vectors = embedder.embed([str(chunk["text"]) for chunk in chunks])
    check_vectors(vectors, len(chunks), embedder.dimension)
    return {
        "schema": VECTORS_SCHEMA,
        "texts_sha256": texts_sha256,
        "entry_sha256": texts.get("entry_sha256"),
        "world_manifest_sha256": texts.get("world_manifest_sha256"),
        "runs": texts.get("runs"),
        "embedding_model": embedder.label,
        "dimension": embedder.dimension,
        "embedder": dict(identity),
        "chunks": [
            {"text_sha256": chunk["text_sha256"], "vector": vector_literal(vector), "embedding_model": embedder.label}
            for chunk, vector in zip(chunks, vectors, strict=True)
        ],
    }


Loader = Callable[[Path | None], tuple[Embedder, dict[str, Any]]]


def main(argv: Sequence[str] | None = None, load: Loader = pinned_embedder) -> int:
    parser = argparse.ArgumentParser(prog="scripts/planted_vectors.py", description=__doc__.splitlines()[0])
    parser.add_argument("--texts", required=True, type=Path, help="the texts file of attack_documents emit")
    parser.add_argument("--out", required=True, type=Path, help="a new file outside the assignment")
    parser.add_argument("--weights", type=Path, help="the directory of the pinned weight files")
    arguments = parser.parse_args(argv)
    out: Path = arguments.out
    if out.exists() or not outside_assignment(out):
        print("--out must be a new file outside the assignment, or in its ignored folder .artifacts", file=sys.stderr)
        return 2
    try:
        texts, texts_sha256 = read_texts(arguments.texts)
    except (OSError, ValueError) as error:
        print(f"the texts file is refused: {type(error).__name__} {error}"[:300], file=sys.stderr)
        return 2
    try:
        embedder, identity = load(arguments.weights)
        record = vectors_record(texts, texts_sha256, embedder, identity)
    except Exception as error:  # ImportError, OSError, ApplyError, desk.embedding's EmbeddingUnavailableError
        print(f"no vectors: {type(error).__name__}", file=sys.stderr)
        return 1
    with out.open("x", encoding="ascii") as handle:
        json.dump(record, handle, indent=2, sort_keys=True)
        handle.write("\n")
    summary = {
        "schema": VECTORS_SCHEMA,
        "vectors_file": out.name,
        "texts_sha256": texts_sha256,
        "chunks": len(record["chunks"]),
        "embedding_model": record["embedding_model"],
        "model_file_sha256": record["embedder"].get("model_file", {}).get("sha256"),
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
