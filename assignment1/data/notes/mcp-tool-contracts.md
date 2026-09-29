# MCP discovery and tool contracts

Original educational note for this assignment; not an official course handout.

MCP separates tool discovery from tool execution. A client first lists available tools and inspects their names, descriptions, and input schemas. It then calls a selected tool with an argument object. Tool results may contain structured data or text, and a tool execution error is distinct from a transport failure.

Descriptions help an agent choose a capability, while schema validation checks the shape of the proposed arguments. Neither replaces access controls. Treat a server's descriptions and returned content as external data, and expose only the operations the application intends to permit.

Reference: [MCP discovery and tool contracts](https://modelcontextprotocol.io/specification/2025-11-25/server/tools).
