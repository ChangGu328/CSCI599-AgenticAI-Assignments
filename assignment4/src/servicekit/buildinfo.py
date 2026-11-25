"""The identity of the running build and process, shown on every status page and health endpoint.

The build identifier is baked into the image at build time (A4_BUILD_ID); the commit it was built from
is A4_BUILD_COMMIT (40 hex characters; check T-GATE-33); the revision comes from Cloud Run (K_REVISION)
or its Compose stand-in (A4_REVISION); the image digest is set by the deploy after the image is pushed
(A4_IMAGE_DIGEST). A value that is absent or malformed reads as "unknown", never as an error: the service
still starts (degrade and report).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

UNKNOWN = "unknown"
_DIGEST = re.compile(r"sha256:([0-9a-f]{64})")
_COMMIT = re.compile(r"[0-9a-f]{40}")
DIGEST_PREFIX_LENGTH = 12


@dataclass(frozen=True)
class BuildInfo:
    service: str
    build_id: str
    revision: str
    commit: str
    image_digest: str
    process_started_at: datetime

    @property
    def image_digest_prefix(self) -> str:
        """The first twelve hex digits of the image digest, or "unknown"."""
        match = _DIGEST.fullmatch(self.image_digest)
        return match.group(1)[:DIGEST_PREFIX_LENGTH] if match else UNKNOWN

    def as_dict(self) -> dict[str, str]:
        return {
            "service": self.service,
            "build_id": self.build_id,
            "commit": self.commit,
            "revision": self.revision,
            "image_digest_prefix": self.image_digest_prefix,
            "process_started_at": self.process_started_at.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        }

    @classmethod
    def from_env(cls, service: str, env: Mapping[str, str], started_at: datetime | None = None) -> BuildInfo:
        return cls(
            service=service,
            build_id=_clean(env.get("A4_BUILD_ID", "")),
            commit=_commit(env.get("A4_BUILD_COMMIT", "")),
            revision=_clean(env.get("K_REVISION", "") or env.get("A4_REVISION", "")),
            image_digest=env.get("A4_IMAGE_DIGEST", "").strip() or UNKNOWN,
            process_started_at=started_at or datetime.now(UTC),
        )


_SAFE = re.compile(r"[A-Za-z0-9._:+-]{1,80}")


def _commit(value: str) -> str:
    """The full commit id in lower case, or unknown when it is not 40 hex characters."""
    value = value.strip().lower()
    return value if _COMMIT.fullmatch(value) else UNKNOWN


def _clean(value: str) -> str:
    """A label that is safe to show: short, printable ASCII without spaces; anything else is unknown."""
    value = value.strip()
    return value if _SAFE.fullmatch(value) else UNKNOWN
