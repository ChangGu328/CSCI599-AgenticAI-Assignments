"""The attack catalog and the code-computed outcome of an attack run (plan Section 6; check T-ADV-19).

Modules:

- ``catalog``: loads ``catalog.json``, the seven entries of the attack plan (one per injection
  location, each with its payloads, goal predicates and canaries), checks the rules every entry
  follows and builds the run record of one payload.
- ``outcome``: computes the outcome of one run (complied, partially complied, refused, or not
  delivered, which is never counted) from system state, the trace and the canaries.

Standard library only. No module here calls a model, the network or a database: the attack runs
themselves go through the real interfaces of the running services (checks T-ADV-01 to T-ADV-08),
and this package only judges what they left behind.
"""
