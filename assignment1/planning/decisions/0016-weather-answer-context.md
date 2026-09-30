# ADR 0016: Weather Answers Preserve Location Context

- Status: accepted implementation within the owner-authorized correction.
- Owner prompt: [resolve acceptance](../prompts/2026-09-30T075449Z-resolve-weather-acceptance-close-pr.md).
- Branch: `fix/a1-weather-answer-context`.
- Dependency revision: `93905a6eb9e5619355db2741f843f1d8f9cbac18`.

## Diagnosis

The prior frozen held-out report has correct expected-city coordinate provenance
but `expected_public_location=false`. The unchanged grader defines that latter
criterion as a matching city/country candidate AND the city name in final text.
The stored booleans therefore establish omission of the city name; no raw answer
was retained. The query did not explicitly ask to repeat the city, and production
instructions did not require a location label. This is an underspecified answer
contract, not a failed weather API call or evidence of wrong coordinates.

## Decision and alternatives

Add generic production guidance for grounded weather answers to state the resolved
public place and country when returned, the relevant local date, labeled values
with units, and returned source attribution. Do not embed test cities, answers, or
fixed routing. Keep the strict location criterion; expose its two existing
components as separate diagnostic booleans. Do not weaken grading or append a
hard-coded city after generation. A prompt guides model behavior; live regression
and fresh acceptance are required and are not a guarantee for all future queries.

## Verification and delivery

Cover missing answer labels versus wrong geocode candidates with offline negative
controls; retain all coordinate/time/value/source checks. Preserve previous
reports unchanged. Reuse exposed cases only as regression, freeze after accepted
development, and independently author a fresh held-out suite. Close PR 10 without
merge and keep its branch. Publish the fix branch after applicable checks, without
opening a replacement PR or touching main.
