"""Multi-agent collaboration via A2A protocol (M7, gated): the vendor contact and its durable wait.

The node vendor_contact_and_wait (nodes.py) calls the case services' vendor contact. In the agent wiring
that is desk.vendors.contact.A2AVendorContact, which runs a dispute step as A2A tasks with the vendor's
agent in counterparty (ADR 0091); the skeleton and baseline wirings keep the M3 stub of desk.ports, and the
ablation's test-only wiring is desk.vendors.contact.DisabledVendorContact.
"""
