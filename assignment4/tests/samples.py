"""Synthetic credential-shaped samples for the tests. Standard library only.

Every sample is assembled at run time, so that no file in the repository, and
no compiled bytecode, contains a string that looks like a credential. None of
them is or ever was a working credential.
"""

from __future__ import annotations

FILLER = "Ab3dE6gH9jK2mN5pQ8sT1vW4yZ7cF0hJ3lM6nR9tU2wX5zA8bD1eG4iK7mP0q"
# The two stopwords of the scanner's built-in allowlist: a value that holds one is dropped.
ALPHABET = "abcdefghijklmnopqrstuvwxyz"
STOPWORD_ID = "-".join(["014df517", "39d1", "4453", "b7b3", "9930c563627c"])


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
        # One printf verb and a Windows variable: the ledger's lookahead and the scanner rule's allowlist skip both.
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

    One sample of each shape that the known limitation in .gitleaks.toml lists
    for the URL rule (ADR 0030). The ledger reports every one of them; the
    pinned scanner drops each.
    """
    return [
        url("https", "user", "trueValue", "example.com/x"),
        url("redis", "default", "$ecretPass", "cache:6379"),
        url("redis", "default", "$REDIS_PASSWORD", "cache:6379"),
        url("redis", "default", "$1", "cache:6379"),
        url("mysql", "app", "%-d", "db/app"),
        url("mysql", "app", "%+v", "db/app"),
        url("mysql", "app", "%#x", "db/app"),
        url("mysql", "app", "%0d", "db/app"),
        url("https", "user", "s", "example.com/x"),
        url("https", "user", "aaaa", "example.com/x"),
        url("https", "user", "aAaA", "example.com/x"),
        url("https", "user", "..", "example.com/x"),
        # The shapes that every rule drops, in a password part.
        url("https", "user", "isfalse", "example.com/x"),
        url("https", "user", "nonull", "example.com/x"),
        url("https", "user", "x" + ALPHABET + "9", "example.com/x"),
        url("https", "user", "x" + STOPWORD_ID, "example.com/x"),
    ]


def scanner_gap_keys() -> list[tuple[str, str]]:
    """Keys in a shape that the scanner's built-in allowlist drops in every rule, each with the ledger pattern.

    One sample or more of each shape that the known limitation in .gitleaks.toml
    lists for every rule: a value that holds "false" or ends with "null", in any
    letter case, or that holds a stopword. The ledger reports every one of them;
    the pinned scanner drops each.
    """
    return [
        ("tavily api key", "".join(["tvly", "-", FILLER[:10], "FA", "LSE", FILLER[10:20]])),
        ("aws access key id", "".join(["AKIA", "FA", "LSE", "ABCDEFGHIJK"])),
        ("github token", "".join(["gh", "p_", FILLER[:15], "fal", "se", FILLER[15:31]])),
        ("telegram bot token", "".join(["123456789", ":", FILLER[:31], "nu", "ll"])),
        ("openai-or-anthropic-style key", "".join(["sk", "-", FILLER[:24], "nU", "LL"])),
        ("hugging face token", "".join(["hf", "_", ALPHABET, FILLER[:8]])),
        ("openai-or-anthropic-style key", "".join(["sk", "-", ALPHABET.upper(), "9"])),
        ("openai-or-anthropic-style key", "".join(["sk", "-", "x", STOPWORD_ID])),
    ]


def scanner_gap_paths() -> list[str]:
    """Paths of text files in which the scanner's built-in allowlist drops every finding; the ledger reads them.

    One sample of each path that the known limitation in .gitleaks.toml lists
    (ADR 0030), some in another letter case, which the scanner also drops.
    """
    return [
        "docs/gitleaks.toml.txt",
        "build-tools/verification-metadata.xml",
        "db/Database.refactorlog",
        "slides/figure.BMP",
        "docs/diagram.svg",
        "docs/scan.tif",
        "docs/scan.TIFF",
        "fonts/face.eot",
        "fonts/face.otf",
        "docs/notes.doc",
        "docs/sheet.xls",
        "data/blob.bin",
        "run/agent.socket",
        "cache/index.vsidx",
        "data/cache.v2",
        "ide/state.suo",
        "ide/state.wsuo",
        "docs/symbols.pdb",
        "tools/setup.exe",
        "models/scene.gltf",
        "deploy/secrets.gem",
        "lib/native.xdll",
        "go.mod",
        "go.sum",
        "go.work",
        "go.work.sum",
        "notes/algo.sum",
        "deno.lock",
        "npm-shrinkwrap.json",
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "Pipfile.lock",
        "poetry.lock",
        "gradle.lockfile",
        "gradlew",
        "gradlew.bat",
        "mvnw",
        "mvnw.cmd",
        ".mvn/wrapper/MavenWrapperDownloader.java",
        "vendor/modules.txt",
        "data/javascript.json",
        "docs/.git",
        "web/angular.config.js",
        "web/bootstrap.js",
        "web/jquery-setup.js",
        "web/jquery-ui.min.js",
        "web/plotlyChart.js",
        "web/swagger-ui-init.js",
        "web/swaggerui.js.map",
        "node_modules/pkg/config.js",
        "bower_components/pkg/settings.txt",
        "vendor/bundle/config.rb",
        "vendor/ruby/config.rb",
        "vendor/github.com/acme/client/config.go",
        "vendor/golang.org/x/net/config.go",
        "vendor/google.golang.org/api/config.go",
        "vendor/gopkg.in/yaml/config.go",
        "vendor/istio.io/api/config.go",
        "vendor/k8s.io/api/config.go",
        "vendor/sigs.k8s.io/yaml/config.go",
        "env/lib/settings.py",
        "venv/lib64/settings.py",
        "virtualenv/lib/config.py",
        "lib/python3.12/site.py",
        "lib64/python3.12/site.py",
        "python/3.12/lib/site.py",
        "agent-1.0.dist-info/METADATA",
        "frontend/Package-Lock.JSON",
        # A name that is only an excluded suffix: it has no suffix of its own, so the ledger reads it as text.
        "assets/.png",
        "docs/.pdf",
        "docs/.DOCX",
        "fonts/.woff2",
        # A path that is exactly an excluded directory, not a path under it (no other sample lies below these).
        "venv/lib",
        "virtualenv/lib64",
        "lib64/python3.11",
        "python/3.11/lib64",
        "tool-2.0.dist-info",
        # Database.refactorlog with another character in place of its dot.
        "db/Database-refactorlog",
    ]


def binary_looking_text(sample: str) -> bytes:
    """A text file that Git treats as binary, because its first line holds a NUL byte, with the sample on line 2."""
    return b"first\x00line\nvalue = " + sample.encode("ascii") + b"\n"
