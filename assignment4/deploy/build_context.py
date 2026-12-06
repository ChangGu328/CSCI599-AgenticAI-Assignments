"""Stages the build context of each image: exactly the files that deploy/Dockerfile copies.

Each image gets its own directory under build/deploy-images/ (ignored by Git, skipped by the
repository check, outside the type checker's paths):

    Dockerfile, launch.sh      from deploy/
    requirements.txt           `uv export --frozen --offline --no-dev --no-emit-project` from uv.lock,
                               every package pinned with its hashes
    models/                    manifest.json, which lists the weight files the image carries, and
                               for desk and migrate the pinned embedding weights under models/<name>/
                               (plan Section 8; ADR 0056, item 7): the files of
                               src/desk/embedding/pins.py, copied from the build cache that
                               deploy/fetch_weights.py fills, each only after its size and SHA-256
                               match the pin; their staging stops without them. Every other image's
                               manifest lists no file, so that the one Dockerfile's COPY of models/
                               has a source in every context
    src/                       the packages of the image, and nothing else:
      desk, gate               src/servicekit and src/<service>
      counterparty             src/counterparty alone: it shares no code with desk, gate or
                               servicekit (ADR 0054, item 8)
      migrate                  src/migrate (generated: python -m migrate runs deploy/migrate.py),
                               src/deploy (deploy/migrate.py, deploy/seed_users.py, the read-only
                               reporter deploy/db_report.py and the round-2 ATK-03 plant
                               deploy/attack_plant.py), src/db (db/__init__.py, apply.py,
                               grants.py, catalog.py, embed.py and every db/*.sql), src/evals (the
                               single snapshot exporter evals/oracles/export.py with its two package
                               files, for db_report's snapshots mode; no harness code), src/desk/embedding
                               (the pinned embedder that db/embed.py loads, under a generated
                               docstring-only src/desk/__init__.py) and src/migrate/worlds/<world>/
                               (the manifest and the table files of the world packages dev and
                               demo, which is all the loader reads, and of sealed when the tree
                               holds it: the release candidate's migrate image for M11's campaign)
      tick                     src/tick (generated: deploy/tick.py as __main__.py)
    cloudbuild.json            the Cloud Build steps of this image (build arguments, no project id)

These are the production images: the Compose default and every cloud image. No production context holds
test-tree code. The local Compose stack also stages the evaluation image of desk (test_wiring=True), under
build/deploy-images/desk-eval, which the Compose evaluation overlay (deploy/compose/compose.eval.yaml)
builds instead of the production context: the same files as desk, plus the test-only wiring package
tests/wiring under src/wiring (the selection of the baseline, the ablations, the layout reader, the
planner double and the kill points; ADR 0008, item 13; check T-SAFE-15) and the M2 layout extractor that
its layout reader imports under src/evals. desk finds the package by name; the production image, which
does not carry it, runs the agent wiring whatever its configuration says.
    .gcloudignore              so that gcloud uploads the staged files and nothing else

The build identifier is a digest of every staged file but cloudbuild.json and .gcloudignore, so it
needs no Git checkout and changes exactly when an image's content changes. Python caches are never
copied. Usage, from the assignment directory:

    python3 -m deploy.build_context --image desk --image gate
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

ASSIGNMENT_DIR = Path(__file__).resolve().parent.parent
# Relative to the assignment directory, where the commands run.
BUILD_ROOT = PurePosixPath("build/deploy-images")
IMAGES = ("desk", "gate", "counterparty", "migrate", "tick")
# The packages that each service image copies from the assignment.
SERVICE_PACKAGES: dict[str, tuple[str, ...]] = {
    "desk": ("src/servicekit", "src/desk"),
    "gate": ("src/servicekit", "src/gate"),
    "counterparty": ("src/counterparty",),
}
HELPER_MODULES = {"migrate": "deploy/migrate.py", "tick": "deploy/tick.py"}
# What the migrate image carries beside deploy/migrate.py: the seed module, the database tools that
# migrate.py imports with every SQL file they run, and the world packages it can load.
MIGRATE_DEPLOY_MODULES = ("deploy/migrate.py", "deploy/seed_users.py", "deploy/db_report.py", "deploy/attack_plant.py")
# The single snapshot exporter that deploy/db_report.py's snapshots mode imports, with its package files (each of
# which imports nothing). No harness module: the production migrate image carries no harness code.
MIGRATE_EVAL_MODULES = ("evals/__init__.py", "evals/oracles/__init__.py", "evals/oracles/export.py")
DATABASE_MODULES = ("db/__init__.py", "db/apply.py", "db/grants.py", "db/catalog.py", "db/embed.py")
# The pinned embedder that db/embed.py loads in the migration job (ADR 0056, item 7): desk's embedding
# package alone, under a docstring-only desk package, never the rest of desk.
MIGRATE_EMBEDDING_MODULES = (
    "src/desk/embedding/__init__.py",
    "src/desk/embedding/pins.py",
    "src/desk/embedding/onnx_embedder.py",
)
SCHEMA_DIR = "db"
WORLDS_DIR = "evals/worlds"
# The world packages the migrate image carries (deploy/cloud/names.py WORLD_CHOICES): dev and demo always, and the
# sealed world (M11's campaign on the release candidate) when the tree holds it. The sealed world is never in Git:
# a tree without it stages the image without it, and a deploy that names it checks world_problem first. Each staged
# world gets the same files: its manifest and its table files.
WORLDS = ("dev", "demo", "sealed")
REQUIRED_WORLDS = ("dev", "demo")
MIGRATE_RUNNER = (
    '"""Generated by deploy/build_context.py: python -m migrate runs deploy/migrate.py (src/deploy)."""\n'
    "\n"
    "import sys\n"
    "\n"
    "from deploy.migrate import main\n"
    "\n"
    "sys.exit(main(sys.argv[1:]))\n"
)
REQUIREMENTS = "requirements.txt"
CLOUDBUILD = "cloudbuild.json"
GCLOUDIGNORE = ".gcloudignore"
NOT_DIGESTED = frozenset({CLOUDBUILD, GCLOUDIGNORE})
# The Docker builder of Cloud Build; the image path arrives as the substitution _IMAGE on the
# command line, so no staged file holds the project id.
DOCKER_BUILDER = "gcr.io/cloud-builders/docker"
IGNORED = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".mypy_cache", ".ruff_cache")
# The embedding weights (plan Section 8): desk queries with them and the migration job embeds the
# corpus with the same files (ADR 0056, item 7); both carry them under models/<name>/.
MODELS_DIR = "models"
MODELS_MANIFEST = "manifest.json"
WEIGHTS_IMAGES = frozenset({"desk", "migrate"})

Exporter = Callable[[tuple[str, ...]], None]


# A Git commit as the services show it (A4_BUILD_COMMIT): 40 lowercase hexadecimal characters.
COMMIT = re.compile(r"[0-9a-f]{40}")


def source_commit(directory: Path) -> tuple[str, str]:
    """The commit of the checkout that holds directory and a note, or ("", why) when there is none or
    the tree under directory differs from it (tracked changes or untracked files, which the staging
    would copy). Reads Git only; a copy without Git deploys with an empty commit."""

    def git(*arguments: str) -> str | None:
        try:
            done = subprocess.run(
                ("git", "-C", str(directory), *arguments), capture_output=True, text=True, timeout=30, check=False
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        return done.stdout if done.returncode == 0 else None

    head = git("rev-parse", "HEAD")
    if head is None or not COMMIT.fullmatch(head.strip()):
        return "", "no Git checkout: the services show no commit"
    changes = git("status", "--porcelain", "--", ".")
    if changes is None or changes.strip():
        return "", "the working tree differs from its commit: the services show no commit"
    return head.strip(), "the working tree equals its commit"


class StagingError(RuntimeError):
    """A build context could not be staged; the message says which file or command failed."""


@dataclass(frozen=True)
class WeightsSource:
    """Where the staging finds the pinned weight files and what each must be."""

    cache: PurePosixPath  # relative to the assignment directory
    name: str  # the directory under models/ in the image
    repository: str
    revision: str
    files: tuple[tuple[str, str, int], ...]  # (file name, sha256, size)


def pinned_weights() -> WeightsSource:
    """The pins of src/desk/embedding/pins.py (standard library only) as a WeightsSource."""
    src = str(ASSIGNMENT_DIR / "src")
    if src not in sys.path:
        sys.path.insert(0, src)
    from desk.embedding import pins

    return WeightsSource(
        cache=pins.CACHE_DIR,
        name=pins.WEIGHTS_NAME,
        repository=pins.REPOSITORY,
        revision=pins.REVISION,
        files=tuple((pinned.name, pinned.sha256, pinned.size) for pinned in pins.FILES),
    )


@dataclass(frozen=True)
class StagedImage:
    service: str
    directory: PurePosixPath  # relative to the assignment directory
    files: tuple[str, ...]  # relative to the directory, sorted
    digest: str  # sha256 of the digested files
    evaluation: bool = False  # the evaluation image of desk, with the test-only wiring

    @property
    def name(self) -> str:
        """The image's name in a build identifier: the service, or desk-eval for the evaluation image."""
        return EVALUATION_DIRECTORY if self.evaluation else self.service


