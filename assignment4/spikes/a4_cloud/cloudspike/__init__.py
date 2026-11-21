"""Throwaway code of the M1 cloud spikes A-4, A-1 and A-8. It is not part of the application.

The package serves three purposes. The image runs the desk-like and gate-like services
(``service``) and the two Cloud Run jobs (``db_roles.migrate``, ``edge_identity.sched``). The
coordinator's machine runs the deploy and teardown scripts (``deploy``, ``teardown``) and the probe
clients (``probe``). The README one directory up describes the whole spike.
"""
