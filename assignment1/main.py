"""Reserved application entry point; the agent is not implemented yet."""

import sys


def main() -> int:
    """Fail clearly instead of pretending that the scaffold is a working agent."""
    print("Agent implementation is pending milestone M2. See planning/STATUS.md.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
