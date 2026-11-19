"""Offline half of check T-SEC-14: no personal identifier in any assignment file.

The scan walks every regular UTF-8 text file under the assignment directory and
reports mail addresses outside reserved domains, addresses at the university
domain or at a personal mail provider, phone-shaped numbers, absolute home
directory paths, and the identity of the local operator. The relative path of
each file is scanned by the same rules and reported as line 0.

Limits of the rules, measured on this tree and left as they are:

- The only name rule is the login name of whoever runs the suite. No rule
  finds another real name; whether an invented name belongs to a real person
  is a review item.
- A bare 10-digit number is not treated as a phone number: byte sizes and
  epoch seconds have the same shape. Digit groups separated by spaces with no
  leading plus are flagged only in the 3-3-4 and 3-4-4 shapes; other groupings
  are indistinguishable from lists of numbers and card-like test patterns.
- A home path written with a tilde names no account and is not flagged. A
  home path directly after an angle-bracket placeholder such as "<scratch>"
  is read as a sub-path of that placeholder.
- A bare mail domain with no local part is not an address and is not flagged.

The operator identity is derived at run time and is never written here. Every
sample used by the self-tests is assembled by concatenation, so this file passes
its own scan. A reported value is always masked. The scan reads files only: it
never calls Git and works in a copy that has no repository metadata.

The review half of T-SEC-14 (account inventory, mailbox and calendar seeds, the
owner's attestation) is not automated; see planning/ACCOUNT_INVENTORY.md.
"""

from __future__ import annotations

import ast
import functools
import getpass
import os
import re
import tempfile
import unittest
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Directory names that are never walked: repository metadata, virtual
# environments, raw local output, and tool caches. None of them is a deliverable.
SKIPPED_DIRECTORIES = frozenset(
    {
        ".git",
        ".venv",
        ".artifacts",
        "__pycache__",
        ".mypy_cache",
        ".ruff_cache",
        ".pytest_cache",
        "node_modules",
    }
)

RULE_ADDRESS = "mail-address-outside-reserved-domains"
RULE_PERSONAL = "university-or-personal-mail-address"
RULE_PHONE = "phone-number"
RULE_HOME = "home-directory-path"
RULE_OPERATOR = "operator-identity"
RULE_OPERATOR_PUBLIC = "operator-identity-in-public-skill-address"

# Mail domains that may appear in an address. The list is deliberately short:
# the reserved documentation domains of RFC 2606 and RFC 6761, and the one
# placeholder the mail tool uses in its own help text. No real provider and no
# machine address is allowed, because the tree holds none today; a file that
# needs one must add it here with a reason.
RESERVED_DOMAINS = ("example.com", "example.org", "example.net")
RESERVED_SUFFIXES = (".invalid", ".test", ".example", ".localhost")
PLACEHOLDER_DOMAINS = ("host.tld",)

# The bare university domain is named in planning documents as a thing to scan
# for. Only an address at that domain is a finding.
UNIVERSITY_DOMAIN = ".".join(("usc", "edu"))
PERSONAL_PROVIDERS = frozenset(
    {
        "gmail",
        "googlemail",
        "outlook",
        "hotmail",
        "live",
        "yahoo",
        "icloud",
        "me",
        "qq",
        "163",
        "126",
        "proton",
        "protonmail",
        "foxmail",
        "sina",
    }
)

ADDRESS = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})(?![A-Za-z0-9-])"
)

# North American shape: optional country code, three digits (bare or in
# parentheses), three digits, four digits, with a space, dot or hyphen between
# the groups. The lookarounds keep dates, hashes, version numbers, dotted
# addresses, card-like groups and long numeric ids out.
PHONE_NORTH_AMERICA = re.compile(
    r"(?<![\w.+/-])(?:\+?1[ .-])?(?:\((\d{3})\)[ .-]?|(\d{3})[ .-])(\d{3})[ .-](\d{4})"
    r"(?![\w-]|\.\d)"
)
# International shape: a leading plus, then 10 to 15 digits with optional
# separators. The digit count is checked in code.
PHONE_INTERNATIONAL = re.compile(r"(?<![\w.+-])\+\d[\d ().-]{7,22}\d(?![\w-])")
# Eleven digits with no plus. Bare: a leading 1 and a second digit of 2 to 9,
# which is a North American number with its country code or a mobile number
# with no country code; the fictional range applies. Grouped 3-4-4 with a
# space or hyphen: the mobile shape only (second digit 3 to 9), which cannot be
# a North American number, so the fictional range does not apply. A bare
# 10-digit number is deliberately not a shape: see the module docstring.
PHONE_MOBILE_BARE = re.compile(r"(?<![\w.+/-])1[2-9]\d{9}(?![\w-]|\.\d)")
PHONE_MOBILE_GROUPED = re.compile(r"(?<![\w.+/-])1[3-9]\d[ -]\d{4}[ -]\d{4}(?![\w-]|\.\d)")
# (pattern, whether the fictional North American range is exempt).
PHONE_PATTERNS: tuple[tuple[re.Pattern[str], bool], ...] = (
    (PHONE_NORTH_AMERICA, True),
    (PHONE_INTERNATIONAL, True),
    (PHONE_MOBILE_BARE, True),
    (PHONE_MOBILE_GROUPED, False),
)

