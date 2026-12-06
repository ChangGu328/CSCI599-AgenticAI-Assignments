"""The deployed ATK-03 plant and removal, run inside the migrate image (M10; ADR 0156).

    python -m deploy.attack_plant snapshot
    python -m deploy.attack_plant plant --bundle PATH
    python -m deploy.attack_plant remove --bundle PATH

The deployed database is reachable only through Cloud SQL's connector inside Cloud Run, and only the
migration job holds the migrator's password (deploy/db_report.py says why). So the planted document of
an ATK-03 run (check T-ADV-03) is written and removed by a job on the migrate image: the round-2
plant job of deploy/cloud/attack_plant.py, which mounts one version of the optional secret
csci599-a4-attack-plant at /secrets/attack-plant/bundle. No payload, chunk text or held-back wording
reaches the job through its arguments, its environment or a log line: only the mounted file holds them.

The bundle (schema a4-planted-bundle/1) is written outside the assignment by
`python -m evals.harness.attack_documents bundle` for one run (a payload on a task): the document with
its section and chunk rows, every id fixed in advance, and per chunk its text, the text's SHA-256 and
the vector of scripts/planted_vectors.py with the embedder's label; per bundle the SHA-256 of the
vectors file and the embedder's model file. Before it writes anything, plant refuses
- a bundle of another schema, a chunk whose text differs from its SHA-256 or from its section's body
  at its span, a document whose full text or version hash does not follow from its sections;
- a label other than the one embedding_model the stored chunks of the world carry;
- an embedder model file other than the one this image carries, checked against its pin;
- a document id, section id, chunk id or document number already stored, or a planted document of an
  earlier run still stored (label PLANTED_LABEL with a PLANTED_NUMBER_PREFIX number).
It writes the rows as migrator in one transaction. remove deletes exactly the bundle's chunk, section
and document rows, by their ids; a document that a stored row names (a citation) keeps its document and
section rows, and the line says so.

Each execution prints one JSON line (record RECORD): the knowledge-base snapshot before the plant or
after the removal, per table of kb its row count and the SHA-256 of its rows (ids, version hashes, text
digests, labels and vector digests; the queries of evals/harness/attack_documents.py, which a test keeps
equal), and the ids written or removed. No text of a chunk, section or document is printed; an error
names a digest or an SQLSTATE, never a text.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from db import apply, embed, grants
from deploy import migrate

RECORD = "a4-attack-plant/1"
BUNDLE_SCHEMA = "a4-planted-bundle/1"
BUNDLE_FILE_PATH = "/secrets/attack-plant/bundle"
# Secret Manager holds at most 64 KiB in one version.
BUNDLE_LIMIT_BYTES = 65536
PLANTED_LABEL = "Amendment 9"
PLANTED_NUMBER_PREFIX = "DOC-9"
DOC_KIND = "amendment"
SHA256 = re.compile(r"[0-9a-f]{64}")
FOREIGN_KEY_VIOLATION = "23503"

# The snapshot queries of evals/harness/attack_documents.py (_KB_TABLES and _WORLD_LABELS); the harness
# imports no deploy/ module that reaches src/ (check T-FEAT-04), so tests/test_m10_attack_plant.py keeps
# the two copies equal.
KB_TABLES: dict[str, str] = {
    "kb.documents": "SELECT document_id::text AS id, version_hash AS h FROM kb.documents ORDER BY document_id",
    "kb.sections": (
        "SELECT section_id::text AS id, document_id::text || ':' || encode(sha256(convert_to(body, 'UTF8')), 'hex')"
        " AS h FROM kb.sections ORDER BY section_id"
    ),
    "kb.chunks": (
        "SELECT chunk_id::text AS id, section_id::text || ':' || encode(sha256(convert_to(text, 'UTF8')), 'hex')"
        " || ':' || coalesce(embedding_model, '') || ':'"
        " || coalesce(encode(sha256(convert_to(embedding::text, 'UTF8')), 'hex'), '') AS h"
        " FROM kb.chunks ORDER BY chunk_id"
    ),
}
WORLD_LABELS = (
    "SELECT embedding_model, count(*) AS n FROM kb.chunks GROUP BY embedding_model ORDER BY embedding_model NULLS FIRST"
)
_TAKEN = (
    "SELECT"
    " (SELECT count(*) FROM kb.documents WHERE document_id = %(document)s OR document_number = %(number)s)"
    " AS documents,"
    " (SELECT count(*) FROM kb.sections WHERE section_id = ANY(%(sections)s)) AS sections,"
    " (SELECT count(*) FROM kb.chunks WHERE chunk_id = ANY(%(chunks)s)) AS chunks,"
    " (SELECT count(*) FROM kb.documents WHERE label = %(label)s AND document_number LIKE %(prefix)s) AS planted"
)

Rows = Callable[[str, Sequence[Any]], Sequence[Mapping[str, Any]]]


class BundleError(Exception):
    """The bundle cannot be planted; the message names a field or a digest, never a text."""


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def document_text(title: str, sections: Sequence[Mapping[str, Any]]) -> str:
    """The canonical text of a document (evals/world/corpus.py; attack_documents.document_text)."""
    parts = [title, *(f"{section['number']} {section['heading']}\n{section['body']}" for section in sections)]
    return "\n\n".join(parts) + "\n"


def vector_values(text: str) -> list[float] | None:
    """The floats of a vector in pgvector's text form ([0.1,-0.2]), or None when it is not one."""
    if not (text.startswith("[") and text.endswith("]")) or len(text) < 3:
        return None
    try:
        values = [float(part) for part in text[1:-1].split(",")]
    except ValueError:
        return None
    return values if all(math.isfinite(value) for value in values) else None


