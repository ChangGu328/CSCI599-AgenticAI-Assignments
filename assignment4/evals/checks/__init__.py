"""Conformance checks of a generated test set (test-set specification Section 12.3; T-EVAL-04).

The consistency checker is written from the test-set specification, version
4 (SPEC), the M2 build contract and the schema files alone, never from the
world generator's code (ADR 0008: a generator bug must not pass as gold). It
reads the generator's output files in the shapes the generator writes them,
re-derives every gold field from the world package and SPEC's rules, and
reports each disagreement; where the output and SPEC differ it reports the
difference instead of following the output.

- consistency.py: the command line and the order of the checks (run it with
  `python3 -m evals.checks.consistency --root <dir> --set dev --report <json>`).
- loader.py: reads the world package, task inputs, metadata, gold and
  sequence files into typed objects (contract Sections 6 and 10), and the
  classes a partial development run declares.
- ledger.py: indexes of the world tables and the SPEC 3.4.3 rules that read
  only structured records (governing, matching, receipts, duplicates, bank
  details, payment calendar, route).
- corpus.py: reads the facts that gold rests on from the contract and policy
  text (prices, tier tables, payment terms, freight and tax terms, unit
  conversions, section replacements) and how each stands on a date.
- evaluator.py: the independent evaluator of the eleven exception
  definitions of SPEC 3.4.1 and the gold derivation of SPEC 4.2 to 4.7.
- context.py: what every check shares: the readers, each case's invoice
  (read back from its file) and its derivation.
- checks_set.py and checks_world.py: the checks C-01 to C-18 that a
  generated set can be judged on in M2, and the re-derived gold (GOLD).
- spec.py: the SPEC tables the checks compare with; report.py: the report.

The checks import no model client, no network or database library and no
generator module, and read no clock and no environment variable.
"""