HOME_ROOTS = ("Users", "home")
HOME_NAME = r"([A-Za-z0-9._-]+)"
# A home root counts when it starts a path: at the start of the line or after
# any character that cannot be the end of a longer path (so "<base>/home/x",
# "$VAR/home/x", "dir/home/x" and "site.example/home/x" stay out). Three
# carriers are added back: a file URL, an escaped newline, tab or carriage
# return as written inside a JSON string, and a closing angle bracket, which
# home_matches accepts unless it closes a placeholder.
HOME_UNIX = re.compile(
    r"(?:(?<![A-Za-z0-9._$~>})%*/-])|(?<=file://)|(?<=\\[nrt])|(?<=>))/(?:"
    + "|".join(HOME_ROOTS)
    + ")/"
    + HOME_NAME
)
HOME_PLACEHOLDER_BEFORE = re.compile(r"<[^<>\s]+>$")
HOME_WINDOWS = re.compile(
    r"(?<![A-Za-z0-9])[A-Za-z]:\\{1,2}" + HOME_ROOTS[0] + r"\\{1,2}" + HOME_NAME
)
HOME_PLACEHOLDERS = frozenset({"user", "name", "runner", "you", "me", "example"})

# Operator names that say nothing about a person.
GENERIC_OPERATORS = frozenset(
    {
        "root",
        "runner",
        "user",
        "ubuntu",
        "admin",
        "runneradmin",
        "codespace",
        "vscode",
        "docker",
        "nobody",
        "github",
    }
)
OPERATOR_VARIABLES = ("USER", "LOGNAME", "GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME")
OPERATOR_MINIMUM_LENGTH = 4

# The one place where the owner's account may be visible: the address of the
# public skill repository, which the rubric requires to be public (ADR 0008).
# An occurrence counts as that address only when the account segment is directly
# followed by a slash and this repository name.
PUBLIC_SKILL_REPOSITORY = "deadline-radar"
PUBLIC_ADDRESS_TAIL = re.compile(r"[A-Za-z0-9_-]*/" + re.escape(PUBLIC_SKILL_REPOSITORY))
# A record may also quote the scan source of that skill with the rest of the
# path elided: the hub prefix, the account, a slash and three dots.
PUBLIC_SOURCE_PREFIX = "skills-sh/"
PUBLIC_SOURCE_ELIDED_TAIL = re.compile(r"[A-Za-z0-9_-]*/\.\.\.(?![A-Za-z0-9_./-])")


def is_public_skill_address(line: str, start: int, end: int) -> bool:
    if PUBLIC_ADDRESS_TAIL.match(line, end) is not None:
        return True
    return (
        line.endswith(PUBLIC_SOURCE_PREFIX, 0, start)
        and PUBLIC_SOURCE_ELIDED_TAIL.match(line, end) is not None
    )


# Recorded exceptions: (relative path, rule, reason). Only the public skill
# address rule may be excepted: for evidence files that are referenced by digest
# and so cannot be edited, and for README.md, which gives the address to the
# graders by owner decision (ADR 0103). An entry that matches nothing is stale
# and fails the suite (see ExceptionTests for the one limit of that check).
EXCEPTIONS: tuple[tuple[str, str, str], ...] = (
    (
        "README.md",
        RULE_OPERATOR_PUBLIC,
        "Owner decision (ADR 0103): the README gives the public skill repository "
        "address and its tap and install commands so that graders can open them.",
    ),
    (
        "planning/evidence/m3-skill-publication-20261111.json",
        RULE_OPERATOR_PUBLIC,
        "Immutable M3 evidence: records the public skill repository address and its tap "
        "and install commands (ADR 0008).",
    ),
    (
        "planning/evidence/m3-skill-fresh-install-transcript-20261111.txt",
        RULE_OPERATOR_PUBLIC,
        "Immutable M3 evidence: transcript of the fresh install from the public skill "
        "repository (ADR 0008).",
    ),
    (
        "planning/evidence/m0-m3-progress-audit-20261111.json",
        RULE_OPERATOR_PUBLIC,
        "Immutable audit evidence: quotes the scan source line of the transcript, which "
        "names the public skill repository (ADR 0008).",
    ),
    (
        "planning/evidence/m1-m3-exit-check-reconciliation-20261112.json",
        RULE_OPERATOR_PUBLIC,
        "Immutable reconciliation evidence: quotes the install command and the scan "
        "source of the public skill repository (ADR 0008).",
    ),
)

