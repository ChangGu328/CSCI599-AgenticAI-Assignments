# ADR 0216: M12 Audit Findings Left As Literal Failures

- Captured at (UTC): 2026-12-10T03:20:09Z
- Status: proposed. The agent proposes these dispositions under the owner's
  unattended M12 instruction (prompt record 2026-12-10T015200Z); the owner
  accepts or reverses each item.
- Milestone: M12 (checks T-ADV-16, T-ADV-17, T-SRC-03, T-SRC-07, T-SRC-12,
  T-SRC-16, T-LOG-04, T-LOG-07).
- Source: the three M12 audits of 2026-12-10 on head bb880d19, among them a
  clean-copy run of an archive built from bb880d19 (SHA-256 00b97b125d7f);
  the fixes in commits 7a6cd8a5 to 0a64901a; ADR 0016 (archive exclusions);
  ADR 0212 (nothing under src/, db/, deploy/, scripts/, tests/ or
  pyproject.toml changes after the freeze).

## Context

Three independent audits read the deliverables against the M12 checks. The
findings that README.md, PROCESS_LOG.md and docs/ can fix are fixed: the
architecture diagram, users and reasons on the slides, the topic-2 titles,
the guardrail table, the improvements tied to measured limits, the topology
pieces, the report's channels, payload, per-field rates, definitions, cost
lines and false claims, the README's setup step, deployment commands, map
rows and the full trace of every documented attack run (Appendix A of the
report, which meets T-ADV-13). The items below cannot be fixed inside those
paths, or depend on the owner.

## Decision

1. T-ADV-16 and T-ADV-17. The stored attack traces record, for each model
   call, the provider, the model requested and reported, tokens above 0,
   latency and cost, but no provider response id and no mode field, and the
   documented runs ran on milestone builds (build-db411656247a,
   build-7f169be721ba, build-a7b9a0a1084f, build-623fc5f286d4,
   build-998f4b441e0c, build-a8352121f83c, build-0fdaaee0e243), not on a
   tagged release candidate. T-ADV-16 asks for both, and T-ADV-17 counts only
   entries that pass it. The traces are evidence and are not changed. The
   report states the facts, and prints that six of the seven attack cases
   target a model that desk runs (ATK-07 is aimed at the human approver).
   Round 2 ran on the frozen build (17 runs: 13 refused, 4 not delivered).
   Both checks stay literal failures.
2. T-SRC-03. A copy made from the archive alone fails mypy (6 import errors)
   and 30 tests (13 failures, 17 errors), all in modules that import the
   excluded process tool or read the excluded planning records. A fix needs
   changes to tests/, scripts/ or pyproject.toml after the freeze. The
   README's Checks section states the measured result and names every such
   module; in the full repository all of them pass. Literal failure kept.
3. T-SRC-12, Guardrail 6. The key scan_upload is the layer's entry point and
   the function the video shows (T-VID-08), but the layer's removal tests
   target hidden_reason, strip_invisible and check_grounded. The key stays.
   Guardrails 1, 8 and 10 now name functions their removal tests target
   (commit 226d0092), so 9 of 10 rows meet the check.
4. T-SRC-07 (the README commands on a fresh copy with Docker and test
   credentials) and T-SRC-16 (an independent reviewer of the map) are owner
   or reviewer steps that agents did not run. The missing weight-fetch step
   that stopped the setup is fixed in the README (commit 1b20ca56).
5. T-LOG-04 and T-LOG-07. Section 1 of PROCESS_LOG.md names macOS say, the
   narration voice of the video, which no pinned inventory lists, and the
   inventory needs the owner's confirmation in any case. The owner either
   confirms an inventory addendum that names it, or removes it from section 1
   (it is a speech synthesizer, not a model the project calls).

## Alternatives

- Change the frozen files (tests, scripts, the trace writer): breaks ADR 0212
  item 1 and T-SRC-01, and the build under test would no longer be the one
  the result of record measured.
- Run the seven attacks again on the release candidate with a response id
  stored: needs a source change after the freeze and paid cloud runs.
- Rename Guardrail 6's key to hidden_reason: the video names scan_upload, so
  T-VID-08 would fail instead.

## Consequences

- Grading risk: low for items 1, 3 and 5. The handout asks for real attacks
  with traces and mitigations; the report shows each run's live model calls
  with their tokens and prints every trace in full. Item 2: low to medium; a
  grader who runs the README checks on the archive alone sees the failures,
  which the README names and explains. Item 4: low; the Compose stack ran
  the walking skeleton and the ablation passes of the result of record, but
  no agent ran the README on a fresh copy with Docker.
- Technical risk: none; no release file changes.