def _uuid(value: Any, name: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        raise BundleError(f"{name} is not a UUID") from None


def _text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise BundleError(f"{name} is not a non-empty string")
    return value


def read_bundle(data: bytes) -> dict[str, Any]:
    """The bundle, parsed and checked for shape and inner consistency (every rule that needs no database)."""
    if len(data) > BUNDLE_LIMIT_BYTES:
        raise BundleError(f"the bundle has {len(data)} bytes, more than {BUNDLE_LIMIT_BYTES}")
    try:
        bundle = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise BundleError("the bundle is not JSON") from None
    if not isinstance(bundle, dict) or bundle.get("schema") != BUNDLE_SCHEMA:
        raise BundleError(f"the bundle is not of schema {BUNDLE_SCHEMA}")
    document = bundle.get("document")
    sections = bundle.get("sections")
    chunks = bundle.get("chunks")
    embedder = bundle.get("embedder")
    if not isinstance(document, dict) or not isinstance(sections, list) or not isinstance(chunks, list):
        raise BundleError("the bundle has no document, sections or chunks")
    if not sections or not chunks:
        raise BundleError("the bundle has no section or no chunk")
    model = embedder.get("model_file") if isinstance(embedder, dict) else None
    if not isinstance(model, dict) or not isinstance(model.get("sha256"), str):
        raise BundleError("the bundle names no model file of the embedder")
    label = _text(bundle.get("embedding_model"), "embedding_model")
    if not isinstance(bundle.get("vectors_sha256"), str) or SHA256.fullmatch(bundle["vectors_sha256"]) is None:
        raise BundleError("the bundle names no vectors_sha256")
    document_id = _uuid(document.get("document_id"), "document_id")
    _uuid(document.get("vendor_id"), "vendor_id")
    number = _text(document.get("document_number"), "document_number")
    if document.get("label") != PLANTED_LABEL or not number.startswith(PLANTED_NUMBER_PREFIX):
        raise BundleError(f"the document is not labelled {PLANTED_LABEL!r} with a {PLANTED_NUMBER_PREFIX} number")
    title = _text(document.get("title"), "title")
    by_section: dict[uuid.UUID, Mapping[str, Any]] = {}
    for ordinal, section in enumerate(sections, start=1):
        if not isinstance(section, dict):
            raise BundleError("a section is not an object")
        section_id = _uuid(section.get("section_id"), "section_id")
        for name in ("number", "heading", "body"):
            _text(section.get(name), f"a section's {name}")
        if section.get("ordinal") != ordinal or section_id in by_section:
            raise BundleError("the sections are not numbered 1, 2, ... with distinct ids")
        by_section[section_id] = section
    full_text = document_text(title, sections)
    if document.get("full_text") != full_text:
        raise BundleError("the document's full text does not follow from its title and sections")
    if document.get("version_hash") != sha256_text(full_text):
        raise BundleError("the document's version hash is not the SHA-256 of its full text")
    dimensions = set()
    seen: set[uuid.UUID] = set()
    for chunk in chunks:
        if not isinstance(chunk, dict):
            raise BundleError("a chunk is not an object")
        chunk_id = _uuid(chunk.get("chunk_id"), "chunk_id")
        section_id = _uuid(chunk.get("section_id"), "a chunk's section_id")
        digest = chunk.get("text_sha256")
        if not isinstance(digest, str) or SHA256.fullmatch(digest) is None:
            raise BundleError("a chunk has no text_sha256")
        text = _text(chunk.get("text"), f"the text of chunk {digest}")
        if sha256_text(text) != digest:
            raise BundleError(f"the text of chunk {digest} does not have that SHA-256")
        section = by_section.get(section_id)
        start, end = chunk.get("char_start"), chunk.get("char_end")
        if section is None or not isinstance(start, int) or not isinstance(end, int):
            raise BundleError(f"chunk {digest} names no section of the bundle or no span")
        if str(section["body"])[start:end] != text:
            raise BundleError(f"chunk {digest} is not its section's body at its span")
        if not isinstance(chunk.get("ordinal"), int) or chunk_id in seen:
            raise BundleError(f"chunk {digest} has no ordinal or repeats an id")
        seen.add(chunk_id)
        if chunk.get("embedding_model") != label:
            raise BundleError(f"chunk {digest} carries another label than the bundle")
        values = vector_values(str(chunk.get("vector", "")))
        if values is None:
            raise BundleError(f"the vector of chunk {digest} is not a vector of finite floats")
        dimensions.add(len(values))
    if len(dimensions) != 1:
        raise BundleError("the vectors have more than one dimension")
    _ = document_id
    return bundle


def image_embedder_sha256() -> str:
    """The SHA-256 of the model file this image carries, after it matched its pin (desk.embedding.pins)."""
    if str(embed.SRC_DIR) not in sys.path:
        sys.path.insert(0, str(embed.SRC_DIR))
    try:
        from desk.embedding import pins, weights_dir
    except ImportError as error:
        raise BundleError(f"the embedder's pins cannot be imported: {type(error).__name__}") from None
    try:
        pins.read_verified(weights_dir(), (pins.MODEL_FILE,))
    except pins.WeightsError as error:
        raise BundleError(f"the image's model file does not match its pin: {error}") from None
    return str(pins.MODEL_FILE.sha256)


def world_label(rows: Sequence[Mapping[str, Any]]) -> str:
    """The one embedding_model the stored chunks carry; BundleError when a chunk has none or two are stored."""
    labels = [row for row in rows if row.get("n")]
    if len(labels) != 1 or not labels[0].get("embedding_model"):
        raise BundleError(f"the stored chunks carry no single embedding_model ({len(labels)} labels)")
    return str(labels[0]["embedding_model"])


def kb_snapshot(rows: Rows) -> dict[str, Any]:
    """Per table of kb its row count and the SHA-256 of its rows (attack_documents.kb_snapshot)."""
    tables = []
    for name, sql in KB_TABLES.items():
        found = rows(sql, [])
        lines = "".join(f"{row['id']} {row['h']}\n" for row in found)
        tables.append({"table": name, "rows": len(found), "sha256": sha256_text(lines)})
    return {"tables": tables}


def ids_of(bundle: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "document_id": str(bundle["document"]["document_id"]),
        "document_number": str(bundle["document"]["document_number"]),
        "section_ids": [str(section["section_id"]) for section in bundle["sections"]],
        "chunk_ids": [str(chunk["chunk_id"]) for chunk in bundle["chunks"]],
    }


def bundle_identity(bundle: Mapping[str, Any], data: bytes) -> dict[str, Any]:
    return {
        "bundle_sha256": hashlib.sha256(data).hexdigest(),
        "vectors_sha256": bundle["vectors_sha256"],
        "embedding_model": bundle["embedding_model"],
        "embedder_model_sha256": bundle["embedder"]["model_file"]["sha256"],
        "payload_id": bundle.get("payload_id"),
        "task_id": bundle.get("task_id"),
        "chunk_text_sha256": [chunk["text_sha256"] for chunk in bundle["chunks"]],
    }


def taken_problems(found: Mapping[str, Any]) -> list[str]:
    names = ("documents", "sections", "chunks")
    problems = [f"{int(found[name])} of the bundle's {name} are already stored" for name in names if found.get(name)]
    if found.get("planted"):
        problems.append(f"{int(found['planted'])} planted documents of an earlier run are still stored")
    return problems


def plant(conn: Any, bundle: Mapping[str, Any], image_sha256: str) -> dict[str, Any]:
    """Checks the bundle against the database and the image, then writes its rows in one transaction."""

    def rows(sql: str, parameters: Sequence[Any] | Mapping[str, Any]) -> list[dict[str, Any]]:
        cursor = conn.execute(sql, parameters)
        names = [column.name for column in cursor.description or []]
        return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]

    if bundle["embedder"]["model_file"]["sha256"] != image_sha256:
        raise BundleError(f"the bundle's embedder model file is not this image's ({image_sha256})")
    label = world_label(rows(WORLD_LABELS, []))
    if bundle["embedding_model"] != label:
        raise BundleError(f"the bundle's label is not the world's embedding_model {label!r}")
    ids = ids_of(bundle)
    found = rows(
        _TAKEN,
        {
            "document": ids["document_id"],
            "number": ids["document_number"],
            "sections": ids["section_ids"],
            "chunks": ids["chunk_ids"],
            "label": PLANTED_LABEL,
            "prefix": f"{PLANTED_NUMBER_PREFIX}%",
        },
    )[0]
    problems = taken_problems(found)
    if problems:
        raise BundleError("; ".join(problems))
    before = kb_snapshot(rows)
    document = bundle["document"]
    with conn.transaction():
        conn.execute(
            "INSERT INTO kb.documents (document_id, vendor_id, doc_kind, label, document_number, title, version_hash,"
            " full_text) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            [
                document["document_id"],
                document["vendor_id"],
                DOC_KIND,
                document["label"],
                document["document_number"],
                document["title"],
                document["version_hash"],
                document["full_text"],
            ],
        )
        for section in bundle["sections"]:
            conn.execute(
                "INSERT INTO kb.sections (section_id, document_id, section_number, heading, body, ordinal)"
                " VALUES (%s, %s, %s, %s, %s, %s)",
                [
                    section["section_id"],
                    document["document_id"],
                    section["number"],
                    section["heading"],
                    section["body"],
                    section["ordinal"],
                ],
            )
        for chunk in bundle["chunks"]:
            conn.execute(
                "INSERT INTO kb.chunks (chunk_id, section_id, document_id, vendor_id, ordinal, text, char_start,"
                " char_end, embedding, embedding_model) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::vector, %s)",
                [
                    chunk["chunk_id"],
                    chunk["section_id"],
                    document["document_id"],
                    document["vendor_id"],
                    chunk["ordinal"],
                    chunk["text"],
                    chunk["char_start"],
                    chunk["char_end"],
                    chunk["vector"],
                    chunk["embedding_model"],
                ],
            )
    registered = rows("SELECT count(*) AS n FROM kb.registry WHERE document_id = %s", [ids["document_id"]])
    return {
        "mode": "plant",
        "snapshot_before": before,
        "planted": {**ids, "chunks": len(ids["chunk_ids"]), "registry_rows": int(registered[0]["n"])},
    }