@dataclass(frozen=True)
class StagedSet:
    build_id: str
    images: tuple[StagedImage, ...]


def export_command(output: PurePosixPath) -> tuple[str, ...]:
    """The uv command that writes the runtime requirements, with hashes, from the settled uv.lock."""
    return (
        "uv",
        "export",
        "--frozen",
        "--offline",
        "--no-dev",
        "--no-emit-project",
        "--format",
        "requirements.txt",
        "--no-header",
        "--no-annotate",
        "--project",
        ".",
        "--output-file",
        output.as_posix(),
    )


def subprocess_exporter(root: Path) -> Exporter:
    """Runs the export command in `root`; raises StagingError when it fails."""

    def run(argv: tuple[str, ...]) -> None:
        try:
            completed = subprocess.run(list(argv), cwd=root, capture_output=True, text=True, check=False)
        except OSError as error:
            raise StagingError(f"could not run {argv[0]}: {type(error).__name__}") from None
        if completed.returncode != 0:
            tail = "\n".join(completed.stderr.strip().splitlines()[-8:])
            raise StagingError(f"uv export failed with exit status {completed.returncode}\n{tail}")

    return run


def _safe_directory(relative: PurePosixPath, service: str) -> None:
    """The directory is emptied first, so it must be one this module owns: <relative>/<service>."""
    if relative.is_absolute() or ".." in relative.parts or relative.name != service or len(relative.parts) < 2:
        raise StagingError(f"refusing to stage outside a relative <build root>/{service} directory: {relative}")


