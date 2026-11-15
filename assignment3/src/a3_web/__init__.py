# Adapted from Assignment3_local_Gemma_scripts.zip, Hermes/web_ui.py (CSCI 599 Assignment 3 local-Gemma handout, Part 1, 2026-11-06) - the chat page and the reverse proxy of the instructor script, made ASCII and served by the start supervisor.
# ruff: noqa: E501 - only the attribution line above is long; its wording is fixed.
"""Web UI of the Assignment 3 instance (ADR 0070 point 8).

The chat page at ``/``, a local ``/health``, ``/v1/*`` proxied to the Hermes API server on
loopback after a check of the grader key, and ``/operator/run-now`` proxied to the
run-now operator endpoint. It runs inside the start supervisor, so the page and
``/health`` answer while every other process is still starting or has failed.
"""

COMPONENT = "a3-web"
