# ADR 0166: A Gemini Key Holds a Dot, and the Second Release Candidate

- Captured at (UTC): 2026-12-06T10:27:01Z
- Status: accepted; agent decisions under the owner's pre-approval of
  2026-12-06 (prompt record 2026-12-06T075639Z). The owner ran the key check
  below in their terminal.
- Milestone: M10 (checks T-OBJ-02, T-GATE-41, T-GATE-36, T-GATE-42).
- Source: the release-candidate deploy of a4-m10-rc-1 (34f04b10, build
  build-82224d9535b8); [ADR 0160](0160-broken-templates-answer-503-and-their-pages-need-them.md)
  and commit d87e0b0b (the key-form check).

## Context

The deploy of a4-m10-rc-1 completed. gate answered status ok, and every
dependency of desk was ok. Yet desk answered status degraded, with one
configuration problem: "GEMINI_API_KEY is not in the form of an API key".
The key-form check (KEY_FORM) came in d87e0b0b, after the pre-release deploy.
It allowed letters, digits, '-' and '_'. The owner checked the secret without
showing it, using a command that printed only its length and the classes of
the characters outside that set. The answer: 53 characters, holding '.'. A
Gemini API key of the newer kind holds a dot, so the check was too strict.
T-OBJ-02 needs every health endpoint to report the build with every
dependency available, which a degraded desk does not show. counterparty has
the same check.

## Decision

1. KEY_FORM in src/desk/model_factory.py and src/counterparty/voice.py
   allows '.' as well: one token of 20 to 512 letters, digits, '.', '-' or
   '_'. Tests add a dotted key shape, which is well formed, and keep a short
   word malformed.
2. The release-candidate tag moves to a4-m10-rc-2 on this commit, which is
   deployed with --recreate-database (dev world). The location rule of
   T-GATE-56 and every RC check now count from a4-m10-rc-2. a4-m10-rc-1 stays
   a local tag of the release candidate that was replaced.
3. Between rc-1 and rc-2, src/, db/ and deploy/ differ only in these two
   regular expressions and their message text. Checks made on the rc-1 images
   whose inputs never hold a dotted key carry over: T-GATE-81 (placeholder
   keys) and the full T-GATE-42 Compose run (its malformed value is the word
   "malformed", outside both forms). The T-GATE-42 key-file cases run again on
   images built from rc-2, as confirmation. The deployed checks (T-GATE-41,
   T-OBJ-02, T-GATE-54, the cloud drills, T-GATE-82 and T-GATE-83) run on the
   rc-2 deploy only.

## Alternatives

- Store the key in another form: the provider issued it in this form, and the
  check exists to catch a damaged value, not a valid key.
- Keep rc-1 with desk degraded: T-OBJ-02 fails.
- Remove the check: a key with spaces or quotes left in would go unnamed again.

## Consequences

- Grading risk: low. The deployed release candidate reports ok on every
  service, and the carry-over of the two local checks is bounded by the diff
  that this record names.
- Technical risk: low. A dotted value now passes the form check; the provider
  still judges the key on its first call, as before.
