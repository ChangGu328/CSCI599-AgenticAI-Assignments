"""Start supervisor of the Assignment 3 Cloud Run instance (ADR 0070).

``python -m a3_supervisor`` is the container entrypoint. It serves the web UI and
``/health`` from its first seconds, reads the secrets from Secret Manager at run time,
restores the state, starts and watches the helper processes and the Hermes gateway,
restarts a helper that dies with a growing wait (never in a loop), forwards every log line
as JSON with the secret values masked, and performs the planned restarts of ADR 0018 when
the switch object in the state bucket says so. It never exits because a dependency failed.
Standard library only.
"""

COMPONENT = "a3-supervisor"
