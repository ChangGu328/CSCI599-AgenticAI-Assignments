"""Command line of the world generator: python3 -m evals.world <command>.

- generate --profile dev|demo|sealed|rerun --seed <seed> --out <directory>
  [--constraints <file>] [--classes C02,C03]: generate the world of a profile
  and seed into a new or empty directory, laid out as contract Section 10.1
  lays out assignment4/: the world package and invoices under
  evals/worlds/<profile>/, and the task inputs, metadata, batch plan, gold and
  sequences under evals/tasks, evals/meta, evals/gold and evals/sequences.
  A seed is a decimal integer or 0x followed by hexadecimal digits, from 0 to
  2**256 - 1 (test-set specification 8, rule S2). The demo profile needs the
  recorded constraints file (evals/constraints/demo.json, schema
  a4-demo-constraints/1), which evals.world.demo validates before anything is
  built; no other profile takes one. --classes limits a
  development run to the listed classes: the plan stays whole, only those
  tasks are built, and the manifest and batch plan say so; a sequence is
  built only when --classes also lists its kind (S-POS, S-OTHER, S-STALE).
- seed-record --world <directory> --purpose <text> --out <file>: write the
  seed-run record of a generated package for the seed register.

Exit status: 0 on success, 1 when the output directory is not empty or the
world cannot be generated, 2 on a usage error. A world that cannot be
generated (GenerationError, PlanError, ids.WorldDrawError, an unreadable
constraints file) is reported as one line on standard error, without a
traceback. Nothing here reads the clock, the environment or the network;
rendering the invoices needs reportlab.
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from evals.world import demo, vocab
from evals.world.build import GenerationError, build_world
from evals.world.canonical import JsonObject
from evals.world.emit import emit_world
from evals.world.ids import WorldDrawError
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
    unknown = [class_id for class_id in chosen if class_id not in (*vocab.CLASSES, *vocab.SEQUENCE_KINDS)]
    if not chosen or unknown:
        raise argparse.ArgumentTypeError(
            f"--classes takes class ids of {', '.join(vocab.CLASSES)} and sequence kinds of "
            f"{', '.join(vocab.SEQUENCE_KINDS)}"
        )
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


def _demo_constraints(path: Path) -> tuple[JsonObject, str]:
    """The demo profile's recorded constraints, validated by evals.world.demo (SPEC 9, D5)."""
    recorded = demo.read_constraints(path)
    return recorded.document, recorded.sha256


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
        document, digest = _demo_constraints(constraints) if constraints is not None else (None, None)
        generated = build_world(profile, seed, constraints=document, classes=classes)
        emitted = emit_world(generated, out, constraints_sha256=digest)
    except (GenerationError, PlanError, WorldDrawError, OSError, ValueError) as error:
        print(f"the world cannot be generated: {_one_line(error)}", file=sys.stderr)
        return 1
    print(
        f"wrote the {profile} world of seed {seed} (build attempt {generated.attempt}): {len(generated.tasks)} "
        f"tasks, {len(generated.sequences)} sequences, manifest sha256 {emitted.manifest_sha256}"
    )
    return 0


def _one_line(error: BaseException) -> str:
    """An error's message on one line: every run of white space, line breaks included, as one space."""
    return " ".join(str(error).split()) or type(error).__name__


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    if arguments.command == "generate":
        return generate(arguments.profile, arguments.seed, arguments.out, arguments.constraints, arguments.classes)
    digest = write_seed_run_record(arguments.out, arguments.world, arguments.purpose)
    print(f"wrote the seed-run record {arguments.out} (sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