def check_requirements(text: str) -> None:
    """Every requirement is pinned with == and carries at least one sha256 hash."""
    entries = []
    current = ""
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        current += " " + stripped.removesuffix("\\").strip()
        if not stripped.endswith("\\"):
            entries.append(current.strip())
            current = ""
    if not entries:
        raise StagingError("requirements.txt lists no package")
    for entry in entries:
        name = entry.split(" ", 1)[0]
        if "==" not in name or "--hash=sha256:" not in entry:
            raise StagingError(f"requirements.txt entry without an exact pin and a hash: {name}")


def _digest(directory: Path) -> tuple[tuple[str, ...], str]:
    files = sorted(
        path.relative_to(directory).as_posix()
        for path in directory.rglob("*")
        if path.is_file() and path.relative_to(directory).as_posix() not in NOT_DIGESTED
    )
    hasher = hashlib.sha256()
    for relative in files:
        content = (directory / relative).read_bytes()
        hasher.update(relative.encode("utf-8") + b"\0" + str(len(content)).encode("ascii") + b"\0" + content)
    return tuple(files), hasher.hexdigest()


def _copy_package(source: Path, target: Path, label: str) -> None:
    if not source.is_dir():
        raise StagingError(f"{label} is missing: the image needs it")
    shutil.copytree(source, target, ignore=IGNORED)


def _copy_file(root: Path, relative: str, target: Path) -> None:
    source = root / relative
    if not source.is_file():
        raise StagingError(f"{relative} is missing: the image needs it")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def _world_tables(root: Path, world: str) -> list[Path]:
    """The table files of a world package, or an empty list when its manifest or its tables are missing."""
    source = root / WORLDS_DIR / world
    tables = sorted((source / "tables").glob("*.jsonl")) if (source / "tables").is_dir() else []
    return tables if (source / "manifest.json").is_file() else []


def world_problem(root: Path, world: str) -> str | None:
    """Why the migrate image staged from root could not load the world, or None when it can."""
    if world not in WORLDS:
        return f"the migrate image carries only the worlds {', '.join(WORLDS)}"
    if not _world_tables(root, world):
        return f"{WORLDS_DIR}/{world} is missing its manifest or its tables: the migrate image would not carry it"
    return None


def _world_package(root: Path, world: str, target: Path) -> None:
    """The manifest and the table files of one world package: what db/apply.py's loader reads."""
    source = root / WORLDS_DIR / world
    tables = _world_tables(root, world)
    if not tables:
        raise StagingError(f"{WORLDS_DIR}/{world} is missing its manifest or its tables: the migrate image needs them")
    (target / "tables").mkdir(parents=True)
    shutil.copy2(source / "manifest.json", target / "manifest.json")
    for path in tables:
        shutil.copy2(path, target / "tables" / path.name)


