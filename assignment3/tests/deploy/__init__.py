"""Tests for the start supervisor (``a3_supervisor``), the web UI (``a3_web``) and the deploy
scripts (M7). Test doubles only: fake Hermes, fake router, fake tailscaled, a fake Secret
Manager and the fake Cloud Storage server of ``tests/state/fakes.py``.

The source directory is added to the import path here so that the suite also runs under
``python3 -m unittest discover -s tests`` without an installed package.
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
for _path in (str(_ROOT / "src"), str(_ROOT), str(_ROOT / "tests")):
    if _path not in sys.path:
        sys.path.insert(0, _path)
