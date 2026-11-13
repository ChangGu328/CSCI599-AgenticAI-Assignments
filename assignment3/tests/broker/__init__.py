"""Tests for the Google broker (package ``a3_broker`` under ``src``).

The source directory and the assignment root are added to the import path here
so that the suite also runs under ``python3 -m unittest discover -s tests``
without an installed package or a project configuration file. The root is
needed because the broker imports the ``a3_assistant`` Google client.
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
for _entry in (str(_ROOT / "src"), str(_ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)
