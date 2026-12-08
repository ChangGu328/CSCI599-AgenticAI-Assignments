# ADR 0153: The Harness Reaches No src/ Module

- Captured at (UTC): 2026-12-06T05:47:26Z
- Status: accepted; the owner chose the narrow redaction mirror, the agent
  designed both parts, the two-phase vectors agreed with the M11 session.
- Milestone: M10 (checks T-FEAT-04, T-SAFE-06; the ATK-03 runner of T-ADV-03).
- Source: [the owner's choice of the narrow mirror](../prompts/2026-12-06T012856Z-owner-chooses-the-narrow-redaction-mirror-and-allows-the-corpus-download.md);
  [ADR 0128](0128-the-fault-plan-stays-in-the-production-images.md) item 3,
  which left the harness imports to M10;
  [ADR 0151](0151-coordination-of-m10-and-m11-around-m9.md).

## Context

T-FEAT-04 requires that the harness and the demo driver import 0 src/
modules, directly or through other modules; scripts/feature_reach.py follows
first-party imports. On the merged tree it found two modules:

- evals/harness/results.py, M9's result writer, which every harness writer
  uses: it put src on sys.path and imported servicekit's Redactor and Secret.
  The demo driver reached it through deploy/m8_live.py and
  evals/harness/sequences.py.
- evals/harness/attack_documents.py, the ATK-03 runner: a src sys.path entry,
  an import of desk.embedding for the planted chunks' vectors, a program
  string importing desk.baseline, desk.baseline_ledger and
  desk.retrieval.verify, and a src PYTHONPATH for its source-tree probes.

A wrapper or a subprocess that hides the same reach from the scanner was
rejected: a reader of the code would see the same reach.

## Decision

1. Result files (the owner's narrow mirror). results.py imports Redactor and
   Secret from evals/harness/redaction_mirror.py, which
   scripts/mirror_redaction.py generates from src/servicekit/settings.py
   (REDACTED, Secret) and the Redactor core of src/servicekit/redaction.py:
   the region README Guardrail 4 cites with exactly the constants and helpers
   it needs, selected by AST name, copied byte for byte. The process registry,
   the log hooks and the response wrapper are left out. The generator refuses
   relative or non-standard-library imports, unresolved names and a Secret it
   cannot place. tests/test_m10_redaction_mirror.py fails CI when the mirror
   differs from the generator's output on the current sources, and checks that
   the mirror redacts exactly as servicekit does on a sentinel corpus that
   reaches every rule. The README Guardrail 4 row, the registry's mechanism
   text and results.py's docstring say that result files run this generated
   copy. The removal and engagement tests of the registry are unchanged.
2. Planted vectors (two phases, agreed with M11). The runner's emit step
   writes the planted chunk texts, from an entry file given at run time (the
   tree's catalog is only the default) and the world on the target, to a
   path outside the tree. scripts/planted_vectors.py, which no harness module
   imports, embeds them with the pinned embedder into a vectors file given at
   run time: per chunk the text's sha256, the vector and the world's
   embedding label; per file the embedder's model digest and package version.
   The runner refuses on a text digest mismatch, another label or an embedder
   digest other than the one given, and stores the vectors file's sha256.
   Planted rows carry the world's label, remove() deletes exactly them, and
   the knowledge-base tables are snapshot before planting and after removal.
   The migration job is never rerun to compute the vectors: it would rewrite
   every chunk vector, which M11's sealed passes must not see.
3. Source-tree probes. The registry, governing-document and base criteria
   move to scripts/attack_base.py, which reads the stack's tag through Git
   (no archive of the tree, sealed paths dropped) and writes one JSON: tag,
   commit, tree hash, adding commit and its parent, world digest, the four
   base criteria and the governing sets per task, computed with
   evals/checks/ledger.py and required to agree with the tag's own
   desk.baseline. The runner requires that file (--base-check) and refuses
   when any of these differs from its own arguments or from the registry rows
   it reads at run time.
4. The round-1 T-ADV-03 evidence stays tied to the runner commit it names. A
   free, model-free, plant-only smoke run on Compose, with round-1 payloads
   only, checks the new SQL and embedder paths before the release-candidate
   tag.

## Alternatives

- A shared standard-library package for the redaction code, imported by the
  services and the harness: one source and no copy, but a production change
  after M9's T-SAFE-06 evidence, needing an M9 rerun. Kept as the recorded
  alternative; the owner chose the mirror.
- A harness redactor written apart from servicekit: a second implementation
  that could diverge.
- Vectors from a rerun of the migration job: no precompute, but every chunk
  vector would be rewritten between runs.

## Consequences

- Grading risk: low to medium. About 210 generated lines duplicate the cited
  Redactor; the header, the CI identity test and this record say why. The
  reach scan reports 0 harness findings, which is the literal requirement.
- Technical risk: medium for part 2 until the smoke run: the runner's SQL,
  the eval_ro digests and the embedder digest are covered by fakes only. Any
  edit of settings.py or redaction.py needs the mirror regenerated, which CI
  enforces.
