# Author report: m9 RAGAS frozen question set

## Files and folders read, listed, or searched

All paths are relative to this folder.

- `TASK.md` (read in full)
- `corpus_manifest.json` (searched for the pinned commit only)
- `peps/` (listed with glob patterns, e.g. `peps/pep-0*.rst` and brace lists of
  specific PEP numbers, to check which files exist)
- PEP files read in part or searched for headings/terms:
  `peps/pep-0008.rst`, `peps/pep-0013.rst`, `peps/pep-0308.rst` (read in full),
  `peps/pep-0405.rst`, `peps/pep-0440.rst`, `peps/pep-0465.rst`,
  `peps/pep-0479.rst`, `peps/pep-0484.rst`, `peps/pep-0498.rst`,
  `peps/pep-0517.rst`, `peps/pep-0518.rst`, `peps/pep-0526.rst`,
  `peps/pep-0557.rst`, `peps/pep-0563.rst`, `peps/pep-0570.rst`,
  `peps/pep-0572.rst`, `peps/pep-0584.rst`, `peps/pep-0601.rst`,
  `peps/pep-0602.rst`, `peps/pep-0616.rst`, `peps/pep-0618.rst`,
  `peps/pep-0649.rst`, `peps/pep-0654.rst`, `peps/pep-0668.rst`,
  `peps/pep-0701.rst`, `peps/pep-0723.rst`, `peps/pep-0758.rst` (read in full),
  `peps/pep-0765.rst`, `peps/pep-3333.rst`

Nothing outside this folder was read. Besides the two output files, I wrote no
other files.

## How the PEPs and questions were chosen

- I began with a list of candidate PEPs across language features, the standard
  library, packaging, typing, and process, then used glob to check which ones are
  in `peps/`. Only PEPs that exist there are used.
- Main subjects: 25 different PEPs, one per question (572, 616, 584, 479, 758,
  440, 668, 8, 557, 602, 3333, 618, 465, 308, 570, 518, 765, 526, 649, 701, 517,
  13, 654, 405, 723). Supporting PEPs in the multi questions are 601, 484, 563,
  498 and 518. PEP 518 is the main subject of R16 and a supporting PEP in R21, so
  no PEP is the main subject of more than two questions.
- The mix covers well-known PEPs (8, 572, 484/526, 498, 557, 3333) and less-known
  ones (602, 668, 758, 765, 601, 723, 618). By area: language syntax and semantics
  (572, 479, 584, 616, 758, 765/601, 465, 308, 570, 654, 701/498), stdlib and
  runtime (557, 3333, 405, 618), packaging (440, 668, 518, 517, 723), typing
  (526/484, 649/563), and process/governance (8, 13, 602).
- Types: 11 fact (R01-R11), 5 rationale (R12-R16), 5 multi (R17-R21), and 4
  summary (R22-R25).
- 12 of the 25 questions name the PEP number (R03, R05, R08, R10, R13, R15, R16,
  R17, R19, R21, R23, R24). The other 13 describe only the topic.
- Every question is answered by section body text, not by header fields. I wrote
  each reference only after reading the cited sections, and I chose topics where
  the PEP text gives a clear answer.

## Self-checks run and results

1. JSON / ASCII / counts: I wrote the file by hand with 2-space indentation, and
   the only escapes are `\"` in R21. A regex search for non-ASCII characters found
   none. A count of `question_type` values gave 11 fact, 5 rationale, 5 multi and
   4 summary. IDs run R01-R25 in order. I have no shell, so I could not run a JSON
   parser; validity was checked by careful manual review only.
2. Sources: every `pep` number was confirmed to exist in `peps/` via glob. Every
   `section` string was taken from heading listings, found with a multiline regex
   for title lines followed by underline characters, or seen directly while
   reading. No "Copyright" or empty section is used.
3. Support: I re-checked each reference against the text of its listed sections
   and fixed a few problems along the way:
   - The PEP 557 mutable-default error is `TypeError`, not `ValueError`.
   - The R24 wording about the `home` key now matches PEP 405.
   - The PEP 649 "supersede" claim is phrased as "is meant to supersede", which
     follows its Overview text.
