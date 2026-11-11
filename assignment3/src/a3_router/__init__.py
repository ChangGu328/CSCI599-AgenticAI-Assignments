"""Hybrid routing proxy for Assignment 3 (ADR 0021).

The package sits between Hermes and two model backends. It serves the Responses
wire format on loopback, decides once per user turn whether the laptop model or
the cloud model answers, relays the request, and writes one JSON log line per
event. It uses the standard library only.
"""

from __future__ import annotations

__all__ = ["COMPONENT"]

COMPONENT = "a3-router"
