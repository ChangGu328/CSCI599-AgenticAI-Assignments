# ADR 0069: A Later Round Asks Only Lines Desk Asked

- Captured at (UTC): 2026-12-04T00:58:14Z
- Status: accepted. Agent decision on a hardening fix in M7's area after M7's
  acceptance; no owner words were given for it, and the owner may change it.
- Milestone: M7, after its acceptance (check T-A2A-01; touches T-A2A-12).
- Source: the review of ADR 0068 on the M8 branch `a4/m8-vendor-wiring`, which
  found the gap; the coordinating M8 session handed this fix to a session of
  its own. The number is the next free one below M8's range 0101 to 0110 and
  M9's reserved 0111 and up, after 0067 and 0068 on the M8 branch.

## Context

A completed round's artifact carries the vendor's record facts as a data part
(desk.vendors.facts.VendorFacts). For pack factors, the stubborn persona answers
one line per task and lists the rest as `unanswered`, and desk opens a second
round about those lines (check T-A2A-12). desk took the `unanswered` list as it
came, in two places of desk.vendors.contact.A2AVendorContact: `_settle`, which
returns the lines for the next round, and `_dispute`, which reads the stored
facts of a completed round when a run resumes before the second round was
opened.

The data part is the vendor's, so it is untrusted. A vendor could list as
unanswered a line desk never asked about, with closed codes that pass
validation. That line would enter desk's next opening message and, on the M8
build where ADR 0068 gives the reader desk's question, the question the reader
sees. It would not make facts count: accept_facts still checks the factors
against the lines asked, and `_settled` still compares with the first round's
opening. But desk would ask a vendor about a line on the vendor's word, and a
vendor that answered every line asked and listed only an added line would get a
second round where none was due.

## Decision

1. desk keeps a line of the vendor's `unanswered` list only when the round's
   opening asked about it: `still_unanswered` keeps those lines in the vendor's
   order, once each, and drops every other.
2. The lines a round asked about are read from the round's opening message as
   desk committed it before the send (`_asked_lines`), not from the ledger's
   current dispute lines. The opening is what went to the vendor: it is capped
   at the template's limit, and on a resumed second round it is a subset of the
   ledger's lines. A round without a committed opening falls back to the lines
   the step was given.
3. Both places apply the rule. When nothing is left after the filter, a resumed
   run returns as the first run does for the same facts (no second round), so a
   restart does not change the outcome.
4. What desk stores does not change: the evidence row keeps the vendor's facts
   as received, the extra line included. No M3 shared type, state schema field
   or trace event field changes.

## Alternatives

- Intersect with the ledger's dispute lines instead of the round's opening:
  simpler, but on a resumed second round it would let a vendor bring back a line
  of the first round that the second did not ask about. Not chosen.
- Refuse the whole reply when it lists a line not asked: it would throw away a
  valid answer for the lines asked because of one added line, which narrows the
  function. Not chosen.
- Leave it, since accept_facts already guards what counts: the vendor would
  still steer what desk asks next. Not chosen.

## Consequences

- Grading risk: low. The change removes no expected behavior: desk still asks
  again about every line it asked that the vendor left, and the second-round
  check T-A2A-12 still holds. It changes M7 code after M7's acceptance; M7's live
  evidence stays valid as recorded on its build, its offline tests pass on this
  commit, and M9 reruns the checks on the merged build (T-GATE-97).
- Technical risk: low. Three link tests against the real counterparty, with a
  labelled double that adds an unasked line to its real data part, and two unit
  tests, all tagged T-A2A-01, pass with the fix; all three link tests fail when
  the filter is replaced by the identity. A dry merge of this branch with
  `a4/m8-vendor-wiring` reports no conflict; on that build the reader's
  `DeskQuestion` takes the filtered lines.
- Not changed, noted for the owner: accept_facts still receives the lines the
  step was given, which on a resumed second round can be the ledger's full list
  rather than that round's opening; it stays bounded by the first round's
  opening through `_settled`.
