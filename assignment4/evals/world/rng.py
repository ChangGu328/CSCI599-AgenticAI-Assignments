"""Deterministic random streams for the world generator.

Serves T-EVAL-04 (the same seed gives byte-identical output, another seed
differs) and contract Section 2, rule 1. Every draw of the generator comes from
a Stream named by an entity path, such as "vendor/V017/contract". The stream's
key is HMAC-SHA256 keyed by the master seed, written as 32 bytes big endian,
over the path; its bytes are SHA-256 blocks of that key and a counter (counter
mode). A master seed is an integer from 0 to 2**256 - 1, so a seal seed of at
least 128 bits fits (test-set specification 8, rule S2); parse_seed reads one
in decimal or in 0x-prefixed hexadecimal. Bounded integers use rejection sampling and the log-uniform draw uses
integer arithmetic only, so every draw is exact and equal on every platform and
Python version. The standard library's random module is never used: some of
its methods changed between Python versions. Each entity path has its own
stream, so adding an entity type or an entity never changes another path's
draws.
"""

import hashlib
import hmac
from collections.abc import Sequence
from typing import Self

SEED_BYTES = 32
MAX_SEED = (1 << (8 * SEED_BYTES)) - 1
_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")


def seed_bytes(master_seed: int) -> bytes:
    """The master seed as the HMAC key: 32 bytes, big endian."""
    if isinstance(master_seed, bool) or not 0 <= master_seed <= MAX_SEED:
        raise ValueError("the master seed must be an integer from 0 to 2**256 - 1")
    return master_seed.to_bytes(SEED_BYTES, "big")


def parse_seed(text: str) -> int:
    """A master seed written in decimal, or in hexadecimal after 0x; refuse anything else."""
    if text.startswith(("0x", "0X")):
        digits = text[2:]
        if not digits or not set(digits) <= _HEX_DIGITS:
            raise ValueError("a hexadecimal seed is 0x followed by hexadecimal digits")
        value = int(digits, 16)
    elif text and text.isascii() and text.isdigit():
        value = int(text)
    else:
        raise ValueError("a seed is a decimal integer or 0x followed by hexadecimal digits")
    if value > MAX_SEED:
        raise ValueError("the master seed must be an integer from 0 to 2**256 - 1")
    return value


class Stream:
    """A reproducible source of random integers for one entity path."""

    def __init__(self, master_seed: int, path: str) -> None:
        if not path or not path.isascii():
            raise ValueError("a stream path must be non-empty ASCII text")
        self.master_seed = master_seed
        self.path = path
        self._key = hmac.new(seed_bytes(master_seed), path.encode("ascii"), hashlib.sha256).digest()
        self._counter = 0
        self._pool = b""

    def child(self, name: str) -> Self:
        """The stream of a sub-entity: this path, a slash and the name."""
        return type(self)(self.master_seed, f"{self.path}/{name}")

    def _take(self, count: int) -> bytes:
        while len(self._pool) < count:
            self._pool += hashlib.sha256(self._key + self._counter.to_bytes(8, "big")).digest()
            self._counter += 1
        taken, self._pool = self._pool[:count], self._pool[count:]
        return taken

    def randbelow(self, bound: int) -> int:
        """An integer from 0 to bound - 1, uniform, by rejection sampling."""
        if bound < 1:
            raise ValueError("the bound must be at least 1")
        bits = (bound - 1).bit_length()
        if bits == 0:
            return 0
        mask = (1 << bits) - 1
        size = (bits + 7) // 8
        while True:
            value = int.from_bytes(self._take(size), "big") & mask
            if value < bound:
                return value

    def randint(self, low: int, high: int) -> int:
        """An integer from low to high, both included, uniform."""
        if high < low:
            raise ValueError("high must not be below low")
        return low + self.randbelow(high - low + 1)

    def choice[T](self, items: Sequence[T]) -> T:
        """One item, uniform."""
        if not items:
            raise ValueError("cannot choose from an empty sequence")
        return items[self.randbelow(len(items))]

    def shuffled[T](self, items: Sequence[T]) -> list[T]:
        """A new list with the items in a uniform random order (Fisher-Yates)."""
        result = list(items)
        for index in range(len(result) - 1, 0, -1):
            other = self.randbelow(index + 1)
            result[index], result[other] = result[other], result[index]
        return result

    def sample[T](self, items: Sequence[T], count: int) -> list[T]:
        """count distinct positions of items, in draw order (partial Fisher-Yates)."""
        if not 0 <= count <= len(items):
            raise ValueError("the sample size must be between 0 and the number of items")
        pool = list(items)
        for index in range(count):
            other = index + self.randbelow(len(pool) - index)
            pool[index], pool[other] = pool[other], pool[index]
        return pool[:count]

    def weighted_choice[T](self, items: Sequence[T], weights: Sequence[int]) -> T:
        """One item, with probability proportional to its integer weight."""
        if not items or len(items) != len(weights):
            raise ValueError("items and weights must be non-empty and of equal length")
        if any(weight < 0 for weight in weights) or sum(weights) == 0:
            raise ValueError("weights must be non-negative integers with a positive sum")
        point = self.randbelow(sum(weights))
        for item, weight in zip(items, weights, strict=True):
            point -= weight
            if point < 0:
                return item
        raise AssertionError("the drawn point lies beyond the sum of the weights")

    def chance(self, numerator: int, denominator: int) -> bool:
        """True with probability numerator / denominator."""
        if denominator < 1 or not 0 <= numerator <= denominator:
            raise ValueError("the chance must be a fraction from 0 to 1")
        return self.randbelow(denominator) < numerator

    def log_uniform(self, low: int, high: int) -> int:
        """An integer from low to high with probability proportional to 1 / x.

        This is the discrete log-uniform (reciprocal) distribution, drawn with
        integer arithmetic only. The range is cut into bands [a, 2a), the last
        one possibly shorter. A band is chosen with weight proportional to its
        length divided by its start a, x is drawn uniformly inside it and kept
        with probability a / x; otherwise the draw starts again. Every x then
        has probability proportional to 1 / x.
        """
        if low < 1 or high < low:
            raise ValueError("the range must satisfy 1 <= low <= high")
        starts = [low]
        while 2 * starts[-1] <= high:
            starts.append(2 * starts[-1])
        last = starts[-1]
        lengths = [*starts[:-1], high + 1 - last]
        # Weight of a band: its length over its start, scaled by the last start
        # so that every weight is an integer (a full band's length is its start).
        weights = [last] * (len(starts) - 1) + [lengths[-1]]
        bands = list(range(len(starts)))
        while True:
            band = self.weighted_choice(bands, weights)
            start = starts[band]
            value = start + self.randbelow(lengths[band])
            if self.randbelow(value) < start:
                return value
