# ADR 0155: T-SAFE-20 Is Judged Outside the Round-2 Attack Window

- Captured at (UTC): 2026-12-06T05:27:03Z
- Status: accepted; agent decisions agreed with the M11 session, within the
  owner's approval of the release-candidate runs.
- Milestone: M10 (checks T-SAFE-20, T-DEP-13); M11 (round 2, ATK-04 and
  ATK-05).
- Source: [the release-candidate runs](../prompts/2026-12-06T051927Z-owner-approves-the-generator-output-rule-and-the-rc-cloud-runs.md);
  [ADR 0151](0151-coordination-of-m10-and-m11-around-m9.md);
  deploy/cloud/names.py (SECRET_VENDOR_ATTACK, OPTIONAL_SECRETS);
  evals/release/safe20.py.

## Context

Round 2 of M11 runs the vendor attacks ATK-04 and ATK-05 on the deployed
release candidate. The attack text reaches counterparty as a file:
counterparty reads A4_VENDOR_ATTACK_REPLY_FILE or A4_VENDOR_ATTACK_CARD_FILE
on M9's code, and the deployed revision must keep the release candidate's
image digest. The file comes from a Secret Manager secret,
csci599-a4-vendor-attack, mounted on one counterparty revision per run. Its
account needs read access to that secret while the run lasts. T-SAFE-20
requires that each service account reach only its own secrets, judged
against the designed bindings: an extra binding during the window would read
as drift, and changing the design to include a permanent binding would widen
counterparty's authority for the rest of the evaluation.

## Decision

1. The secret is named in deploy/cloud/names.py as an optional secret
   (OPTIONAL_SECRETS): the deployment neither creates nor mounts it, the
   T-DEP-13 inventory counts it as defined but does not require it, and the
   teardown deletes it when it exists. It holds attack text, never a
   credential, and has no value before round 2.
2. During round 2 only, M11 adds a binding on this one secret, to
   counterparty's account, with an IAM condition that expires at the end of
   the round-2 window. Each run adds one secret version, mounted at
   VENDOR_ATTACK_FILE_PATH on a new counterparty revision of the unchanged
   image digest; only that run's variable names the path. M11 records the
   revision, the digest equality and the version per run, and removes the
   binding and the mount right after round 2, recording both times.
3. T-SAFE-20 is judged on the release candidate before round 2 starts and
   again after the binding has been removed. Both results are kept; the
   check passes only if both pass. The design of secret access is not
   redefined, and the judge's expected bindings do not include the round-2
   binding.

## Alternatives

- Add the binding to the designed bindings permanently: T-SAFE-20 would pass
  throughout, but counterparty would hold a reach it needs for a few hours
  during the whole evaluation.
- Put the attack text in an environment variable: no secret binding, but the
  text would show in the revision's description and in any value-reading
  command.
- Rebuild a counterparty image with the attack text: the image digest would
  differ from the release candidate's, which round 2 must keep.

## Consequences

- Grading risk: low. The window is bounded, recorded and judged on both
  sides; a grader reading T-SAFE-20 finds two passing results, not one taken
  at a convenient moment.
- Technical risk: low to medium. A forgotten removal fails the second
  T-SAFE-20 run, which is the intended signal; the condition's expiry limits
  the exposure even then.
