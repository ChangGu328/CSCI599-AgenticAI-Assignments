"""Explicitly prepare the public catalog cache without overwriting existing files."""

from __future__ import annotations

import sys
from pathlib import Path

from mcp_servers.catalog import CatalogError, build_catalog

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    try:
        build_catalog(ROOT)
    except CatalogError as error:
        print(str(error), file=sys.stderr)
        return 2
    print("Public resource catalog verified: .artifacts/catalog/resources.sqlite")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
