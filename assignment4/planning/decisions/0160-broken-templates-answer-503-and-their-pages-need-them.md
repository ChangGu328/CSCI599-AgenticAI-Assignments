# ADR 0160: Broken Templates Answer 503, and Their Pages Need Them

- Captured at (UTC): 2026-12-06T07:52:00Z
- Status: accepted; agent decisions before the release-candidate tag.
- Milestone: M10 (checks T-GATE-36 and T-GATE-42).
- Source: planning/TEST_PLAN.md row T-GATE-36 ("pages needing no broken
  dependency answer 200"); [ADR 0152](0152-the-owners-release-candidate-choices.md)
  (the release-candidate checks); the T-GATE-42 Compose runner
  (evals/release/gate42_compose.py).

## Context

The T-GATE-42 Compose runner drills every dependency of the dependency
inventory, the start-up files included, with the judges of deploy/drills.py.
A code reading, and then unit tests that run the runner's own judges, found
that the services did not name many failed dependencies. Fixes landed in
d87e0b0b. One kind of case still failed. A corrupt base.html, login.html,
status.html, desk_status.html, queue.html, inbox.html, an included partial or
payment_run.html made the page that renders it answer 500, with no reason.

The page clause of startup_verdict requires 200 from every page whose needs do
not include the broken dependency. The needs table (drills.REQUEST_NEEDS)
lists no start-up file for any page, because the M3 drills never break one.
Either answer is wrong under that table: a 500 is a crash, and a 200 would
report a page that cannot be shown as a success.

## Decision

1. servicekit's render catches a template that fails to load or render and
   answers a built-in page with status 503. That page uses no template file
   and names the template at fault in the notice the drills read. The wording
   is the same as the start-up configuration problem. /health renders no
   template and keeps answering JSON.
2. The T-GATE-42 runner marks a page as needing a template file when the page
   renders it directly, through extends or include, or through the sign-in for
   a signed-in page. It passes those needs to the unchanged judge. The
   route-to-template table is static in the runner, which imports no src
   module. A test that may import src checks the table against the routes'
   render calls, so a page rendering an unlisted template fails the test.
3. deploy/drills.py and its recorded tables stay as they are. The M3 drill
   cases never break a start-up file.

## Alternatives

- Answer 200 from the built-in page: the page clause would pass, but a page
  that cannot be shown would count as a success.
- Change the judge's 200 rule: the row's pass condition would weaken.
- Leave the 500: a crash with no reason, which the start-up row fails.

## Consequences

- Grading risk: low. Each start-up-file case is judged as the row states. A
  page that needs the broken file names it with 503, and the others answer
  200.
- Technical risk: low. The static table can drift from the routes, and the test
  of item 2 catches that. The Compose run on the release-candidate images is
  the live confirmation.
