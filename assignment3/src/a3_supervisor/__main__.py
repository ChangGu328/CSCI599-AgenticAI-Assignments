"""``python -m a3_supervisor``: the container entrypoint (ADR 0070 point 2).

Returns 0 after a stop signal or a planned restart. It does not return because a
dependency failed; only an exception in the supervisor itself can end it early, and that
is logged first.
"""

from __future__ import annotations

import sys

from a3_supervisor import config
from a3_supervisor.logs import Log
from a3_supervisor.supervisor import Supervisor


def main() -> int:
    log = Log()
    try:
        settings = config.load()
        return Supervisor(settings, log).run()
    except Exception as error:  # noqa: BLE001 - say why before the process ends
        log.emit("supervisor_crashed", "CRITICAL", error=type(error).__name__)
        return 1


if __name__ == "__main__":
    sys.exit(main())
