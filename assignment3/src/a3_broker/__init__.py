"""Google broker for Assignment 3 (ADR 0040, ADR 0041).

The package runs as its own loopback process. It is the only code that holds
the Google token and the only code with a Gmail send call. A send needs a
pending request and a one-shot approval record kept in ``store``; nothing in
the agent process can create that record. It uses the standard library only.
"""

from __future__ import annotations

__all__ = ["COMPONENT"]

COMPONENT = "a3-broker"
