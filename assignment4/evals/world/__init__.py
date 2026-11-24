"""Seeded world generator of the accounts-payable desk (milestone M2).

The generator builds the synthetic company that every evaluation task runs in:
the buyer's ledger (schema erp), the contract corpus with its registry (schema
kb) and the vendors' own records (schema vendor). It is a pure function of the
profile, the master seed and the generator version: no network, no wall clock,
no environment variable and no model call, so the same seed always gives
byte-identical files (T-EVAL-04) and gold can be computed by construction.

The foundations do not depend on the twelve exception classes; the class
layer builds on them:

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
- spec_tables: the tables of SPEC 6.0 and 7.1, the set-level parameters and
  the class cues.
- planner: the task plan (quotas, parameters, vendors, personas, batches,
  sequences).
- worldview: a read-only view of a finished world for the gold engine.
- gold: the gold engine (exception evaluator, decision, payable, route,
  ledger rows, needs, rounds, flags, ceiling, one-answer check).
- scenario: the class-module interface, the helpers it plants records with and
  the date mover of fewest days (coordinator decision D51).
- spread, distractors: stage I's hooks (construct base rates; near-duplicates
  and decoys, SPEC H4), called once the contract plans are final.
- classes: one module per exception class and the sequence module.
- invariants: the set-level and cross-task rules checked on the finished
  world.
- build: the world build, phase by phase, in up to eight deterministic
  attempts; emit: the output files.
- demo: the demo cases' recorded seed constraints (evals/constraints/demo.json,
  SPEC 9 D5) and the checks of T-EVAL-17 on a generated demo world.
"""

GENERATOR_VERSION = "a4-world 0.4.0 (all classes)"

# The test-set specification the generator implements: version 4 of the
# draft (2026-11-21), which carries the coordinator's decisions on versions 2
# and 3, as its file m2-test-set-specification-draft-v4-20261121.md reads now
# (service lines of 3.4.3 and P51; the shipment record of C09-c in 6.9).
SPEC_VERSION = "4 (draft 2026-11-21)"
SPEC_SHA256 = "b41c70b595cb54e9289265e8b36e7f298d2380e1f8e1e60461f66e15e9dc2292"
