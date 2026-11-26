"""In-process embeddings of the knowledge base (plan Section 8; spike A-6, check T-GATE-14).

- pins: the model, its revision and its two files with their SHA-256 digests (standard library);
- onnx_embedder: the pinned embedder, which checks both digests before it loads anything;
- testing: the labelled deterministic test double for offline tests.

Importing this package needs the standard library alone: load_pinned_embedder imports the ONNX
runtime, the tokenizer and numpy when it is called. A failure to load raises EmbeddingUnavailableError,
which a caller catches to keep running without vectors and report it (AGENTS.md, owner priority 4).
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from . import pins

# The directory above src/: /app in the image, the assignment directory locally.
APP_ROOT = Path(__file__).resolve().parents[3]


class Embedder(Protocol):
    """Turns texts into unit vectors of a fixed dimension; label names what made them."""

    label: str
    dimension: int

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class EmbeddingUnavailableError(Exception):
    """The pinned embedder cannot be loaded; the message says why, without any file content."""


def weights_dir(app_root: Path = APP_ROOT) -> Path:
    """The first candidate directory (pins.candidate_dirs) that exists; EmbeddingUnavailableError if none."""
    candidates = pins.candidate_dirs(app_root, os.environ.get(pins.WEIGHTS_DIR_VARIABLE))
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    tried = ", ".join(str(candidate) for candidate in candidates)
    raise EmbeddingUnavailableError(
        f"no directory holds the pinned weights (tried {tried}); see deploy/fetch_weights.py"
    )


def load_pinned_embedder(directory: Path | None = None) -> Embedder:
    """The pinned embedder from directory (default: weights_dir()), after both digests match their pins."""
    target = weights_dir() if directory is None else directory
    try:
        from .onnx_embedder import OnnxEmbedder
    except ImportError as error:
        raise EmbeddingUnavailableError(f"the embedder's packages cannot be imported: {error}") from error
    try:
        return OnnxEmbedder.from_directory(target)
    except pins.WeightsError as error:
        raise EmbeddingUnavailableError(str(error)) from error
