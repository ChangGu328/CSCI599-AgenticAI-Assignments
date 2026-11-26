"""What the desk and gate services share: build identity, settings, health, failure injection, identity
on the service edges, redaction and the append-only trace (M3 walking skeleton).

The vendor agents of counterparty (M7) never import this package: the A2A check needs the desk and
the vendor side to share no code.
"""
