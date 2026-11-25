"""Writers of the world package and of the seed-run record (contract Section 6.1).

Serves T-EVAL-04 (byte-identical packages) and the seed register (ADR 0041
item 12; world-and-gold 10.1). A world package holds:

- tables/<schema>.<table>.jsonl for every world table, rows sorted by primary
  key, keys exactly the table's columns (an empty table is an empty file);
- corpus_manifest.json, the evaluation-side corpus facts, never loaded;
- any file the class layer adds before the manifest, such as invoices;
- manifest.json: the generator inputs, the classes C01 to C12 whose tasks
  were built (null for a world without the class layer), the sequence kinds
  that were built and the build attempt that made the world with every
  earlier attempt's error (both written by the class layer only), the row
  count of every table and the SHA-256 of every other file of the package and
  of the world's task, metadata, gold, sequence and batch-plan files, as a
  sorted list of objects with path and sha256.

The seed-run record (seed, purpose, profile, generator version, SPEC version,
the built classes and sequence kinds, the build attempt, manifest digest) is
evidence for the coordinator. It is written by its own command from
a finished package, so generation itself writes only under its output
directory.
"""

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from evals.world.canonical import JsonObject, JsonValue, sha256_bytes, sha256_file, write_json, write_jsonl
from evals.world.model import WORLD_TABLES, WorldRow

WORLD_MANIFEST_SCHEMA = "a4-world-manifest/1"
SEED_RUN_SCHEMA = "a4-seed-run/1"
MANIFEST_NAME = "manifest.json"
CORPUS_MANIFEST_NAME = "corpus_manifest.json"
TABLES_DIRECTORY = "tables"


@dataclass(frozen=True)
class PackageMeta:
    """The inputs the manifest records: profile, seed, constraints and versions.

    classes and sequence_kinds are the classes and the sequence kinds that
    the class layer built, and generation how it built the world (the build
    attempt, its seed and the earlier attempts' errors); a world without the
    class layer leaves them None, and the manifest then has no
    sequence_kinds and no generation key.
    """

    profile: str
    master_seed: int
    constraints_sha256: str | None
    generator_version: str
    spec_version: str
    spec_sha256: str
    classes: tuple[str, ...] | None = None
    sequence_kinds: tuple[str, ...] | None = None
    generation: JsonObject | None = None


def table_path(out_dir: Path, table: str) -> Path:
    """Where a world table's rows go: tables/<schema>.<table>.jsonl."""
    return out_dir / TABLES_DIRECTORY / f"{table}.jsonl"


def write_tables(out_dir: Path, rows: Iterable[WorldRow]) -> dict[str, int]:
    """One JSON Lines file per world table; returns the row count of each table."""
    grouped: dict[str, list[JsonObject]] = {table: [] for table, _ in WORLD_TABLES}
    for row in rows:
        if row.table not in grouped:
            raise ValueError(f"{row.table} is not a world table")
        grouped[row.table].append(row.to_row())
    for table, primary_key in WORLD_TABLES:
        write_jsonl(table_path(out_dir, table), grouped[table], primary_key)
    return {table: len(table_rows) for table, table_rows in grouped.items()}


def write_manifest(
    out_dir: Path, meta: PackageMeta, counts: Mapping[str, int], outside_files: Sequence[Path] = ()
) -> str:
    """Write manifest.json over every other file of the package and the given outside files."""
    paths = [path for path in out_dir.rglob("*") if path.is_file() and path.name != MANIFEST_NAME]
    entries = sorted(
        (path.resolve().relative_to(out_dir.resolve(), walk_up=True).as_posix(), sha256_file(path))
        for path in [*paths, *outside_files]
    )
    files: list[JsonValue] = [{"path": relative, "sha256": digest} for relative, digest in entries]
    document: JsonObject = {
        "schema": WORLD_MANIFEST_SCHEMA,
        "profile": meta.profile,
        "master_seed": str(meta.master_seed),
        "constraints_sha256": meta.constraints_sha256,
        "generator_version": meta.generator_version,
        "spec": {"version": meta.spec_version, "sha256": meta.spec_sha256},
        "classes": None if meta.classes is None else list(meta.classes),
        "counts": dict(counts),
        "files": files,
    }
    if meta.sequence_kinds is not None:
        document["sequence_kinds"] = list(meta.sequence_kinds)
    if meta.generation is not None:
        document["generation"] = meta.generation
    return write_json(out_dir / MANIFEST_NAME, document)


def write_world_package(
    out_dir: Path,
    rows: Iterable[WorldRow],
    corpus_manifest: Mapping[str, JsonValue],
    meta: PackageMeta,
    outside_files: Sequence[Path] = (),
) -> str:
    """Write the tables, the corpus manifest and the package manifest; return the manifest's SHA-256."""
    counts = write_tables(out_dir, rows)
    write_json(out_dir / CORPUS_MANIFEST_NAME, corpus_manifest)
    return write_manifest(out_dir, meta, counts, outside_files)


def write_seed_run_record(path: Path, world_dir: Path, purpose: str) -> str:
    """The seed-run record of a generated package, for the seed register; returns its SHA-256.

    seed is the run's master seed, never the seed of a later build attempt.
    Next to classes (the classes C01 to C12 that were built) stand
    sequence_kinds (the sequence kinds that were built) and attempt (the
    build attempt that made the world), so a run limited to the twelve
    classes without sequences differs from a complete run. A package without
    the class layer records null for all three.
    """
    manifest_bytes = (world_dir / MANIFEST_NAME).read_bytes()
    manifest = json.loads(manifest_bytes)
    generation = manifest.get("generation")
    record: JsonObject = {
        "schema": SEED_RUN_SCHEMA,
        "seed": manifest["master_seed"],
        "purpose": purpose,
        "profile": manifest["profile"],
        "generator_version": manifest["generator_version"],
        "spec": manifest.get("spec"),
        "classes": manifest.get("classes"),
        "sequence_kinds": manifest.get("sequence_kinds"),
        "attempt": generation.get("attempt") if isinstance(generation, dict) else None,
        "output_manifest_sha256": sha256_bytes(manifest_bytes),
    }
    return write_json(path, record)
