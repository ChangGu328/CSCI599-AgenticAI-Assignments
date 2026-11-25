"""The pinned embedding weights: the model, its revision, its two files and their SHA-256 digests.

Plan Section 8: the embedding weights are pinned by SHA-256 and shipped inside the desk image, so
nothing is downloaded at run time. The owner approved fetching the ONNX export of
all-MiniLM-L6-v2 (Apache-2.0) from Hugging Face once, pinned by digest (prompt record
2026-11-25T05:42:39Z). The revision is a commit of the model repository; deploy/fetch_weights.py
downloads exactly these files at that commit into the build cache, and deploy/build_context.py
copies them into the desk image's context, each only after its digest matches.

The pins were read on 2026-11-25 from the repository's metadata at that commit (the Git LFS
SHA-256 of onnx/model.onnx and the Git blob id of tokenizer.json) and from the downloaded files,
which agreed with both.

This module needs the standard library alone, so the deploy scripts can read the pins without the
packages of the embedder.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final

REPOSITORY: Final = "sentence-transformers/all-MiniLM-L6-v2"
# A commit of the model repository on Hugging Face (last modified 2026-06-01 at the time of reading).
REVISION: Final = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
LICENSE: Final = "Apache-2.0"
# The model card: 384-dimensional sentence embeddings, mean pooling over the token embeddings
# weighted by the attention mask, then L2 normalization; input longer than 256 word pieces is
# truncated. tokenizer.json itself sets 128 and fixed padding, so the embedder sets both itself.
DIMENSION: Final = 384
MAX_TOKENS: Final = 256
# The value of kb.chunks.embedding_model for a vector this embedder wrote.
MODEL_LABEL: Final = f"{REPOSITORY}@{REVISION}"


@dataclass(frozen=True)
class PinnedFile:
    """One file of the weights: its path in the model repository, its local name, digest and size."""

    repository_path: str
    name: str
    sha256: str
    size: int


MODEL_FILE: Final = PinnedFile(
    repository_path="onnx/model.onnx",
    name="model.onnx",
    sha256="6fd5d72fe4589f189f8ebc006442dbb529bb7ce38f8082112682524616046452",
    size=90405214,
)
TOKENIZER_FILE: Final = PinnedFile(
    repository_path="tokenizer.json",
    name="tokenizer.json",
    sha256="be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037",
    size=466247,
)
FILES: Final = (MODEL_FILE, TOKENIZER_FILE)

# Where the files lie. In the desk image: /app/models/<WEIGHTS_NAME>/ (deploy/Dockerfile copies the
# staged models/ directory to /app/models). In the assignment directory: the build cache that
# deploy/fetch_weights.py fills, ignored by Git and skipped by the repository check.
WEIGHTS_NAME: Final = "all-MiniLM-L6-v2"
IMAGE_MODELS_DIR: Final = PurePosixPath("models")
CACHE_DIR: Final = PurePosixPath("build/embedding-weights") / REVISION
# An explicit directory wins over both.
WEIGHTS_DIR_VARIABLE: Final = "A4_EMBEDDING_WEIGHTS_DIR"


class WeightsError(Exception):
    """A pinned file is missing, unreadable or differs from its pin; the message names the file."""


def download_url(pinned: PinnedFile) -> str:
    """The address of a pinned file at the pinned revision (the revision, never a branch name)."""
    return f"https://huggingface.co/{REPOSITORY}/resolve/{REVISION}/{pinned.repository_path}"


def check_bytes(pinned: PinnedFile, data: bytes) -> None:
    """Raise WeightsError unless data has the pinned size and SHA-256."""
    if len(data) != pinned.size:
        raise WeightsError(f"{pinned.name} has {len(data)} bytes; the pin says {pinned.size}")
    digest = hashlib.sha256(data).hexdigest()
    if digest != pinned.sha256:
        raise WeightsError(f"{pinned.name} has SHA-256 {digest}; the pin says {pinned.sha256}")


def read_verified(directory: Path, files: tuple[PinnedFile, ...] = FILES) -> dict[str, bytes]:
    """The content of every pinned file in directory, by local name, each checked against its pin.

    The caller loads the returned bytes, never the files again, so what is loaded is what was
    checked.
    """
    contents: dict[str, bytes] = {}
    for pinned in files:
        path = directory / pinned.name
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            raise WeightsError(f"{pinned.name} is missing from {directory.name}/") from None
        except OSError as error:
            raise WeightsError(f"{pinned.name} cannot be read: {error.strerror}") from None
        check_bytes(pinned, data)
        contents[pinned.name] = data
    return contents


def candidate_dirs(app_root: Path, override: str | None = None) -> tuple[Path, ...]:
    """The directories that may hold the weights, in the order they are tried.

    app_root is the directory above src/: /app in the image, the assignment directory locally.
    """
    if override:
        return (Path(override),)
    return (app_root / IMAGE_MODELS_DIR / WEIGHTS_NAME, app_root / CACHE_DIR)
