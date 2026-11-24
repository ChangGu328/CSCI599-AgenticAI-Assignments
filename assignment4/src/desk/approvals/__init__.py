"""Human-in-the-loop approval workflows (M6): the approval request, the interrupt and the decision read.

The seam of plan Section 5 is already the skeleton's: the request row is written insert-if-absent
in its own node before the interrupt node, because an interrupted node runs again from its first
line on resume; the interrupt payload carries only the request id and the packet hash; the node
after the resume reads the decision by the request id and never routes on the resume value. The
payment is made by gate, never by this graph. In M3 the store is the stub of desk.ports.
"""