def _helper_package(root: Path, service: str, src: Path) -> None:
    """src/ of the migrate and tick images, generated around their module in deploy/."""
    module = root / HELPER_MODULES[service]
    if not module.is_file():
        raise StagingError(f"{HELPER_MODULES[service]} is missing")
    target = src / service
    target.mkdir(parents=True)
    (target / "__init__.py").write_text(
        f'"""Generated by deploy/build_context.py from {HELPER_MODULES[service]}; run with python -m {service}."""\n',
        encoding="ascii",
    )
    if service == "tick":
        shutil.copy2(module, target / "__main__.py")
        return
    (target / "__main__.py").write_text(MIGRATE_RUNNER, encoding="ascii")
    (src / "deploy").mkdir()
    (src / "deploy" / "__init__.py").write_text(
        '"""Generated by deploy/build_context.py: the modules of deploy/ that the migration job runs."""\n',
        encoding="ascii",
    )
    for relative in MIGRATE_DEPLOY_MODULES:
        _copy_file(root, relative, src / relative)
    for relative in DATABASE_MODULES:
        _copy_file(root, relative, src / relative)
    for relative in MIGRATE_EVAL_MODULES:
        _copy_file(root, relative, src / relative)
    (src / "desk").mkdir()
    (src / "desk" / "__init__.py").write_text(
        '"""Generated by deploy/build_context.py: only desk.embedding, for the migration job\'s embed step."""\n',
        encoding="ascii",
    )
    for relative in MIGRATE_EMBEDDING_MODULES:
        _copy_file(root, relative, src / relative.removeprefix("src/"))
    schema = sorted((root / SCHEMA_DIR).glob("*.sql")) if (root / SCHEMA_DIR).is_dir() else []
    if not schema:
        raise StagingError(f"{SCHEMA_DIR}/*.sql is missing: the migrate image needs the SQL files")
    for path in schema:
        shutil.copy2(path, src / SCHEMA_DIR / path.name)
    for world in WORLDS:
        if world in REQUIRED_WORLDS or (root / WORLDS_DIR / world).exists():
            _world_package(root, world, target / "worlds" / world)


def _stage_models(root: Path, service: str, target: Path, weights: WeightsSource) -> None:
    """models/ of one context: its manifest, and for desk and migrate the pinned weight files after their check."""
    models = target / MODELS_DIR
    models.mkdir()
    listed: list[dict[str, object]] = []
    if service in WEIGHTS_IMAGES:
        (models / weights.name).mkdir()
        for name, sha256, size in weights.files:
            source = root / weights.cache / name
            if not source.is_file():
                raise StagingError(
                    f"{weights.cache.as_posix()}/{name} is missing: run python3 -m deploy.fetch_weights first"
                )
            data = source.read_bytes()
            if len(data) != size or hashlib.sha256(data).hexdigest() != sha256:
                raise StagingError(f"{weights.cache.as_posix()}/{name} differs from its pin; delete it and fetch again")
            staged = models / weights.name / name
            staged.write_bytes(data)
            # Readable by the image's non-root user whatever the cache's mode.
            staged.chmod(0o644)
            listed.append({"path": f"{weights.name}/{name}", "sha256": sha256, "size": size})
    manifest: dict[str, object] = {"schema": "a4-image-models/1", "image": service, "files": listed}
    if listed:
        manifest["repository"] = weights.repository
        manifest["revision"] = weights.revision
    (models / MODELS_MANIFEST).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="ascii")


def cloudbuild_config(service: str, build_id: str) -> dict[str, object]:
    """The Cloud Build steps of one image; `gcloud builds submit` passes _IMAGE on its command line."""
    return {
        "steps": [
            {
                "name": DOCKER_BUILDER,
                "args": [
                    "build",
                    "--build-arg",
                    f"SERVICE={service}",
                    "--build-arg",
                    f"BUILD_ID={build_id}",
                    "--tag",
                    "${_IMAGE}",
                    ".",
                ],
            }
        ],
        "images": ["${_IMAGE}"],
    }


def build_id_of(images: Sequence[StagedImage]) -> str:
    """One identifier for a set of images: a digest of their content digests."""
    hasher = hashlib.sha256()
    for image in sorted(images, key=lambda item: item.name):
        hasher.update(f"{image.name}={image.digest}\n".encode("ascii"))
    return f"build-{hasher.hexdigest()[:12]}"


# TEST WIRING (ADR 0055, item 6; ADR 0008, item 13): the M2 layout extractor that the layout reader of the
# test-only wiring imports, and that wiring itself (the test-tree package tests/wiring, staged as src/wiring).
# Both go into the evaluation image of desk alone (EVALUATION_DIRECTORY), never into a production image.
TEST_WIRING_FILES = (
    "evals/__init__.py",
    "evals/render/__init__.py",
    "evals/render/extract.py",
    "evals/render/layouts.py",
)
TEST_WIRING_PACKAGE = "tests/wiring"
TEST_WIRING_TARGET = "src/wiring"
EVALUATION_SERVICE = "desk"
EVALUATION_DIRECTORY = "desk-eval"


