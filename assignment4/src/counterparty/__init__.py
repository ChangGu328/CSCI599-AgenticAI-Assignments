"""The counterparty service: the vendor side of Countersign, the third Cloud Run service (ADR 0007).

From M3 it is a skeleton with its own build identity, a health endpoint, a liveness endpoint and a
status page (ADR 0054, item 8); the vendor agents and the A2A link with desk arrive in M7. It shares
no code with desk, gate or servicekit (check T-A2A-02): everything here is written for this package,
which imports only the standard library and its own third-party packages.
"""