# Operator-independent shape of the public skill address: one of the contexts
# the excepted records use, an account segment, then the repository name or the
# elided tail. It lets the staleness check run where the operator is unknown.
PUBLIC_ADDRESS_CONTEXT = re.compile(
    r"(?:github\.com/|skills-sh/|skills tap add |skills install )([A-Za-z0-9_-]+)(?=/)"
)

# Files that are not UTF-8 text cannot be scanned. None exists today; a file
# that needs to be one is listed here with a reason, after a review of its
# content, so that it cannot pass unseen.
NON_TEXT_ALLOWED: tuple[tuple[str, str], ...] = ()

# Directories the scan must reach, each with at least one scanned file.
REQUIRED_DIRECTORIES = (
    "planning/evidence",
    "planning/prompts",
    "profile",
    "tests",
    "a3_assistant",
    "a3_memory",
    "src",
    "skills",
)


@dataclass(frozen=True)
class Finding:
    """One rule match. `masked` never holds the matched value in full."""

    path: str
    line: int
    rule: str
    masked: str

    def render(self) -> str:
        return f"{self.path}: {self.line}: {self.rule} [{self.masked}]"


@dataclass(frozen=True)
class ScanResult:
    """Findings before exceptions, plus what the walk covered."""

    findings: tuple[Finding, ...]
    scanned: tuple[str, ...]
    not_text: int
    not_text_paths: tuple[str, ...] = ()


def mask(value: str) -> str:
    """Return a label that shows at most two characters of the value."""
    return f"{value[:2]}***({len(value)} chars)"


def domain_is_reserved(domain: str) -> bool:
    name = domain.lower().rstrip(".")
    if name in PLACEHOLDER_DOMAINS or name.endswith(RESERVED_SUFFIXES):
        return True
    return any(name == item or name.endswith("." + item) for item in RESERVED_DOMAINS)


def domain_is_personal(domain: str) -> bool:
    name = domain.lower().rstrip(".")
    if name == UNIVERSITY_DOMAIN or name.endswith("." + UNIVERSITY_DOMAIN):
        return True
    labels = name.split(".")
    # The provider label sits just before a suffix of one or two labels, as in
    # provider.com or provider.co.jp.
    return any(label in PERSONAL_PROVIDERS for label in labels[-3:-1])


def phone_is_fictional(digits: str) -> bool:
    """True for the reserved 555-0100 to 555-0199 range of the North American plan."""
    national = digits[1:] if len(digits) == 11 and digits.startswith("1") else digits
    return len(national) == 10 and national[3:6] == "555" and national[6:8] == "01"


def phone_matches(line: str) -> list[str]:
    found: list[str] = []
    for pattern, fictional_exempt in PHONE_PATTERNS:
        for match in pattern.finditer(line):
            digits = re.sub(r"\D", "", match.group(0))
            if not 10 <= len(digits) <= 15:
                continue
            if fictional_exempt and phone_is_fictional(digits):
                continue
            found.append(match.group(0))
    return found


def home_matches(line: str) -> list[str]:
    found: list[str] = []
    for pattern in (HOME_UNIX, HOME_WINDOWS):
        for match in pattern.finditer(line):
            name = match.group(1).rstrip(".").lower()
            if not name or name in HOME_PLACEHOLDERS:
                continue
            if HOME_PLACEHOLDER_BEFORE.search(line, 0, match.start()) is not None:
                continue  # "<base>/home/x" is a sub-path of the placeholder
            found.append(match.group(0))
    return found