4. Phrasing rules: a search for "now", "current" and "latest" found one "now" in
   the R20 reference, which I removed. All questions are between 8 and 60 words.
   Reference sentence counts are within the required limits for each type.

## Things I was unsure about

- R21 cites PEP 517 section "Source trees". In the file this heading uses an
  overline/underline style, and the title line has a leading space
  (` Source trees`). I used the stripped text "Source trees". A checker that
  compares raw lines without stripping might not match it.
- Several PEPs (517, 570, 584, 649) use overline+underline headings for some
  sections. The section
  strings are the title text without the over/underlines.
- R20: PEP 498 never states the "cannot reuse the enclosing quote" restriction
  directly; it follows from the tokenization rule in its Specification section.
  The reference therefore leans on PEP 701's Motivation section, which lists that
  restriction explicitly. Both sections are cited.
- R13: PEP 465's "Precedence and associativity" section discusses
  right-associativity intuitions using `R S x` and `Mat @ Mat @ vec`. The reference
  sums these up briefly.
- PEP 13 has a "Current steering council" section; I deliberately did not use it
  because it depends on time.

## Round 2 replacements

Eight questions were replaced in place. Each kept its ID and question_type, and
each now has a new main PEP on a new topic:

| ID  | Type    | Old main PEP / topic           | New main PEP / topic                                   |
|-----|---------|--------------------------------|--------------------------------------------------------|
| R03 | fact    | 584 dict union                 | 3134 how chained exceptions are reported               |
| R07 | fact    | 668 externally managed envs    | 604 `X \| Y` union types (equality, isinstance)        |
| R08 | fact    | 8 maximum line length          | 678 `BaseException.add_note()` / `__notes__`           |
| R09 | fact    | 557 dataclass mutable defaults | 448 multiple `*`/`**` unpackings in calls              |
| R11 | fact    | 3333 WSGI application object   | 475 automatic retry of system calls on EINTR           |
| R22 | summary | 13 steering council            | 420 implicit namespace packages                        |
| R23 | summary | 654 exception groups           | 380 `yield from` delegation to subgenerators           |
| R25 | summary | 723 inline script metadata     | 750 template strings (t-strings)                       |

The 8 new main PEPs are all different from each other. None of them is on the
excluded list, and none is the main subject of any of the other 17 questions.
The other 17 questions were not changed. R24, which was not replaced, still has
PEP 405 as its main PEP, which is on the excluded list. I left it alone as
instructed. Half the replacements name the PEP number (R03, R08, R23), the same
as the questions they replace, so the file still has 12 of 25 questions that
name the number.

### Files read, listed, or searched in this round

- `ragas_questions.json` (read and edited)
- `AUTHOR_REPORT.md` (read and appended)
- `peps/pep-3134.rst`, `peps/pep-0604.rst`, `peps/pep-0678.rst`,
  `peps/pep-0448.rst`, `peps/pep-0475.rst`, `peps/pep-0420.rst`,
  `peps/pep-0380.rst`, `peps/pep-0750.rst`. For each one I listed the headings
  with a multiline regex and read the cited sections in full.

I relied on the file listing from round 1 to know these files exist; all 8 had
appeared in round-1 glob results. Nothing outside this folder was read.

### Checks run on the whole file

1. ASCII and wording: a regex search for non-ASCII characters and for
   "now", "current", "currently" and "latest" found no matches anywhere in the
   file.
2. IDs and types: R01-R25 appear in order, and the types are 11 fact,
   5 rationale, 5 multi and 4 summary.
3. JSON: I re-read the edited region (R03-R11) and the summary block to check
   structure, commas and brackets. I still have no shell or JSON parser, so
   validity was checked by eye only.
4. Sources: every new section string was copied from that PEP's heading list.
   I avoided PEP 420's "Dynamic path computation" because three different
   sections in that file share the heading. Headings with inline markup, such as
   "The ``Template`` Type" and "No ``Template.__str__()`` Implementation", were
   copied with their backticks.
