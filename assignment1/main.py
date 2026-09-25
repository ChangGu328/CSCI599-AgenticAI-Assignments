"""Start the native local Assignment 1 service with one process and checkpoint store."""

from __future__ import annotations

import sys

import uvicorn

from app.api import create_app
from app.settings import ConfigurationError, load_settings


def main() -> int:
    try:
        settings = load_settings()
    except ConfigurationError as error:
        print(str(error), file=sys.stderr)
        return 2
    application = create_app(settings)
    uvicorn.run(application, host=settings.host, port=settings.port, workers=1, access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
