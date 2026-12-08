# The Owner Pre-approves the Recommendations, the Merge and a Faster M10

- Captured at (UTC): 2026-12-06T07:56:39Z
- Source: project owner, a typed message in this M10 session (in Chinese),
  and a relay from the owner's side-chat session that quotes the owner.
- Capture mode: faithful English translation. The message also held a
  terminal line with the notification channel's resource name and an email
  address. Neither is recorded here; the channel id is used at run time only.
- Milestone: M10 (acceptance and delivery).
- Authority: explicit owner decisions. The reading below is the agent's
  interpretation.
- Working branch: `a4/m10-release-candidate`.

## Translated request

In this session: "I pre-approve all suggested decisions and adopt the
recommendations you give. I pre-approve the push and opening the PR when the
work is done, and the merge after CI is green. The current notification
channel id was read with a terminal command: [the channel's resource name and
an email address, not recorded]. I need you to push M10 delivery and
acceptance forward as fast as possible. Unnecessary checks and re-runs of
verification may be skipped, and costs beyond what the assignment's full marks
require may be cut. M10 delivery and acceptance must move as fast as possible.
I approve T-GATE-82/83 (about 0.35 USD)."

The relay from the owner's side chat quotes the owner: "Approve all of the
suggestions and options above at once, forward them to the M10 main session,
the same requirement: deliver and pass acceptance as fast as possible." The
approved suggestions, as the relay lists them:
1. Start the dress rehearsal T-GATE-54 now on the pre-release-candidate deploy,
   at the same time as the src fixes.
2. Before the tag, T-GATE-42 runs only the cases predicted to fail. The full
   Compose run happens once, on the release-candidate images, in parallel with
   the cloud checks. A new failure found after the tag goes through the
   recorded-failure and fix path that T-GATE-56 flags.
3. The idle time the cold-start and scale-in drills need is scheduled into
   waits and the night.
4. Cloud and local Docker checks run in parallel.
5. T-GATE-82 and T-GATE-83 are approved (about 0.35 USD of model spend, inside
   the 5 USD cap).
6. The T-GATE-42 Compose run may be split across two private Docker projects,
   with a second private port range, after a check of disk and free memory.
7. The helper cap rises from 3 to 4 or 5 at a time.

## Agent interpretation

- Every decision the agent recommends counts as approved, including the
  recommended options of the questions asked so far (beat 10: the demo-world
  regeneration with the M11 session's rule-D2 check, ADR 0159).
- The agent may push the working branch, open the M10 pull request, and merge
  it after the exact-head CI run of `Assignment 4 offline verification`
  passes. It never pushes main directly.
- The monitoring step may use the given notification channel at run time. Its
  id and the project and account details never enter a repository file, a
  record or a log kept in the repository.
- Speed: local full-suite reruns that CI repeats, and repeated verification of
  unchanged results, may be skipped. Paid or long runs are limited to what the
  M10 checks of the full-marks scope need. The 5 USD cap on all model spend
  stays in force.
- The seven relayed suggestions are adopted as listed.
