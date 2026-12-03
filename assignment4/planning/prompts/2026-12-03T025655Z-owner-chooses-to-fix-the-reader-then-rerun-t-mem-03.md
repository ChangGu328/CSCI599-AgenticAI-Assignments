# The Owner Chooses to Fix the Vendor Reply Reader, Then Rerun T-MEM-03

- Captured at (UTC): 2026-12-03T02:56:55Z
- Source: project owner, a button answer in the M8 session.
- Capture mode: verbatim; the owner chose a button whose label is English. The
  message above the button, written by the agent in Chinese, is translated.
- Capture note: the answer arrived shortly before this clock reading.
- Milestone: M8 (check T-MEM-03).
- Authority: explicit owner decision.
- Working branch: `a4/m8-vendor-wiring` at `b807edef`.

## Translated request

The question: "How should T-MEM-03 proceed?" The buttons were "Fix reader,
then rerun" and "Rerun as is". The owner's answer, verbatim: "Fix reader, then
rerun".

The message above the question said, translated:

1. The read found the cause: the vendor V022 (persona stubborn) had the right
   record (DN-76449986, item 4823051, 15 units per pack), but desk's reply
   reader, which sees only the vendor's words and not what desk asked, read its
   curt reply that conceded the record while demanding references as unclear,
   so code refused it. In the local run that passed, replies of the same shape
   read as confirms: the reading varies because the stance rule is loose and
   the question is missing. Two of the three trials (dev-s01, dev-s03) face
   stubborn vendors.
2. Option 1 (recommended), fix the reader, then rerun: give the reader desk's
   own question (the topic and the lines asked) as trusted context and state
   the stance rule plainly (confirms whenever the reply gives the records asked
   for, whatever its tone or demands for references; unclear only when it
   gives no record and does not decline). The safety design stays: closed
   output only, the vendor's words untrusted, code still requiring the words
   to match the records. Measure the reader's unclear rate on the stored
   stubborn replies 20 times before and 20 times after (about USD 0.02); add
   offline tests and a new decision record 0068; redeploy without recreating
   the database (under about USD 0.50); the owner reruns the drill (model
   ceiling USD 0.60). New spend in all under about USD 1.10. Risk: it changes
   M7's reader; M7's offline checks use model doubles; M7's live evidence
   stays valid on its build; M9 reruns on the merged build. Grading risk low
   to medium.
3. Option 2, rerun as is: no deploy, model ceiling USD 0.60, but the same
   variable reading may fail a trial again.
4. Accepting an unclear reading when the pack factor matches the record was
   named and not recommended, because it changes M7's acceptance rule and
   weakens the injection defence.

## Agent interpretation

- Approved: the reader change of item 2 with its offline tests and decision
  record 0068; the before-and-after reader measurements with the live model
  (about USD 0.02); one live deploy of the fixed build from a clean committed
  tree without --recreate-database (under about USD 0.50); the migration-job
  executions the drill needs; one owner-run drill round with a model ceiling of
  USD 0.60.
- Not granted: changing the acceptance rule in desk.vendors.facts, a further
  deploy or drill round beyond these estimates without a new quote, a push, a
  tag push, a pull request or a merge.
