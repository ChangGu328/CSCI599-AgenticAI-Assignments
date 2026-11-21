"""Command line of the world generator: python3 -m evals.world <command>.

- generate --profile dev --seed <integer> --out <directory>: write the world
  package of a seed into a new or empty directory. For now the package holds
  the foundations world (company settings, the payables policy, 40 vendors
  with personas, items, contracts, decoys, background orders, receipts, posted
  history and vendor records) and no tasks.
- seed-record --world <directory> --purpose <text> --out <file>: write the
  seed-run record of a generated package for the seed register.

Exit status: 0 on success, 1 when the output directory is not empty, 2 on a
usage error. Nothing here reads the clock, the environment or the network.
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from evals.world import GENERATOR_VERSION, SPEC_SHA256, SPEC_VERSION
from evals.world.foundations import build_foundations_world
from evals.world.package import PackageMeta, write_seed_run_record, write_world_package
from evals.world.rng import MAX_SEED

PROFILES = ("dev",)


def _seed(text: str) -> int:
    if not text.isascii() or not text.isdigit() or int(text) > MAX_SEED:
        raise argparse.ArgumentTypeError(f"a seed is a decimal integer from 0 to {MAX_SEED}")
    return int(text)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python3 -m evals.world", description="Seeded world generator (M2).")
    commands = parser.add_subparsers(dest="command", required=True)
    generate = commands.add_parser("generate", help="write the world package of a seed")
    generate.add_argument("--profile", choices=PROFILES, required=True)
    generate.add_argument("--seed", type=_seed, required=True)
    generate.add_argument("--out", type=Path, required=True)
    record = commands.add_parser("seed-record", help="write the seed-run record of a generated package")
    record.add_argument("--world", type=Path, required=True)
    record.add_argument("--purpose", required=True)
    record.add_argument("--out", type=Path, required=True)
    return parser


def generate(profile: str, seed: int, out: Path) -> int:
    """Write the package of a seed into out, which must be absent or empty."""
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        print(f"refused: {out} exists and is not an empty directory", file=sys.stderr)
        return 1
    world = build_foundations_world(seed)
    meta = PackageMeta(profile, seed, None, GENERATOR_VERSION, SPEC_VERSION, SPEC_SHA256)
    digest = write_world_package(out, world.rows(), world.corpus_manifest(), meta)
    print(f"wrote the {profile} world of seed {seed} to {out} (manifest sha256 {digest})")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    if arguments.command == "generate":
        return generate(arguments.profile, arguments.seed, arguments.out)
    digest = write_seed_run_record(arguments.out, arguments.world, arguments.purpose)
    print(f"wrote the seed-run record {arguments.out} (sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
