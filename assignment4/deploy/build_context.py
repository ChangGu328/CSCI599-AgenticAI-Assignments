"""Stages the build context of each image: exactly the files that deploy/Dockerfile copies.

Each image gets its own directory under build/deploy-images/ (ignored by Git, skipped by the
repository check, outside the type checker's paths):

    Dockerfile, launch.sh      from deploy/
    requirements.txt           `uv export --frozen --offline --no-dev --no-emit-project` from uv.lock,
                               every package pinned with its hashes
    src/servicekit/            from src/servicekit
    src/<service>/             from src/<service> (desk, gate), or generated: deploy/migrate.py or
                               deploy/tick.py as __main__.py (migrate, tick)
    src/migrate/sql/           the schema files db/*.sql, once M2's db/ exists (migrate only)
    cloudbuild.json            the Cloud Build steps of this image (build arguments, no project id)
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
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

ASSIGNMENT_DIR = Path(__file__).resolve().parent.parent
# Relative to the assignment directory, where the commands run.
BUILD_ROOT = PurePosixPath("build/deploy-images")
IMAGES = ("desk", "gate", "migrate", "tick")
SERVICE_PACKAGES = {"desk": "src/desk", "gate": "src/gate"}
HELPER_MODULES = {"migrate": "deploy/migrate.py", "tick": "deploy/tick.py"}
SHARED_PACKAGE = "src/servicekit"
# M2 owns the schema files; until its branch merges, db/ does not exist and the migration image
# carries no SQL (deploy/migrate.py then reports that it waits for the M2 schema).
SCHEMA_DIR = "db"
REQUIREMENTS = "requirements.txt"
CLOUDBUILD = "cloudbuild.json"
GCLOUDIGNORE = ".gcloudignore"
NOT_DIGESTED = frozenset({CLOUDBUILD, GCLOUDIGNORE})
# The Docker builder of Cloud Build; the image path arrives as the substitution _IMAGE on the
# command line, so no staged file holds the project id.
DOCKER_BUILDER = "gcr.io/cloud-builders/docker"
IGNORED = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".mypy_cache", ".ruff_cache")

Exporter = Callable[[tuple[str, ...]], None]


class StagingError(RuntimeError):
    """A build context could not be staged; the message says which file or command failed."""


@dataclass(frozen=True)
class StagedImage:
    service: str
    directory: PurePosixPath  # relative to the assignment directory
    files: tuple[str, ...]  # relative to the directory, sorted
    digest: str  # sha256 of the digested files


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


def _helper_package(root: Path, service: str, target: Path) -> None:
    """src/<service> of the migrate and tick images, generated from their module in deploy/."""
    module = root / HELPER_MODULES[service]
    if not module.is_file():
        raise StagingError(f"{HELPER_MODULES[service]} is missing")
    target.mkdir(parents=True)
    (target / "__init__.py").write_text(
        f'"""Generated by deploy/build_context.py from {HELPER_MODULES[service]}; run with python -m {service}."""\n',
        encoding="ascii",
    )
    shutil.copy2(module, target / "__main__.py")
    if service == "migrate":
        schema = sorted((root / SCHEMA_DIR).glob("*.sql")) if (root / SCHEMA_DIR).is_dir() else []
        if schema:
            (target / "sql").mkdir()
            for path in schema:
                shutil.copy2(path, target / "sql" / path.name)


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
    for image in sorted(images, key=lambda item: item.service):
        hasher.update(f"{image.service}={image.digest}\n".encode("ascii"))
    return f"build-{hasher.hexdigest()[:12]}"


def stage_images(
    root: Path,
    services: Sequence[str],
    exporter: Exporter,
    build_root: PurePosixPath = BUILD_ROOT,
) -> StagedSet:
    """Stages one context per service under root/build_root and returns their build identifier."""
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
    for service in dict.fromkeys(services):
        relative = build_root / service
        _safe_directory(relative, service)
        target = root / relative
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        shutil.copy2(root / "deploy" / "Dockerfile", target / "Dockerfile")
        shutil.copy2(root / "deploy" / "launch.sh", target / "launch.sh")
        (target / "launch.sh").chmod(0o755)
        shutil.copy2(root / requirements, target / REQUIREMENTS)
        _copy_package(root / SHARED_PACKAGE, target / SHARED_PACKAGE, SHARED_PACKAGE)
        if service in SERVICE_PACKAGES:
            _copy_package(
                root / SERVICE_PACKAGES[service], target / SERVICE_PACKAGES[service], SERVICE_PACKAGES[service]
            )
        else:
            _helper_package(root, service, target / "src" / service)
        files, digest = _digest(target)
        staged.append(StagedImage(service, relative, files, digest))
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
        print(f"{image.service}: {image.directory.as_posix()} ({len(image.files)} files)")
    print(f"build id: {staged.build_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
