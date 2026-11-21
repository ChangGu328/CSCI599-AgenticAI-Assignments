"""Seeded world generator of the accounts-payable desk (milestone M2).

The generator builds the synthetic company that every evaluation task runs in:
the buyer's ledger (schema erp), the contract corpus with its registry (schema
kb) and the vendors' own records (schema vendor). It is a pure function of the
profile, the master seed and the generator version: no network, no wall clock,
no environment variable and no model call, so the same seed always gives
byte-identical files (T-EVAL-04) and gold can be computed by construction.

This package holds the foundations that do not depend on the twelve exception
classes; the class layer (task planner, classes, gold, invoices, sequences and
the demo world) builds on them:

- rng: deterministic random streams, one per entity path.
- ids: UUIDs, human-facing numbers and synthetic bank details.
- canonical: canonical JSON and JSON Lines bytes, digests, the ASCII guard.
- vocab: the closed vocabularies.
- constants: the world constants and the world calendar.
- model: one frozen dataclass per world table row.
- names: synthetic vendor, item and bank names.
- contracts: contract terms and contract plans, the corpus builder's input.
- wording: the wordings of every clause type.
- corpus: documents, sections, chunks, registry, resolver and corpus manifest.
- ledger, vendor_side: builders for the rows of schemas erp and vendor.
- foundations: the background world (vendors, contracts, history).
- package: the world package and seed-run record writers.
"""

GENERATOR_VERSION = "a4-world 0.1.0 (foundations)"

# The test-set specification the generator implements. Version 1 is the draft
# of 2026-11-20; the class layer moves both values to version 2 when it lands.
SPEC_VERSION = "1 (draft 2026-11-20)"
SPEC_SHA256 = "3c123ff14c46016a1b5c56f923b33a19d7e5b6c1a6c89e2814e9b620e6218861"