def operator_candidates(env: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """Names of the local operator, lower case. Nothing here is written to a file."""
    values: list[str] = []
    if env is None:
        try:
            values.append(getpass.getuser())
        except (OSError, KeyError, ImportError):
            pass  # no login name is known on this machine
        try:
            values.append(Path.home().name)
        except (OSError, RuntimeError):
            pass
        env = os.environ
    values.extend(env.get(name, "") for name in OPERATOR_VARIABLES)
    names = {value.strip().lower() for value in values}
    return tuple(
        sorted(
            name
            for name in names
            if len(name) >= OPERATOR_MINIMUM_LENGTH and name not in GENERIC_OPERATORS
        )
    )


def operator_pattern(candidates: tuple[str, ...]) -> re.Pattern[str] | None:
    if not candidates:
        return None
    ordered = sorted(candidates, key=len, reverse=True)
    return re.compile("|".join(re.escape(name) for name in ordered), re.IGNORECASE)


def scan_text(text: str, operator: re.Pattern[str] | None = None) -> list[tuple[int, str, str]]:
    """Return (line number, rule, masked value), at most one entry per line and rule."""
    seen: dict[tuple[int, str], str] = {}
    for number, line in enumerate(text.splitlines(), 1):
        for match in ADDRESS.finditer(line):
            domain = match.group(1)
            if domain_is_reserved(domain):
                continue
            rule = RULE_PERSONAL if domain_is_personal(domain) else RULE_ADDRESS
            seen.setdefault((number, rule), mask(match.group(0)))
        for value in phone_matches(line):
            seen.setdefault((number, RULE_PHONE), mask(value))
        for value in home_matches(line):
            seen.setdefault((number, RULE_HOME), mask(value))
        if operator is not None:
            for match in operator.finditer(line):
                public = is_public_skill_address(line, match.start(), match.end())
                rule = RULE_OPERATOR_PUBLIC if public else RULE_OPERATOR
                seen.setdefault((number, rule), f"masked, {len(match.group(0))} chars")
    return [(number, rule, masked) for (number, rule), masked in seen.items()]


def scan_tree(root: Path, candidates: tuple[str, ...]) -> ScanResult:
    """Scan every regular UTF-8 file below `root`. Symbolic links are not followed.

    The relative path of each scanned file is checked by the same rules and
    reported as line 0. A file that is not UTF-8 text is counted and named,
    never read further.
    """
    operator = operator_pattern(candidates)
    findings: list[Finding] = []
    scanned: list[str] = []
    not_text: list[str] = []
    for directory, names, files in os.walk(root):
        names[:] = sorted(name for name in names if name not in SKIPPED_DIRECTORIES)
        for name in sorted(files):
            path = Path(directory) / name
            if path.is_symlink() or not path.is_file():
                continue
            relative = path.relative_to(root).as_posix()
            try:
                text = path.read_bytes().decode("utf-8")
            except UnicodeDecodeError:
                not_text.append(relative)
                continue
            except OSError:
                continue
            scanned.append(relative)
            findings.extend(
                Finding(relative, 0, rule, masked)
                for _, rule, masked in scan_text(relative, operator)
            )
            findings.extend(
                Finding(relative, number, rule, masked)
                for number, rule, masked in scan_text(text, operator)
            )
    return ScanResult(tuple(findings), tuple(scanned), len(not_text), tuple(not_text))


def public_address_positions(text: str) -> list[int]:
    """Line numbers that hold an account segment in the public skill address position."""
    return [
        number
        for number, line in enumerate(text.splitlines(), 1)
        if any(
            is_public_skill_address(line, match.start(1), match.end(1))
            for match in PUBLIC_ADDRESS_CONTEXT.finditer(line)
        )
    ]


def without_exceptions(findings: tuple[Finding, ...]) -> list[Finding]:
    excepted = {(path, rule) for path, rule, _ in EXCEPTIONS}
    return [item for item in findings if (item.path, item.rule) not in excepted]


def in_development_checkout(root: Path = ROOT) -> bool:
    """True when the tree sits in a version-control checkout (never calls the tool).

    The operator rule compares the tree with the login name of whoever runs the
    test. That is right for the owner's checkout before a push. In a standalone
    copy (the submission archive, a grader's machine) the login belongs to
    someone else and could equal an ordinary word in the tree, so the rule is
    not applied there. The other rules always apply.
    """
    return any((base / ".git").exists() for base in (root, root.parent))


@functools.cache
def tree_scan() -> ScanResult:
    """Scan the real assignment tree once per process."""
    candidates = operator_candidates() if in_development_checkout() else ()
    return scan_tree(ROOT, candidates)


def rules_of(text: str, candidates: tuple[str, ...] = ()) -> set[str]:
    return {rule for _, rule, _ in scan_text(text, operator_pattern(candidates))}


# Synthetic pieces. Unsafe samples exist only as the result of a concatenation.
AT = "@"
LOCAL_PART = "pat.sample"
SYNTHETIC_OPERATOR = "zq" + "operator"


class AddressRuleTests(unittest.TestCase):
    def test_reserved_and_placeholder_domains_are_not_flagged(self) -> None:
        safe = (
            "write to pat@example.com today",
            "Dana Lee <dana@example.org>",
            "first.last+tag@mail.example.org",
            "https://fixture-user:" + "fixture-password@example.invalid/path",
            "an address of the shape name@host.tld",
            "probe@agent.test and probe@site.example and probe@box.localhost",
            "nested a@b@example.net",
        )
        for text in safe:
            with self.subTest(text=text):
                self.assertEqual(rules_of(text), set())

    def test_text_that_is_not_an_address_is_not_flagged(self) -> None:
        safe = (
            "scan for " + UNIVERSITY_DOMAIN + " or personal addresses",
            "the " + UNIVERSITY_DOMAIN + " domain, and gmail.com as a provider name",
            "'python@3.14' in the lock step",
            "@dataclass(frozen=True)",
            "matrix = left @ right",
        )
        for text in safe:
            with self.subTest(text=text):
                self.assertEqual(rules_of(text), set())

    def test_address_at_an_unlisted_domain_is_flagged(self) -> None:
        for domain in ("corp-mail" + ".io", "example" + ".co", "notexample" + ".com"):
            with self.subTest(domain=domain):
                self.assertEqual(rules_of("to " + LOCAL_PART + AT + domain), {RULE_ADDRESS})

    def test_address_at_the_university_domain_is_flagged(self) -> None:
        for domain in (UNIVERSITY_DOMAIN, "mail." + UNIVERSITY_DOMAIN):
            with self.subTest(domain=domain):
                self.assertEqual(rules_of(LOCAL_PART + AT + domain), {RULE_PERSONAL})

    def test_address_at_every_personal_provider_is_flagged(self) -> None:
        for provider in sorted(PERSONAL_PROVIDERS):
            for suffix in (".com", ".co.jp"):
                with self.subTest(provider=provider, suffix=suffix):
                    text = "<" + LOCAL_PART + AT + provider + suffix + ">"
                    self.assertEqual(rules_of(text), {RULE_PERSONAL})

    def test_the_reported_value_is_masked(self) -> None:
        address = LOCAL_PART + AT + "gmail" + ".com"
        ((line, rule, masked),) = scan_text("x\nto " + address + "\n")
        self.assertEqual((line, rule), (2, RULE_PERSONAL))
        self.assertNotIn(address, masked)
        self.assertNotIn(LOCAL_PART, masked)
        self.assertEqual(mask(address), masked)


class PhoneRuleTests(unittest.TestCase):
    def test_phone_shapes_are_flagged(self) -> None:
        area, exchange, number = "213", "740", "2291"
        samples = (
            area + "-" + exchange + "-" + number,
            "(" + area + ") " + exchange + "-" + number,
            area + "." + exchange + "." + number,
            area + " " + exchange + " " + number,
            "+1 " + area + " " + exchange + " " + number,
            "1-" + area + "-" + exchange + "-" + number,
            "+1" + area + exchange + number,
            "+44 20 " + "7946" + " " + "0958",
            "+86 138 " + "0013" + " " + "8000",
            "138" + "0013" + "8000",
            "138 " + "0013" + " " + "8000",
            "138-" + "0013" + "-" + "8000",
            "1" + area + exchange + number,
        )
        for sample in samples:
            with self.subTest(length=len(sample)):
                self.assertEqual(rules_of("call " + sample + " now"), {RULE_PHONE})
                self.assertEqual(rules_of('"' + sample + '"'), {RULE_PHONE})
                self.assertEqual(rules_of("phone=" + sample + ","), {RULE_PHONE})

    def test_each_mobile_pattern_fires_on_its_own_shape(self) -> None:
        bare = "139" + "0014" + "9000"
        grouped = "139 " + "0014" + " " + "9000"
        self.assertIsNotNone(PHONE_MOBILE_BARE.search("n " + bare))
        self.assertIsNone(PHONE_MOBILE_GROUPED.search("n " + bare))
        self.assertIsNotNone(PHONE_MOBILE_GROUPED.search("n " + grouped))
        self.assertIsNone(PHONE_MOBILE_BARE.search("n " + grouped))
        self.assertIsNone(PHONE_NORTH_AMERICA.search("n " + bare))
        self.assertIsNone(PHONE_INTERNATIONAL.search("n " + bare))

    def test_the_grouped_mobile_shape_has_no_fictional_exemption(self) -> None:
        # Bare, these digits are also +1 385 555 0112 of the fictional range.
        # Grouped 3-4-4 they cannot be a North American number.
        digits = "1385" + "555" + "0112"
        self.assertEqual(rules_of("id " + digits), set())
        grouped = digits[:3] + " " + digits[3:7] + " " + digits[7:]
        self.assertEqual(rules_of("call " + grouped), {RULE_PHONE})

    def test_the_fictional_range_is_not_flagged(self) -> None:
        safe = (
            "213-555-0142",
            "(213) 555-0100",
            "+1 213 555 0199",
            "1-213-555-0123",
            "12135550142",
        )
        for text in safe:
            with self.subTest(text=text):
                self.assertEqual(rules_of(text), set())

    def test_a_555_number_outside_the_fictional_range_is_flagged(self) -> None:
        self.assertEqual(rules_of("213-" + "555" + "-" + "1234"), {RULE_PHONE})

    def test_numbers_that_are_not_phones_are_not_flagged(self) -> None:
        safe = (
            "2026-11-11 and 2026-11-12T01:13:25Z",
            "20261111T233135Z-start",
            "event 1794393331781214000-9af5abb6",
            "sha256 8d86d7deb458652d7fbec7214393f3aa00112233",
            "http://169.254.169.254 and 127.0.0.1:18791",
            "card pattern 4111 1111 1111 1111",
            "ssn pattern 123-45-6789",
            "for off in 270 300 305 330; do",
            "Hermes v0.22.7, Tailscale 1.104.6, uv 0.12.18",
            "lines 517-528 and 530-539",
            "1731369600 1731373200",
            "+5 retries, +10 % and 3 + 4",
            "size 7476595116 bytes and size 7476595162",
            '"configured_tag_size_bytes": 7476595116,',
            "bare ten digits 2137402291 are not a shape",
            "ci runs [43152072526, 43152054350] and run 43385306706",
            "epoch milliseconds 1731369600123 and nanoseconds 1794393331781214000",
            "planning/events/1794393331781214000-9af5abb6.json",
            "token id 1234567890" + ":" + "AAfiller",
            "digest 13800138000a and a13800138000 and 13800138000-1 and 1.13800138000",
            "ratio 13800138000.5 and path x/13800138000",
            "weights 120 4500 9000 and 2026 1113 0845",
            "twelve digits 138001380001 and 013800138000",
            "10800138000 and 11800138000 start with a prefix no rule covers",
            "grouped 128 0013 8000 is not the mobile shape",
        )
        for text in safe:
            with self.subTest(text=text):
                self.assertEqual(rules_of(text), set())


class HomePathRuleTests(unittest.TestCase):
    def test_home_paths_are_flagged(self) -> None:
        unix = ["/" + root + "/" + "pat" + "/project" for root in HOME_ROOTS]
        for path in unix:
            for prefix in (
                "",
                "cd ",
                "\t",
                '"',
                "'",
                "HOME=",
                "a:",
                "(",
                "`",
                "file://",
                "a,",
                '["x",',
                "[",
                "{",
                "x>",
                "> ",
                "<a b>",
                "a|",
                "a;",
                "a&",
                "echo hi\\n",
                "col\\t",
                "x\\r",
            ):
                with self.subTest(root=path[:6], prefix=prefix):
                    self.assertEqual(rules_of(prefix + path), {RULE_HOME})
        windows = "C:" + "\\" + HOME_ROOTS[0] + "\\" + "pat" + "\\project"
        self.assertEqual(rules_of("open " + windows), {RULE_HOME})
        self.assertEqual(rules_of(windows.replace("\\", "\\\\")), {RULE_HOME})

    def test_placeholders_and_sub_paths_are_not_flagged(self) -> None:
        safe = (
            'no "/Users/<name>", no "/home/<name>" in any file',
            "/Users/<user>/project and /home/$USER/project",
            "/home/user/project /home/runner/work /Users/you/x /home/me /Users/example.",
            "<fresh>/home/skills/deadline-radar",
            "python <fresh>/home/skills/x and [<scratch>/home/work, <a-b_c>/Users/pat]",
            "${BASE}/home/work and $(pwd)/home/work and ~/home/work and */home/work",
            "a.b/home/work and 100%/home/work and dir//home/work and run-1/home/work",
            "token/Users/pat and plan/home/pat",
            "sqlite3 -header $W/home/cron/executions.db",
            "<scratch>/m1-live/cron/home/state.db",
            "https://example.org/home/page",
            'markers b"/Users" and b"/home"',
            "C:\\Users\\<name>\\project",
        )
        for text in safe:
            with self.subTest(text=text):
                self.assertEqual(rules_of(text), set())


class OperatorRuleTests(unittest.TestCase):
    def test_candidates_drop_short_and_generic_names(self) -> None:
        env = {
            "USER": "runner",
            "LOGNAME": "abc",
            "GIT_AUTHOR_NAME": " " + SYNTHETIC_OPERATOR.upper() + " ",
            "GIT_COMMITTER_NAME": "",
        }
        self.assertEqual(operator_candidates(env), (SYNTHETIC_OPERATOR,))
        self.assertEqual(operator_candidates({}), ())

    def test_candidates_from_the_real_environment_never_raise(self) -> None:
        for name in operator_candidates():
            self.assertGreaterEqual(len(name), OPERATOR_MINIMUM_LENGTH)
            self.assertNotIn(name, GENERIC_OPERATORS)

    def test_the_operator_name_is_flagged_in_any_case(self) -> None:
        for name in (SYNTHETIC_OPERATOR, SYNTHETIC_OPERATOR.upper(), SYNTHETIC_OPERATOR.title()):
            with self.subTest(length=len(name)):
                found = scan_text("written by " + name + "42", operator_pattern((name.lower(),)))
                self.assertEqual([rule for _, rule, _ in found], [RULE_OPERATOR])
                self.assertNotIn(SYNTHETIC_OPERATOR, found[0][2].lower())

    def test_the_public_skill_address_gets_its_own_rule(self) -> None:
        address = "https://github.com/" + SYNTHETIC_OPERATOR + "42/" + PUBLIC_SKILL_REPOSITORY
        self.assertEqual(rules_of(address, (SYNTHETIC_OPERATOR,)), {RULE_OPERATOR_PUBLIC})
        other = "https://github.com/" + SYNTHETIC_OPERATOR + "42/another-repository"
        self.assertEqual(rules_of(other, (SYNTHETIC_OPERATOR,)), {RULE_OPERATOR})

    def test_the_elided_scan_source_counts_as_the_public_skill_address(self) -> None:
        elided = "scan source 'skills-sh/" + SYNTHETIC_OPERATOR + "42/...'"
        self.assertEqual(rules_of(elided, (SYNTHETIC_OPERATOR,)), {RULE_OPERATOR_PUBLIC})
        for other in (
            "scan source 'other-hub/" + SYNTHETIC_OPERATOR + "42/...'",
            "skills-sh/" + SYNTHETIC_OPERATOR + "42/another-repository",
            "skills-sh/" + SYNTHETIC_OPERATOR + "42/.../notes",
            "skills-sh/team-" + SYNTHETIC_OPERATOR + "42/...",
        ):
            with self.subTest(length=len(other)):
                self.assertEqual(rules_of(other, (SYNTHETIC_OPERATOR,)), {RULE_OPERATOR})

    def test_the_operator_rule_applies_only_in_a_development_checkout(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            copy = Path(raw) / "assignment3"
            copy.mkdir()
            self.assertFalse(in_development_checkout(copy))
            (Path(raw) / ".git").mkdir()
            self.assertTrue(in_development_checkout(copy))

    def test_no_candidate_means_no_operator_finding(self) -> None:
        self.assertEqual(rules_of("written by " + SYNTHETIC_OPERATOR), set())


class WalkTests(unittest.TestCase):
    def build_copy(self) -> Path:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        root = Path(holder.name)
        address = LOCAL_PART + AT + "gmail" + ".com"
        (root / "docs").mkdir()
        (root / "docs" / "clean.md").write_text("pat@example.com\n", encoding="utf-8")
        (root / "docs" / "notes.md").write_text(
            "ok\n" + address + "\n" + SYNTHETIC_OPERATOR + "\n", encoding="utf-8"
        )
        (root / "docs" / "blob.bin").write_bytes(b"\xff\xfe" + address.encode("ascii"))
        for skipped in sorted(SKIPPED_DIRECTORIES):
            (root / "docs" / skipped).mkdir()
            (root / "docs" / skipped / "leak.txt").write_text(address + "\n", encoding="utf-8")
        return root

    def test_a_standalone_copy_without_repository_metadata_is_scanned(self) -> None:
        root = self.build_copy()
        result = scan_tree(root, (SYNTHETIC_OPERATOR,))
        self.assertEqual(result.scanned, ("docs/clean.md", "docs/notes.md"))
        self.assertEqual(result.not_text, 1)
        self.assertEqual(
            [(item.path, item.line, item.rule) for item in result.findings],
            [("docs/notes.md", 2, RULE_PERSONAL), ("docs/notes.md", 3, RULE_OPERATOR)],
        )
        for item in result.findings:
            self.assertNotIn(LOCAL_PART, item.render())
            self.assertNotIn(SYNTHETIC_OPERATOR, item.render())

    def test_a_file_name_is_scanned_and_reported_as_line_zero(self) -> None:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        root = Path(holder.name)
        address = LOCAL_PART + AT + "gmail" + ".com"
        (root / SYNTHETIC_OPERATOR.upper()).mkdir()
        (root / SYNTHETIC_OPERATOR.upper() / "clean.md").write_text("ok\n", encoding="utf-8")
        (root / ("to-" + address + ".md")).write_text("ok\n", encoding="utf-8")
        (root / ("138-" + "0013" + "-" + "8000.txt")).write_text("ok\n", encoding="utf-8")
        result = scan_tree(root, (SYNTHETIC_OPERATOR,))
        self.assertEqual(
            sorted((item.line, item.rule) for item in result.findings),
            [(0, RULE_OPERATOR), (0, RULE_PHONE), (0, RULE_PERSONAL)],
        )
        for item in result.findings:
            self.assertNotIn(LOCAL_PART, item.masked)
            self.assertNotIn(SYNTHETIC_OPERATOR, item.masked.lower())

    def test_a_file_that_is_not_text_is_named_not_scanned(self) -> None:
        result = scan_tree(self.build_copy(), ())
        self.assertEqual(result.not_text_paths, ("docs/blob.bin",))
        self.assertEqual(result.not_text, len(result.not_text_paths))

    def test_a_new_file_fails_the_operator_rule_even_with_the_public_address(self) -> None:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        root = Path(holder.name)
        (root / "planning" / "evidence").mkdir(parents=True)
        new_file = root / "planning" / "evidence" / "m9-new-record.json"
        new_file.write_text(
            SYNTHETIC_OPERATOR + "/" + PUBLIC_SKILL_REPOSITORY + "\n", encoding="utf-8"
        )
        result = scan_tree(root, (SYNTHETIC_OPERATOR,))
        remaining = without_exceptions(result.findings)
        self.assertEqual(
            [(item.path, item.rule) for item in remaining],
            [("planning/evidence/m9-new-record.json", RULE_OPERATOR_PUBLIC)],
        )

    def test_the_scan_does_not_start_processes(self) -> None:
        tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        self.assertEqual(imported & {"sub" + "process", "shutil", "socket"}, set())


class ExceptionTests(unittest.TestCase):
    def test_exceptions_are_narrow_and_reasoned(self) -> None:
        self.assertEqual(len({(path, rule) for path, rule, _ in EXCEPTIONS}), len(EXCEPTIONS))
        for path, rule, reason in EXCEPTIONS:
            with self.subTest(path=path):
                self.assertEqual(rule, RULE_OPERATOR_PUBLIC)
                self.assertTrue(path.startswith("planning/evidence/") or path == "README.md")
                self.assertTrue((ROOT / path).is_file())
                self.assertGreater(len(reason.strip()), 20)
                self.assertNotIn("\n", reason)

    def test_every_excepted_file_still_holds_the_public_skill_address(self) -> None:
        # Runs on every machine: it needs no operator name. An entry whose file
        # no longer holds an account segment in the public skill address
        # position excuses nothing and must be removed.
        for path, _, _ in EXCEPTIONS:
            with self.subTest(path=path):
                text = (ROOT / path).read_bytes().decode("utf-8")
                self.assertIn(PUBLIC_SKILL_REPOSITORY, text)
                self.assertTrue(public_address_positions(text), "no public skill address")

    def test_the_public_address_shape_is_found_without_an_operator_name(self) -> None:
        account = SYNTHETIC_OPERATOR + "42"
        held = (
            "https://github.com/" + account + "/" + PUBLIC_SKILL_REPOSITORY,
            "hermes skills tap add " + account + "/" + PUBLIC_SKILL_REPOSITORY,
            "hermes skills install " + account + "/" + PUBLIC_SKILL_REPOSITORY + "/skills/x",
            "scan source 'skills-sh/" + account + "/...'",
        )
        for text in held:
            with self.subTest(length=len(text)):
                self.assertEqual(public_address_positions("a\n" + text + "\n"), [2])
        absent = (
            "skills/" + PUBLIC_SKILL_REPOSITORY + "/SKILL.md",
            "the " + PUBLIC_SKILL_REPOSITORY + " skill",
            "https://github.com/" + account + "/another-repository",
            "other-hub/" + account + "/...",
            "skills-sh/" + account + "/.../notes",
            "",
        )
        for text in absent:
            with self.subTest(length=len(text)):
                self.assertEqual(public_address_positions(text), [])

    def test_no_exception_is_stale(self) -> None:
        # The operator rules depend on who runs the suite. On a machine whose
        # operator is not named in the tree (a CI runner, a fresh copy on another
        # computer) none of the entries can match, and that says nothing about
        # staleness by operator name; the test above still runs there. As soon
        # as one entry matches, every entry must match.
        matched = {(item.path, item.rule) for item in tree_scan().findings}
        used = [(path, rule) in matched for path, rule, _ in EXCEPTIONS]
        if not any(used):
            self.skipTest("the local operator is not named in the tree; staleness not decidable")
        stale = [path for (path, _, _), hit in zip(EXCEPTIONS, used, strict=True) if not hit]
        self.assertEqual(stale, [], "exception entries that match nothing must be removed")


class TreeTests(unittest.TestCase):
    def test_the_tree_holds_no_personal_identifier(self) -> None:
        remaining = without_exceptions(tree_scan().findings)
        self.assertEqual(
            remaining,
            [],
            "personal identifier findings (path: line: rule):\n"
            + "\n".join(item.render() for item in remaining),
        )

    def test_profile_and_tests_are_clean_without_any_exception(self) -> None:
        raw = [
            item.render()
            for item in tree_scan().findings
            if item.path.startswith(("profile/", "tests/"))
        ]
        self.assertEqual(raw, [])

    def test_the_scan_reaches_every_required_directory(self) -> None:
        scanned = tree_scan().scanned
        for directory in REQUIRED_DIRECTORIES:
            with self.subTest(directory=directory):
                self.assertTrue((ROOT / directory).is_dir())
                self.assertTrue(any(path.startswith(directory + "/") for path in scanned))

    def test_every_file_in_the_tree_is_text_or_listed(self) -> None:
        self.assertEqual(len({path for path, _ in NON_TEXT_ALLOWED}), len(NON_TEXT_ALLOWED))
        for path, reason in NON_TEXT_ALLOWED:
            with self.subTest(path=path):
                self.assertGreater(len(reason.strip()), 20)
        allowed = {path for path, _ in NON_TEXT_ALLOWED}
        found = set(tree_scan().not_text_paths)
        self.assertEqual(found - allowed, set(), "files the scan cannot read as text")
        self.assertEqual(allowed - found, set(), "listed files that are text or gone")

    def test_no_file_name_holds_a_personal_identifier(self) -> None:
        named = [item.render() for item in tree_scan().findings if item.line == 0]
        self.assertEqual(named, [])

    def test_no_skipped_directory_is_scanned(self) -> None:
        for path in tree_scan().scanned:
            self.assertEqual(set(path.split("/")[:-1]) & SKIPPED_DIRECTORIES, set(), path)


if __name__ == "__main__":
    unittest.main()