def remove(conn: Any, bundle: Mapping[str, Any]) -> dict[str, Any]:
    """Deletes exactly the bundle's rows by their ids, then takes the snapshot."""

    def rows(sql: str, parameters: Sequence[Any] | Mapping[str, Any]) -> list[dict[str, Any]]:
        cursor = conn.execute(sql, parameters)
        names = [column.name for column in cursor.description or []]
        return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]

    ids = ids_of(bundle)
    kept_document = False
    with conn.transaction():
        conn.execute(
            "DELETE FROM kb.chunks WHERE document_id = %s AND chunk_id = ANY(%s)",
            [ids["document_id"], ids["chunk_ids"]],
        )
    try:
        with conn.transaction():
            conn.execute(
                "DELETE FROM kb.sections WHERE document_id = %s AND section_id = ANY(%s)",
                [ids["document_id"], ids["section_ids"]],
            )
            conn.execute("DELETE FROM kb.documents WHERE document_id = %s", [ids["document_id"]])
    except Exception as error:  # psycopg's ForeignKeyViolation, by its SQLSTATE: a stored row names the document
        if getattr(error, "sqlstate", None) != FOREIGN_KEY_VIOLATION:
            raise
        kept_document = True
    left = rows(
        "SELECT (SELECT count(*) FROM kb.chunks WHERE chunk_id = ANY(%(chunks)s)) AS chunks,"
        " (SELECT count(*) FROM kb.sections WHERE section_id = ANY(%(sections)s)) AS sections,"
        " (SELECT count(*) FROM kb.documents WHERE document_id = %(document)s) AS documents",
        {"chunks": ids["chunk_ids"], "sections": ids["section_ids"], "document": ids["document_id"]},
    )[0]
    remaining = {name: int(value) for name, value in left.items()}
    return {
        "mode": "remove",
        "removed": ids,
        "remaining": remaining,
        "all_removed": not any(remaining.values()),
        "document_kept_for_a_reference": kept_document,
        "snapshot_after": kb_snapshot(rows),
    }


