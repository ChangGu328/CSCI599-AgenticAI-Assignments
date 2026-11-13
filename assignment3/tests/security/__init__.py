"""Attack suites for the security milestone (T-SEC-05 and T-SEC-06, offline parts).

The assignment root and the source directory are added to the import path here so that
the suites also run under ``python3 -m unittest discover -s tests`` without an installed
package or a project configuration file. The root holds the plugin ``a3_assistant``; the
source directory holds the broker ``a3_broker``.
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
for _entry in (str(_ROOT / "src"), str(_ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)
