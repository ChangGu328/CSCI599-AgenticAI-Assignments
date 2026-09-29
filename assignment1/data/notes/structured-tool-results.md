# Structured MCP tool results

Original educational note for this assignment; not an official course handout.

FastMCP derives tool descriptions and schemas from Python function signatures and type annotations. Structured return values let a client inspect specific fields instead of guessing the shape of a prose response. Explicit input constraints and controlled tool errors make the interface easier to test.

The resource catalog returns a small set of metadata fields and a relative note filename. A later filesystem read can retrieve that note through a separate MCP capability. The catalog does not return local absolute paths, credentials, arbitrary database rows, or the complete contents of unrelated files.

Reference: [Structured MCP tool results](https://gofastmcp.com/servers/tools).
