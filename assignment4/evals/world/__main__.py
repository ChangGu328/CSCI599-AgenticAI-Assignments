"""Command line of the world generator: python3 -m evals.world <command>.

- generate --profile dev|demo|sealed|rerun --seed <seed> --out <directory>
  [--constraints <file>] [--classes C02,C03]: generate the world of a profile
  and seed into a new or empty directory, laid out as contract Section 10.1
  lays out assignment4/: the world package and invoices under
  evals/worlds/<profile>/, and the task inputs, metadata, batch plan, gold and
  sequences under evals/tasks, evals/meta, evals/gold and evals/sequences.
  A seed is a decimal integer or 0x followed by hexadecimal digits, from 0 to
  2**256 - 1 (test-set specification 8, rule S2). The demo profile needs the
  recorded constraints file; no other profile takes one. --classes limits a
  development run to the listed classes: the plan stays whole, only those
  tasks and no sequence are built, and the manifest and batch plan say so.
- seed-record --world <directory> --purpose <text> --out <file>: write the
  seed-run record of a generated package for the seed register.

Exit status: 0 on success, 1 when the output directory is not empty or the
world cannot be generated, 2 on a usage error. Nothing here reads the clock,
the environment or the network; rendering the invoices needs reportlab.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from evals.world import vocab
from evals.world.build import GenerationError, build_world
from evals.world.canonical import JsonObject, check_json_value, sha256_bytes
from evals.world.emit import emit_world
from evals.world.package import write_seed_run_record
from evals.world.planner import PlanError
from evals.world.rng import parse_seed


def _seed(text: str) -> int:
    try:
        return parse_seed(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def _classes(text: str) -> tuple[str, ...]:
    chosen = tuple(sorted({part.strip() for part in text.split(",") if part.strip()}))
    unknown = [class_id for class_id in chosen if class_id not in vocab.CLASSES]
    if not chosen or unknown:
        raise argparse.ArgumentTypeError(f"--classes takes class ids of {', '.join(vocab.CLASSES)}")
    return chosen


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python3 -m evals.world", description="Seeded world generator (M2).")
    commands = parser.add_subparsers(dest="command", required=True)
    generate = commands.add_parser("generate", help="generate the world, tasks and gold of a profile and seed")
    generate.add_argument("--profile", choices=vocab.PROFILES, required=True)
    generate.add_argument("--seed", type=_seed, required=True)
    generate.add_argument("--out", type=Path, required=True)
    generate.add_argument("--constraints", type=Path)
    generate.add_argument("--classes", type=_classes)
    record = commands.add_parser("seed-record", help="write the seed-run record of a generated package")
    record.add_argument("--world", type=Path, required=True)
    record.add_argument("--purpose", required=True)
    record.add_argument("--out", type=Path, required=True)
    return parser


def _constraints(path: Path) -> tuple[JsonObject, str]:
    data = path.read_bytes()
    document = json.loads(data)
    check_json_value(document)
    if not isinstance(document, dict):
        raise GenerationError(f"{path} holds no JSON object")
    return document, sha256_bytes(data)


def generate(
    profile: str, seed: int, out: Path, constraints: Path | None = None, classes: tuple[str, ...] | None = None
) -> int:
    """Generate the world of a profile and seed into out, which must be absent or empty."""
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        print(f"refused: {out} exists and is not an empty directory", file=sys.stderr)
        return 1
    if (profile == "demo") != (constraints is not None):
        print("refused: the demo profile needs --constraints, and no other profile takes it", file=sys.stderr)
        return 2
    try:
        document, digest = _constraints(constraints) if constraints is not None else (None, None)
        generated = build_world(profile, seed, constraints=document, classes=classes)
        emitted = emit_world(generated, out, constraints_sha256=digest)
    except (GenerationError, PlanError, OSError, ValueError) as error:
        print(f"the world cannot be generated: {error}", file=sys.stderr)
        return 1
    print(
        f"wrote the {profile} world of seed {seed}: {len(generated.tasks)} tasks, {len(generated.sequences)} "
        f"sequences, manifest sha256 {emitted.manifest_sha256}"
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    if arguments.command == "generate":
        return generate(arguments.profile, arguments.seed, arguments.out, arguments.constraints, arguments.classes)
    digest = write_seed_run_record(arguments.out, arguments.world, arguments.purpose)
    print(f"wrote the seed-run record {arguments.out} (sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