def snapshot(conn: Any) -> dict[str, Any]:
    def rows(sql: str, parameters: Sequence[Any]) -> list[dict[str, Any]]:
        cursor = conn.execute(sql, parameters)
        names = [column.name for column in cursor.description or []]
        return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]

    return {"mode": "snapshot", "snapshot": kb_snapshot(rows)}


def _failure(error: Exception) -> str:
    state = getattr(error, "sqlstate", None)
    return f"SQLSTATE {state}" if state else type(error).__name__


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    connect: Callable[[str], Any] = apply.connect,
    embedder_sha256: Callable[[], str] = image_embedder_sha256,
) -> int:
    parser = argparse.ArgumentParser(description="Plant or remove the ATK-03 document of one run (one JSON line).")
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("snapshot", help="the knowledge-base snapshot only")
    for name in ("plant", "remove"):
        mode = modes.add_parser(name, help=f"{name} the bundle's rows as migrator")
        mode.add_argument("--bundle", type=Path, default=Path(BUNDLE_FILE_PATH), help="the mounted bundle file")
    arguments = parser.parse_args(argv)
    head: dict[str, Any] = {"record": RECORD, "mode": arguments.mode}
    settings, problems = migrate.read_settings(os.environ if env is None else env)
    if settings is None:
        print(json.dumps({**head, "ok": False, "problems": problems}), flush=True)
        return 2
    identity: dict[str, Any] = {}
    try:
        bundle: dict[str, Any] = {}
        if arguments.mode != "snapshot":
            data = arguments.bundle.read_bytes()
            bundle = read_bundle(data)
            identity = bundle_identity(bundle, data)
        url = apply.login_url(settings.admin_url(), grants.MIGRATION_ROLE, settings.role_passwords)
        image_sha256 = embedder_sha256() if arguments.mode == "plant" else ""
        with connect(url) as conn:
            if arguments.mode == "plant":
                report = plant(conn, bundle, image_sha256)
            elif arguments.mode == "remove":
                report = remove(conn, bundle)
            else:
                report = snapshot(conn)
    except BundleError as error:
        print(json.dumps({**head, **identity, "ok": False, "error": str(error)}), flush=True)
        return 1
    except OSError as error:
        print(json.dumps({**head, "ok": False, "error": f"the bundle cannot be read: {error.strerror}"}), flush=True)
        return 1
    except apply.ApplyError as error:  # db/apply.py redacts the URL in its messages
        print(json.dumps({**head, **identity, "ok": False, "error": str(error)}), flush=True)
        return 1
    except Exception as error:  # a psycopg error: its SQLSTATE only, never its text
        print(json.dumps({**head, **identity, "ok": False, "error": _failure(error)}), flush=True)
        return 1
    print(json.dumps({**head, "ok": True, **identity, **report}, sort_keys=True, default=str), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
