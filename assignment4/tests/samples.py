"""Synthetic credential-shaped samples for the tests. Standard library only.

Every sample is assembled at run time, so that no file in the repository, and
no compiled bytecode, contains a string that looks like a credential. None of
them is or ever was a working credential.
"""

from __future__ import annotations

FILLER = "Ab3dE6gH9jK2mN5pQ8sT1vW4yZ7cF0hJ3lM6nR9tU2wX5zA8bD1eG4iK7mP0q"


def url(scheme: str, user: str, password: str, rest: str) -> str:
    """A URL with a user part and a password part, assembled at run time."""
    return "".join([scheme, ":", "//", user, ":", password, "@", rest])


def credential_samples() -> dict[str, str]:
    """One synthetic sample per secret pattern, keyed by the pattern name."""
    return {
        "openai-or-anthropic-style key": "".join(["sk", "-", FILLER[:32]]),
        "google api key": "".join(["AI", "za", FILLER[:35]]),
        "nvidia api key": "".join(["nvapi", "-", FILLER[:30]]),
        "tavily api key": "".join(["tvly", "-", FILLER[:24]]),
        "langsmith api key": "".join(["lsv2", "_pt_", FILLER[:32]]),
        "github token": "".join(["gh", "p_", FILLER[:36]]),
        "hugging face token": "".join(["hf", "_", FILLER[:34]]),
        "slack token": "".join(["xox", "b-", "1234567890", "-", "abcdefghij"]),
        "telegram bot token": "".join(["123456789", ":", FILLER[:35]]),
        "google oauth client secret": "".join(["GOCSPX", "-", FILLER[:28]]),
        "google refresh token": "".join(["1/", "/", FILLER[:40]]),
        "aws access key id": "".join(["AKIA", "ABCDEFGHIJKLMNOP"]),
        "tailscale key": "".join(["tskey", "-", "auth-", FILLER[:24]]),
        "private key block": "".join(["-----BEGIN ", "RSA PRIVATE KEY", "-----"]),
        "url with embedded credentials": url("https", "user", "hunter2", "example.com/x"),
    }


def template_urls() -> list[str]:
    """URLs whose password part is a template, a placeholder or a mask, not a credential."""
    return [
        url("postgresql", "${POSTGRES_USER}", "${POSTGRES_PASSWORD}", "db:5432/desk"),
        url("postgresql+psycopg", "{user}", "{password}", "{host}/{name}"),
        url("postgresql", "{settings.user}", "{settings.password}", "localhost/desk"),
        url("postgresql", "USER", "PASSWORD", "HOST/DB"),
        url("postgresql", "user", "password", "localhost:5432/app"),
        url("postgresql", "desk", "Password", "db/desk"),
        url("postgresql", "desk", "***", "db:5432/desk"),
        url("https", "user", "<password>", "example.com/x"),
        url("mysql", "%s", "%s", "%s/%s"),
        url("amqp", "guest", "%(password)s", "broker:5672"),
        url("redis", "default", "REDACTED", "cache:6379/0"),
        url("redis", "default", "redacted", "cache:6379/0"),
        # An empty user name with a template, a placeholder or a mask.
        url("redis", "", "${REDIS_PASSWORD}", "cache:6379/0"),
        url("mysql", "", "%s", "%s/%s"),
        url("redis", "", "***", "cache:6379/0"),
        # One printf verb and a Windows variable, which the scanner's built-in allowlist drops too.
        url("postgres", "%v", "%v", "%v/%v"),
        url("postgresql", "%DB_USER%", "%DB_PASSWORD%", "db:5432/desk"),
        url("postgresql", "desk", "%Db_Password%", "db/desk"),
        url("mysql", "app", "%x", "db/app"),
    ]


def literal_credential_urls() -> list[str]:
    """URLs that carry a literal password, including shapes that only resemble a placeholder."""
    return [
        url("https", "user", "hunter2", "example.com/x"),
        url("postgresql", "desk", "s3cr3tvalue", "db:5432/desk"),
        url("postgresql", "desk", "passwordABC", "db/desk"),
        url("postgresql", "desk", "redacted1", "db/desk"),
        url("redis", "default", "$tr0ng", "cache:6379"),
        url("https", "{user}", "hunter2", "example.com"),
        # An empty user name, as a password-only connection string writes it.
        url("redis", "", "hunter2", "cache:6379/0"),
        # A percent-encoded literal password: only "%s" and "%(" are printf placeholders.
        url("postgresql", "desk", "%21s3cr3t", "db:5432/desk"),
        url("amqp", "guest", "%40broker", "broker:5672"),
        # Shapes that only resemble one printf verb or one Windows variable.
        url("postgresql", "desk", "%dx", "db/desk"),
        url("postgresql", "desk", "%DB%2", "db/desk"),
        url("postgresql", "desk", "%DB2%", "db/desk"),
    ]


def scanner_gap_urls() -> list[str]:
    """URLs with a literal password in a shape that the scanner's built-in allowlist drops.

    The ledger reports every one of them; the pinned scanner may not, a known
    limitation that .gitleaks.toml and AGENTS.md describe (ADR 0030).
    """
    return [
        url("redis", "default", "$ecretPass", "cache:6379"),
        url("redis", "default", "$REDIS_PASSWORD", "cache:6379"),
        url("redis", "default", "$1", "cache:6379"),
        url("mysql", "app", "%-d", "db/app"),
        url("https", "user", "s", "example.com/x"),
        url("https", "user", "aaaa", "example.com/x"),
        url("https", "user", "trueValue", "example.com/x"),
        url("https", "user", "isfalse", "example.com/x"),
        url("https", "user", "nonull", "example.com/x"),
        url("https", "user", "x" + "abcdefghijklmnopqrstuvwxyz" + "9", "example.com/x"),
    ]


def scanner_gap_paths() -> list[str]:
    """Paths of text files in which the scanner's built-in allowlist drops every finding; the ledger reads them."""
    return [
        "docs/diagram.svg",
        "slides/figure.BMP",
        "docs/notes.doc",
        "package-lock.json",
        "poetry.lock",
        "go.sum",
        "vendor/modules.txt",
        "docs/gitleaks.toml.txt",
    ]
