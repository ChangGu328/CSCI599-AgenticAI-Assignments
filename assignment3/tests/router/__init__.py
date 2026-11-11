"""Tests for the routing proxy (package ``a3_router`` under ``src``).

The source directory is added to the import path here so that the suite also
runs under ``python3 -m unittest discover -s tests`` without an installed
package or a project configuration file.
"""

from __future__ import annotations

import sys
from pathlib import Path

_SRC = str(Path(__file__).resolve().parents[2] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)
