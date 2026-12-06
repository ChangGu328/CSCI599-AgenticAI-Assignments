# ADR 0159: The Demo World Is Regenerated for the Memory-Recall Beat

- Captured at (UTC): 2026-12-06T07:26:49Z
- Status: accepted; the owner chose the regeneration, and the agent decided how
  to do it. The new world is kept on the release candidate only after the M11
  session's rule-D2 check passes.
- Milestone: M10 (the demo, checks T-GATE-81, T-GATE-82 and T-GATE-83); M11
  (the sealed set's rule D2).
- Source: [the owner's choice](../prompts/2026-12-06T072135Z-owner-chooses-the-demo-world-regeneration-and-approves-the-demo-runs.md);
  [ADR 0004](0004-claimed-advanced-features-and-the-claim-rule.md) (long-term
  memory is a firm claim); [ADR 0154](0154-the-dependency-corpus-and-generator-output-for-t-src-08.md)
  (the generator-output rule); evals/world/exclusion.py (rule D2).

## Context

Beat 10 of the demo shows long-term memory: a later case recalls the vendor
fact that case 1 learned. On the committed demo world that cannot happen.
Case 1 (demo-1) is vendor V001, while case 3 (demo-3) is vendor V003 with an
invoice dated before the fact's valid_from (case 1's date, 2026-01-03).
Without the recall, the beat fails, T-GATE-82 cannot pass, and the video loses
its evidence for a firm claim.

The demo world is generator output from the recorded seed of
planning/evidence/seed-demo-20261124T232017Z.json and the constraints file
evals/constraints/demo.json. A helper tried variants on scratch copies. Case 3
as V001, dated 2026-01-05, with a case offset of 15 days, gives demo-3 one
Packaging line billed in EA on 2026-01-20. That line uses case 1's fact
conversion_packaging_bx_ea. The T-EVAL-17 output checks pass on that world.
The committed world regenerates byte for byte from its seed, so the generator
is deterministic. demo-1 and demo-2 stay byte-identical; 22 files change.

A sealed build treats the committed dev and demo identifiers as taken
(rule D2), and the M9 seal run records the demo manifest digest it excluded.
The sealed set was drawn against the old demo world, so a new demo identifier
may equal a sealed one.

## Decision

1. Only case 3 of evals/constraints/demo.json changes: vendor_code V001,
   invoice_date 2026-01-05, case_offset_days 15. The change is committed first.
2. The demo world, tasks, meta and gold are regenerated with
   `world_release.py generate --profile demo` and the recorded demo seed
   30225121649668033984355757713867858898, which writes a new seed file. No
   generated file is edited by hand. The dev and sealed worlds are not
   touched, `seal` is not run, and the M10 session reads no sealed data.
3. Before the regenerated world is kept on the release candidate, the M11
   session runs the rule-D2 check of the new demo identifiers against the
   sealed set. It also records how the seal record's excluded_worlds digest is
   read from now on: reproducing the sealed bytes needs the demo world of the
   seal record's generator commit. If the check finds a collision, the agent
   tries the next variant of case 3 and asks again. Until the check passes, the
   RC tag waits.
4. The demo beats, the double script and the reset digest follow the new world.
   T-GATE-81's seed-regeneration clause uses the new seed file.

## Alternatives

- Re-scope beat 10 to another recall: no world change, but the segment might
  show less than the memory claim promises (the owner declined).
- Keep the gap: beat 10 fails, so T-GATE-82 fails (the owner declined).
- Hand-edit demo-3's files: breaks the generator-output rule and the seed's
  reproduction.
- Regenerate with a new seed: changes demo-1 and demo-2 as well, and with them
  every beat already written.

## Consequences

- Grading risk: medium until M11's check. A D2 collision would weaken the
  sealed set's separation from the demo. The world regenerated from the
  current tree's sealed profile would also differ from the seal record unless
  the record's generator commit is used, and the seal record already names that
  commit. If the check passes, the demo shows the claim, and the risk is low.
- Technical risk: low. The generator is deterministic, the change is three
  values in one constraints entry, and the T-EVAL-17 checks and the world tests
  run on the result before it is committed.
