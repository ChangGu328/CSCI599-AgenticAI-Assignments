"""Puts the service packages under src/ on the import path of the application tests, or skips them.

The project declares no build system (ADR 0032), so nothing installs desk, gate or servicekit into
the environment. A test module that imports them imports this module first; the name sorts before
every service package, so the import sorter keeps it first. Importing it twice is harmless.

The application tests need the runtime dependencies of the locked environment. On a bare
interpreter, as the documented test command `python3 -m unittest discover -s tests -p "test_*.py"`
may run, a missing package skips every module that imports this one, with the reason; with
A4_REQUIRE_APP_PACKAGES=1, set wherever the result is evidence, it is a failure instead.
"""

import importlib.util
import os
import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
REQUIRE_VARIABLE = "A4_REQUIRE_APP_PACKAGES"
RUNTIME_MODULES = ("httpx", "itsdangerous", "jinja2", "langgraph", "multipart", "pydantic", "starlette")

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

_missing = [name for name in RUNTIME_MODULES if importlib.util.find_spec(name) is None]
if _missing:
    _reason = f"the application's runtime packages are missing ({', '.join(_missing)}); use the locked environment"
    if os.environ.get(REQUIRE_VARIABLE) == "1":
        raise ImportError(_reason)
    raise unittest.SkipTest(_reason)