def _stage_evaluation_files(root: Path, target: Path) -> None:
    """The test-only files of the evaluation image: the layout extractor and the test-tree wiring package."""
    for relative_file in TEST_WIRING_FILES:
        destination = target / "src" / relative_file
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / relative_file, destination)
    package = root / TEST_WIRING_PACKAGE
    modules = sorted(package.glob("*.py")) if package.is_dir() else []
    if not (package / "__init__.py").is_file():
        raise StagingError(f"{TEST_WIRING_PACKAGE} is missing: the evaluation image needs it")
    (target / TEST_WIRING_TARGET).mkdir(parents=True)
    for module in modules:
        shutil.copy2(module, target / TEST_WIRING_TARGET / module.name)


def stage_images(
    root: Path,
    services: Sequence[str],
    exporter: Exporter,
    build_root: PurePosixPath = BUILD_ROOT,
    *,
    test_wiring: bool = False,
    weights: WeightsSource | None = None,
) -> StagedSet:
    """Stages one context per service under root/build_root and returns their build identifier.

    Every context is a production context. With test_wiring, when desk is staged, the evaluation image of
    desk is staged as well under root/build_root/desk-eval: the desk context plus the test-only wiring
    package (src/wiring) and the M2 layout extractor (TEST_WIRING_FILES, under src/evals), for the
    Compose evaluation overlay. weights defaults to the pins of src/desk/embedding/pins.py."""
    weights = weights or pinned_weights()
    unknown = [service for service in services if service not in IMAGES]
    if unknown or not services:
        raise StagingError(f"images must be chosen from {', '.join(IMAGES)}; got {', '.join(services) or 'none'}")
    if build_root.is_absolute() or ".." in build_root.parts or not build_root.parts:
        raise StagingError(f"the build root must be a relative path inside the assignment: {build_root}")
    requirements = build_root / REQUIREMENTS
    (root / build_root).mkdir(parents=True, exist_ok=True)
    (root / requirements).unlink(missing_ok=True)
    exporter(export_command(requirements))
    if not (root / requirements).is_file():
        raise StagingError("uv export wrote no requirements.txt")
    check_requirements((root / requirements).read_text(encoding="utf-8"))
    staged: list[StagedImage] = []
    contexts = [(service, service, False) for service in dict.fromkeys(services)]
    if test_wiring and EVALUATION_SERVICE in services:
        contexts.append((EVALUATION_SERVICE, EVALUATION_DIRECTORY, True))
    for service, name, evaluation in contexts:
        relative = build_root / name
        _safe_directory(relative, name)
        target = root / relative
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        shutil.copy2(root / "deploy" / "Dockerfile", target / "Dockerfile")
        shutil.copy2(root / "deploy" / "launch.sh", target / "launch.sh")
        (target / "launch.sh").chmod(0o755)
        shutil.copy2(root / requirements, target / REQUIREMENTS)
        _stage_models(root, service, target, weights)
        if service in SERVICE_PACKAGES:
            for package in SERVICE_PACKAGES[service]:
                _copy_package(root / package, target / package, package)
            if evaluation:
                _stage_evaluation_files(root, target)
        else:
            _helper_package(root, service, target / "src")
        files, digest = _digest(target)
        staged.append(StagedImage(service, relative, files, digest, evaluation))
    build_id = build_id_of(staged)
    for image in staged:
        target = root / image.directory
        (target / GCLOUDIGNORE).write_text(f"{GCLOUDIGNORE}\n", encoding="ascii")
        config = json.dumps(cloudbuild_config(image.service, build_id), indent=2, sort_keys=True) + "\n"
        (target / CLOUDBUILD).write_text(config, encoding="ascii")
    return StagedSet(build_id, tuple(staged))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stage the build context of Countersign images.")
    parser.add_argument("--image", action="append", choices=IMAGES, required=True, help="repeat for several")
    args = parser.parse_args(argv)
    try:
        staged = stage_images(ASSIGNMENT_DIR, args.image, subprocess_exporter(ASSIGNMENT_DIR))
    except (StagingError, OSError) as error:
        print(f"staging failed: {error}", file=sys.stderr)
        return 1
    for image in staged.images:
        print(f"{image.name}: {image.directory.as_posix()} ({len(image.files)} files)")
    print(f"build id: {staged.build_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
