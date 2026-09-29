# Validate HTTP request bodies

Original educational note for this assignment; not an official course handout.

An HTTP service receives untrusted input. A typed request model describes required fields and their data types, so the framework can validate a JSON body before passing it to application logic. Application-specific limits still need explicit decisions, including maximum body size, string length, and accepted identifiers.

For an agent endpoint, reject invalid input before a paid model call. Return an understandable, stable error without echoing secrets or the complete request. Health checks should be inexpensive and should not pretend to prove that every external provider is currently available.

Reference: [Validate HTTP request bodies](https://fastapi.tiangolo.com/tutorial/body/).
