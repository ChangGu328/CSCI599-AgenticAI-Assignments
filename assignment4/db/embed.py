"""Fill kb.chunks.embedding with the pinned embedder, as migrator, after a world load.

ADR 0042, item 9: kb.chunks.embedding is a vector column without a dimension, NULL in every world
package; the pinned embedder fills it at load time and adds its dimension check. The check is the
CHECK on kb.chunks in db/kb.sql (every vector has the pinned embedder's 384 dimensions); this step

- reads every chunk's text as migrator, the only role that writes schema kb;
- embeds the texts with the given embedder (the pinned one from the command line: both weight
  files are checked against their SHA-256 pins before loading, desk.embedding.pins);
- refuses, before writing, a vector whose length differs from the embedder's dimension or that
  holds a value that is not finite;
- writes every vector and the embedder's label (kb.chunks.embedding_model) in one transaction,
  which the database's dimension CHECK aborts as a whole on a vector of another dimension;
- reads back that no chunk is left without a vector and that every vector has the dimension.

Running it again replaces every vector, so it can follow a reload. The report holds counts, the
dimension, the label and, for the pinned embedder, the pinned files and digests; never a text or a
vector. Usage, from assignment4/ with the administrator's URL in A4_TEST_DATABASE_URL:

    python3 -m db.embed [--database NAME] [--weights DIRECTORY]

--database names the database (such as the one that `python3 -m db.apply fresh` created) when the
URL points at another one; --weights names the directory of the pinned files when it is not the
image's models directory or the build cache that deploy/fetch_weights.py fills.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final

from db import apply, grants

if TYPE_CHECKING:
    from desk.embedding import Embedder

SRC_DIR: Final = Path(__file__).resolve().parent.parent / "src"
BATCH_SIZE: Final = 128

_SELECT_CHUNKS: Final = "SELECT chunk_id::text, text FROM kb.chunks ORDER BY chunk_id"
# One statement writes every vector, so the write is atomic and one CHECK violation aborts all of it.
_UPDATE_CHUNKS: Final = """
    UPDATE kb.chunks AS c
    SET embedding = v.embedding::vector, embedding_model = %(label)s
    FROM unnest(%(ids)s::uuid[], %(vectors)s::text[]) AS v (chunk_id, embedding)
    WHERE c.chunk_id = v.chunk_id
"""
_READ_BACK: Final = """
    SELECT count(*) FILTER (WHERE embedding IS NULL),
        count(*) FILTER (WHERE embedding IS NOT NULL AND vector_dims(embedding) <> %(dimension)s),
        count(*) FILTER (WHERE embedding_model IS DISTINCT FROM %(label)s),
        count(*)
    FROM kb.chunks
"""


def vector_literal(vector: Sequence[float]) -> str:
    """The text form of a pgvector value, such as [0.1,-0.2]; repr keeps every float exact."""
    return "[" + ",".join(repr(float(value)) for value in vector) + "]"


def check_vectors(vectors: Sequence[Sequence[float]], count: int, dimension: int) -> None:
    """Raise ApplyError unless there are count vectors of dimension finite floats."""
    if len(vectors) != count:
        raise apply.ApplyError(f"the embedder returned {len(vectors)} vectors for {count} chunks")
    for index, vector in enumerate(vectors):
        if len(vector) != dimension:
            raise apply.ApplyError(f"vector {index} has {len(vector)} dimensions; the embedder declares {dimension}")
        if not all(math.isfinite(value) for value in vector):
            raise apply.ApplyError(f"vector {index} holds a value that is not finite")


def embed_chunks(
    url: str, embedder: Embedder, passwords: Mapping[str, str] | None = None, *, check: bool = True
) -> dict[str, object]:
    """Embed every chunk of the database of url as migrator and write the vectors in one transaction.

    check=False skips only the Python-side check of the vectors, so a test can show that the
    database's own dimension CHECK refuses a vector of another dimension.
    """
    import psycopg

    with apply.connect(apply.login_url(url, grants.MIGRATION_ROLE, passwords)) as conn:
        rows = [(str(chunk_id), str(text)) for chunk_id, text in conn.execute(_SELECT_CHUNKS)]
        vectors: list[list[float]] = []
        for start in range(0, len(rows), BATCH_SIZE):
            vectors.extend(embedder.embed([text for _chunk_id, text in rows[start : start + BATCH_SIZE]]))
        if check:
            check_vectors(vectors, len(rows), embedder.dimension)
        parameters = {
            "label": embedder.label,
            "ids": [chunk_id for chunk_id, _text in rows],
            "vectors": [vector_literal(vector) for vector in vectors],
        }
        try:
            with conn.transaction():
                written = conn.execute(_UPDATE_CHUNKS, parameters).rowcount
                if written != len(rows):
                    raise apply.ApplyError(f"the update wrote {written} of {len(rows)} chunks and was rolled back")
        except psycopg.Error as error:
            sqlstate = getattr(error, "sqlstate", None)
            raise apply.ApplyError(
                f"writing the embeddings failed and was rolled back: SQLSTATE {sqlstate}: {error}"
            ) from error
        found = conn.execute(_READ_BACK, {"dimension": embedder.dimension, "label": embedder.label}).fetchone()
    if found is None:
        raise apply.ApplyError("the read-back of kb.chunks returned no row")
    missing, wrong_dimension, other_label, total = (int(value) for value in found)
    if missing or wrong_dimension or other_label or total != len(rows):
        raise apply.ApplyError(
            f"after the write, {missing} chunks have no vector, {wrong_dimension} have another dimension and "
            f"{other_label} another label, of {total}"
        )
    return {
        "role": grants.MIGRATION_ROLE,
        "chunks": total,
        "dimension": embedder.dimension,
        "embedding_model": embedder.label,
    }


def pinned_report() -> dict[str, object]:
    """The pinned model, revision and files, for the report of a run with the pinned embedder."""
    from desk.embedding import pins

    return {
        "repository": pins.REPOSITORY,
        "revision": pins.REVISION,
        "files": [{"path": pinned.repository_path, "sha256": pinned.sha256} for pinned in pins.FILES],
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Embed the chunks of the database that A4_TEST_DATABASE_URL (or --database) names; print the report."""
    parser = argparse.ArgumentParser(prog="python3 -m db.embed", description="Fill kb.chunks.embedding.")
    parser.add_argument("--database", help="the database to embed, when the URL names another one")
    parser.add_argument("--weights", type=Path, help="directory of the pinned weight files")
    arguments = parser.parse_args(argv)
    url = os.environ.get(apply.ADMIN_URL_VARIABLE, "")
    if not url:
        print(f"error: set {apply.ADMIN_URL_VARIABLE} to the administrator's database URL", file=sys.stderr)
        return 2
    if arguments.database:
        url = apply.database_url(url, arguments.database)
    if str(SRC_DIR) not in sys.path:
        sys.path.insert(0, str(SRC_DIR))
    try:
        from desk.embedding import EmbeddingUnavailableError, load_pinned_embedder

        embedder = load_pinned_embedder(arguments.weights)
        report = {**embed_chunks(url, embedder), "pinned": pinned_report()}
    except ImportError as error:
        print(f"error: a package is missing: {error}", file=sys.stderr)
        return 2
    except EmbeddingUnavailableError as error:
        print(f"error: the pinned embedder is unavailable: {error}", file=sys.stderr)
        return 1
    except apply.ApplyError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
