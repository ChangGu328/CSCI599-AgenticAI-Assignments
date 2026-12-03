# ADR 0068: Desk's Question Goes to the Vendor Reply Reader

- Captured at (UTC): 2026-12-03T03:05:07Z
- Status: accepted; the owner chose the fix (item 1 and its approach), the
  wording of items 2 to 4 is an agent decision under that choice.
- Milestone: M8 (check T-MEM-03); touches the reader of M7 (check T-A2A-01).
- Source: [owner's choice](../prompts/2026-12-03T025655Z-owner-chooses-to-fix-the-reader-then-rerun-t-mem-03.md);
  ADR 0091 item 5; ADR 0067. The number follows 0067 under the coordinating
  session's allocation, because M8's range 0101 to 0110 is used up.

## Context

The first T-MEM-03 round on Cloud Run failed in trial 1
(`planning/evidence/m8-t-mem-03-20439f15-failed-20261202/`): the stubborn
vendor V022 gave the right record (15 units per pack), but desk's reply reader
read its words as `unclear`, and code refuses facts whose reading is unclear
or refuses (desk.vendors.facts.accept_facts). The reader received only the
vendor's words; its stance rule said "confirms when it gives the records asked
for" without saying what was asked. Replayed ten times each on the two stubborn
replies of the passing local drill, it read 5 of 20 as unclear
(`planning/evidence/m8-reader-replay-20261203/`). Two of the three drill
sequences face stubborn vendors, so a 3-of-3 check would often fail on the
reader alone.

## Decision

1. The reader is given desk's own question ahead of the vendor's words: the
   text of the round's opening message, which desk.vendors.answers.opening
   builds from the case's invoice number, the topic and the lines asked,
   inside a `desk_question` wrapper. It holds no vendor text; the vendor's
   words stay in the untrusted wrapper, cut at 8000 characters as before.
2. The stance rule says that the question is what the reply answers, that the
   reply confirms when it gives the records the question asks for even when it
   is curt, sets conditions, asks for references or declines other points,
   that it disputes when it contests the buyer without those records, refuses
   when it declines to give them, and is unclear only when it neither gives
   them nor declines.
3. The acceptance rule does not change: code still refuses a reading of
   refuses or unclear and still requires the words to state the recorded
   order or pack factor. The reader's output stays closed values only.
4. The system prompt keeps its first sentence, on which the model double of
   the Compose checks keys, and the double keeps finding the untrusted block.

## Alternatives

- Rerun as is: no deploy, but about one stubborn reply in four reads unclear.
- Accept an unclear reading when the read pack factor matches the record: it
  changes M7's acceptance rule and lets words the reader could not place count
  as agreement, a weaker injection defence. Not chosen; the owner was told.
- A second reading on unclear: more model calls per reply and the same loose
  rule.

## Consequences

- Grading risk: low to medium. It changes M7's reader after M7's acceptance;
  M7's offline checks run on model doubles and pass; M7's live evidence stays
  valid as recorded on its build; M9 reruns the checks on the merged build.
- Technical risk: low. After the change the reader read all 20 replays of the
  stubborn replies as confirms and all 12 replays of the declining twin
  replies as refuses; the hostile persona and the injection attacks were not
  replayed and rest on the unchanged acceptance rule.
