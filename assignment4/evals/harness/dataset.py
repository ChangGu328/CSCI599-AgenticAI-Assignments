"""Identify the generated world used by a harness run without reading any gold labels."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path


def world_identity(manifest: Path) -> dict[str, str] | None:
    if not manifest.is_file():
        return None
    data = manifest.read_bytes()
    seed = json.loads(data).get("master_seed")
    if not isinstance(seed, str | int) or isinstance(seed, bool):
        return None
    return {"master_seed": str(seed), "manifest_sha256": hashlib.sha256(data).hexdigest()}