5. Support: each new reference was checked against its cited sections. Fixes made
   in this round:
   - Removed "(earliest)" from R03, because the PEP doesn't say it.
   - Rewrote a "PEP 701" mention in R25 as a description, so it doesn't read like
     a citation marker.
6. Length: all new questions are between 8 and 60 words. The new fact references
   have 3-4 sentences each and the new summary references have 5 each, within
   the required ranges.
7. Coverage: the set still has 25 different main PEPs, and no PEP is the main
   subject of more than two questions.

### Unsure about in this round

- R07: PEP 604's "Specification" section has only one sentence of body text
  before its subsections, but that sentence supports the claim about annotations,
  so I cited it.
- R09: the reference says comprehension unpacking was "dropped ... because of
  readability concerns". The PEP says it met strong readability concerns with
  only mild support and was not accepted, which I take to mean the same.

## Round 3 replacement

R20 was replaced in place and is still type "multi". The old question compared
f-string restrictions in PEPs 498 and 701. The new question is about how class
decorators (PEP 3129) extended function decorators (PEP 318), and why class
decorators were added after first being considered unnecessary given
metaclasses. Its sources are PEP 318 ("Motivation", "Background",
"Current Syntax") and PEP 3129 ("Abstract", "Rationale", "Semantics",
"Implementation"). Neither 318 nor 3129 is on the avoid list, and neither
appears anywhere else in the file. Like the old R20, the new question does not
name a PEP number, so 12 of 25 questions still name one. The other 24 questions
were not changed.

This round was interrupted once: the session stopped right after the first edit
of R20, before any checks were run or the report was written. The work was
finished in a second pass, which re-read the sources, fixed the reference, ran
the checks, and wrote this section.

### Files read, listed, or searched in this round (both passes)

- `peps/` (globbed for a list of candidate PEP numbers to see which files exist:
  0202, 0274, 0289, 0285, 0237, 0342, 0255, 3102, 3104, 3113, 3115, 3119, 3129,
  3132, 3135, 3141, 3155, 3101, 0435, 0663, 0585, 0412, 0471, 0446, 0567, 0450,
  0485, 0318, 0307). I did not open any of these except 318 and 3129.
- `peps/pep-3129.rst`: read in full before the interruption. Abstract through
  Implementation were re-read in the second pass.
- `peps/pep-0318.rst`: headings listed with a multiline regex, and lines 10-299
  read before the interruption. The Motivation, Background (class-decorator
  paragraph), and Current Syntax sections were re-read in the second pass.
- `ragas_questions.json`: read near R20, edited, and searched.
- `AUTHOR_REPORT.md`: read the end of the file, then appended this section.

### Checks run

1. Claim-by-claim support: every claim in the new R20 reference was checked
   against the re-read sections. Two phrases went beyond the text and were fixed
   in the second pass:
   - The draft said class decorators were "left out because" metaclasses could
     do the same job. PEP 318 doesn't give that as the reason. The sentence now
     uses PEP 3129's wording: class decorators "were seen as obscure and
     unnecessary thanks to metaclasses".
   - The draft said class decorators "were accepted". Acceptance is in PEP
     3129's "Acceptance" section, which is not cited. The sentence now says the
     BDFL and community "re-evaluated class decorators and recommended their
     inclusion", which is in the cited Rationale section.
   - I left out any Python version for when class decorators arrived.
     PEP 318 says 2.6 and PEP 3129 says 3.0, so that detail is disputed.
2. Avoid list: the cited PEPs 318 and 3129 are not on it.
3. Whole-file self-checks:
   - A regex search for non-ASCII characters and for "now", "current",
     "currently" and "latest" found no matches.
   - IDs R01-R25 are in order, and the types are 11 fact, 5 rationale, 5 multi
     and 4 summary.
   - Every cited PEP file exists in `peps/`.
   - Every R20 section name was copied from the heading lists.
   - There are 25 different main PEPs, and none is the main subject of more than
     two questions.
   - The R20 question is about 30 words.
   - The R20 reference has 4 sentences, within the 2-5 allowed for multi, and
     cites sections from two PEPs.
   - The edited R20 block was re-read to check the JSON structure. Validity was
     checked by eye only, since no JSON parser is available.
