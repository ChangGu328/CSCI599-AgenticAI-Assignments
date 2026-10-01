# Behavior evaluation

M4 evaluates the production ConversationAgent and unchanged provider and MCP
gateway through transparent observers. Four public, bounded queries cover a
no-tool answer despite a misleading weather keyword, a bundled note quotation,
current official documentation search, and a public-city weather dependency.
Queries describe user needs without naming tools or specifying a call sequence.

`development.json` is the development suite. `regression.json` replays previously
exposed cases with the same bounded runner and graders; it never establishes
unseen acceptance and cannot carry a runtime freeze. Freeze the runtime, lockfiles,
configuration, and evaluator after the accepted development run, then independently author
`heldout.json`. The held-out suite must link that immutable runtime-freeze evidence.
Do not modify a suite, grader, or runtime after observing held-out results and
continue to call the result held-out. A changed experiment needs a new version and
a new independently authored suite. Preserve unsuccessful attempts.

All suite files use `schema_version: 1`, a matching `split`, and exactly four `cases`.
Each case has a unique `id`, `category`, natural-language `query`, fixed
`expected_tools`, and category-specific `expectation`. Held-out data also requires
`runtime_freeze`, an assignment-relative `planning/evidence/*.json` reference.
The loader rejects unknown fields, unexpected paths, non-ASCII text, altered tool
paths, and missing note quotations before starting any provider.

## Grounded pass criteria

- Arithmetic: return only the correct numeric answer; invoke no tool.
- Note: read the expected filename, quote the requested exact sentence from the
  actual returned text, and cite that filename.
- Search: cite exact URLs from the actual result, include an official-domain
  source whose returned title/content matches the topic, and quote 6 to 25 words
  exactly from that source's returned content. The quote must contain the required
  subject terms. Whitespace is normalized, and Markdown backtick and asterisk
  delimiters are ignored in the quote and the source (ADR 0019); words, case, and
  punctuation must match. Quotes may span a line break, as in the production
  contract (ADR 0022). Every answer URL must come from the result.
- Weather: name the resolved city in the final answer, use a candidate for the
  expected city and country; pass its exact
  coordinates to a forecast requested in a later model round; state the first
  returned local ISO date with correctly labeled maximum/minimum values, Celsius,
  and the returned Open-Meteo attribution. Values must equal the returned values
  rounded to one decimal; adjacent tenths, swapped values, or wrong dates fail.

Every case also requires the expected tool path, successful calls, a nonempty
answer, and at most four model rounds. A suite permits at most one transport call
per exposed capability, four total transport calls, and sixteen model calls.
Observers reject excess calls before transport and retain failures for grading.
Only explicit online runs use the model or network. Unit tests use labeled doubles.
The one-call-per-capability rule is an evaluator-only cost and expected-path
constraint. Production Tavily calls have no separate count cap under
[ADR 0015](../planning/decisions/0015-tavily-shared-call-budget.md), and
[ADR 0020](../planning/decisions/0020-remove-output-and-call-budgets.md) removed all
production call budgets. Offline multi-search regressions cover the changed path.

Raw answers, arguments, and tool results remain transient in memory. Persist only
case identifiers/categories, boolean criteria, answer lengths and SHA-256 digests,
tool names/counts/model rounds, and token counts. The runner clears observations
between cases and never prints raw provider errors or transcripts.
Search reports also contain numeric counts for returned results, extracted and
exactly matched citations, official/topic sources, and quotation matches, including counts of extracted quotations outside the required
word range. These counts describe the parser output; unretained multiline or nested
quote formatting cannot be inferred retrospectively. Boolean
diagnostics identify unmatched URL variants that differ only by a trailing slash
or fragment. These variants still fail exact matching. Markdown link, autolink,
inline-code, quotation, and paired emphasis delimiters are presentation syntax;
removing them does not alter the cited URL or relax source acceptance.

These are small deterministic acceptance experiments, not a statistical quality
benchmark. Grounded quotation checks establish the requested factual anchors; they do
not establish unrestricted semantic correctness. Date and weather assertions use
the actual live response, not hard-coded weather values. Memory and broader
failure/security coverage remain in their own milestone tests.

Weather reports retain separate `expected_location_candidate` and
`location_named_in_answer` booleans. Their conjunction is the original
`expected_public_location` criterion; the acceptance threshold is unchanged.
See [ADR 0016](../planning/decisions/0016-weather-answer-context.md).
