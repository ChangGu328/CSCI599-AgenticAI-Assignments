"""TEST DOUBLE: a deterministic embedder for offline tests (plan Section 8).

It hashes the lowercase word tokens and word pairs of a text into signed buckets and scales the
result to unit length, so texts that share words point in similar directions. It loads no weights,
needs the standard library alone and gives the same vectors on every machine and in every process
(SHA-256, not Python's salted hash). Its label says that it is a test double; a vector it wrote is
never evidence of the pinned model's retrieval.
"""

from __future__ import annotations

import hashlib
import itertools
import math
import re
from collections.abc import Sequence
from typing import Final

from . import pins

TEST_LABEL: Final = "TEST DOUBLE: hashed word tokens, not a model (desk.embedding.testing)"
_TOKEN: Final = re.compile(r"[a-z0-9]+")


class HashingTestEmbedder:
    """Labelled test double with the pinned dimension by default."""

    label: str = TEST_LABEL

    def __init__(self, dimension: int = pins.DIMENSION) -> None:
        if dimension < 2:
            raise ValueError("a test embedding needs at least 2 dimensions")
        self.dimension = dimension

    def _features(self, text: str) -> list[str]:
        tokens = _TOKEN.findall(text.lower())
        return tokens + [f"{left} {right}" for left, right in itertools.pairwise(tokens)]

    def vector(self, text: str) -> list[float]:
        values = [0.0] * self.dimension
        for feature in self._features(text):
            digest = hashlib.sha256(feature.encode("utf-8")).digest()
            bucket = int.from_bytes(digest[:4], "big") % self.dimension
            values[bucket] += 1.0 if digest[4] & 1 else -1.0
        norm = math.sqrt(sum(value * value for value in values))
        if norm == 0.0:
            # A text without a word still gets a unit vector, so that a cosine distance is defined.
            return [1.0] + [0.0] * (self.dimension - 1)
        return [value / norm for value in values]

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self.vector(text) for text in texts]
