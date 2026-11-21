"""Spike A-3 of milestone M1: the model bake-off harness (plan Section 13; ADR 0006, ADR 0036).

The harness measures, for each candidate model route, whether the model ends each of 50 synthetic
cases with a schema-valid tool call or structured output within 2 attempts, its 95th-percentile
latency, its sustained requests per minute, its tokens and its list-price cost. The candidates are
the Gemini API (route 3, the measured fallback) and the Claude API (route 4, the preferred
primary), each with an API key. It is spike code: not part of the application and not part of the
submission archive (ADR 0016). README.md in this directory says how to run it offline and live.
"""
