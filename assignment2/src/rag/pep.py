"""Parse one PEP source file into header metadata, sections, and a license class.

A PEP file starts with RFC 822 style header fields (PEP, Title, Author, ...),
then a blank line, then reStructuredText. Sections are found from RST heading
adornments; the heading level follows the order in which adornment styles first
appear, as in docutils.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from email.parser import HeaderParser

from src.rag.parameters import PEP_URL_TEMPLATE

# RST section adornment: one punctuation character repeated, nothing else.
_ADORNMENT = re.compile(r"^([=\-~^\"'*+#:._`<>!$%&,;?@\\/|])\1{2,}\s*$")
_COMMENT_START = re.compile(r"^\.\.(?:\s|$)")
_EXPLICIT_MARKUP = re.compile(r"^\.\.\s+(?:\[|_|\||[\w:-]+::)")
_NO_CONTENT_DIRECTIVE = re.compile(r"^\.\.\s+(?:contents|highlight|sectnum)::")
_EMAIL = re.compile(r"<[^>]*>")
_NUMBER = re.compile(r"\d+")

LICENSE_PUBLIC_DOMAIN = "public-domain"
LICENSE_PUBLIC_DOMAIN_OR_CC0 = "public-domain-or-cc0"
LICENSE_CC0 = "cc0"
LICENSE_OTHER = "other"
LICENSE_MISSING = "missing"
ADMITTED_LICENSES = frozenset({LICENSE_PUBLIC_DOMAIN, LICENSE_PUBLIC_DOMAIN_OR_CC0, LICENSE_CC0})
# Wording that restricts reuse or names another license. Any of these makes the
# statement "other", even when "public domain" also appears.
_RESTRICTIVE = (
    "open publication license",
    "copyright (c)",
    "all rights reserved",
    "property of",
    "distributed only subject",
    "creative commons attribution",
)


class PepParseError(ValueError):
    """The file is not a well-formed PEP."""


@dataclass(frozen=True)
class PepHeader:
    number: int
    title: str
    authors: tuple[str, ...]
    status: str
    type: str
    created: str
    created_iso: str | None
    topics: tuple[str, ...] = ()
    python_versions: tuple[str, ...] = ()
    requires: tuple[int, ...] = ()
    replaces: tuple[int, ...] = ()
    superseded_by: tuple[int, ...] = ()
    discussions_to: str | None = None
    resolution: str | None = None
    sponsor: str | None = None
    delegate: str | None = None

    @property
    def url(self) -> str:
        return PEP_URL_TEMPLATE.format(number=self.number)


@dataclass(frozen=True)
class Section:
    """A heading and the text up to the next heading of any level.

    `index` is 0 for text before the first heading, then 1, 2, ... in document
    order, so section numbers are stable for a given source file.
    """

    index: int
    heading: str
    path: tuple[str, ...]
    level: int
    text: str


@dataclass(frozen=True)
class PepDocument:
    header: PepHeader
    sections: tuple[Section, ...]
    license_class: str
    license_statement: str = field(repr=False)

    @property
    def admitted(self) -> bool:
        return self.license_class in ADMITTED_LICENSES


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    text = " ".join(value.split())
    return text or None


def _split_list(value: str | None) -> tuple[str, ...]:
    text = _clean(value)
    if not text:
        return ()
    return tuple(item.strip() for item in text.split(",") if item.strip())


def _numbers(value: str | None) -> tuple[int, ...]:
    return tuple(int(item) for item in _NUMBER.findall(value or ""))


def parse_authors(value: str | None) -> tuple[str, ...]:
    """Return author names only. E-mail addresses are dropped on purpose."""
    text = _clean(value) or ""
    names = []
    for part in _EMAIL.sub("", text).split(","):
        name = part.strip()
        # Old style "address (Name)" keeps only the name in parentheses.
        legacy = re.fullmatch(r"\S+@\S+\s*\((.+)\)", name)
        if legacy:
            name = legacy.group(1).strip()
        if name and "@" not in name:
            names.append(name)
    return tuple(names)


def _iso_date(value: str) -> str | None:
    for fmt in ("%d-%b-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def parse_header(header_text: str) -> PepHeader:
    fields = HeaderParser().parsestr(header_text)
    required = {name: _clean(fields.get(name)) for name in ("PEP", "Title", "Status", "Type")}
    missing = [name for name, value in required.items() if not value]
    if missing or not _clean(fields.get("Author")) or not _clean(fields.get("Created")):
        raise PepParseError(f"Missing required PEP header fields: {missing or 'Author/Created'}")
    number_text = required["PEP"] or ""
    if not number_text.isdigit():
        raise PepParseError("The PEP header field is not a number.")
    created = _clean(fields.get("Created")) or ""
    delegate = _clean(fields.get("PEP-Delegate")) or _clean(fields.get("BDFL-Delegate"))
    return PepHeader(
        number=int(number_text),
        title=required["Title"] or "",
        authors=parse_authors(fields.get("Author")),
        status=required["Status"] or "",
        type=required["Type"] or "",
        created=created,
        created_iso=_iso_date(created),
        topics=_split_list(fields.get("Topic")),
        python_versions=_split_list(fields.get("Python-Version")),
        requires=_numbers(fields.get("Requires")),
        replaces=_numbers(fields.get("Replaces")),
        superseded_by=_numbers(fields.get("Superseded-By")),
        discussions_to=_clean(fields.get("Discussions-To")),
        resolution=_clean(fields.get("Resolution")),
        sponsor=_clean(parse_authors_text(fields.get("Sponsor"))),
        delegate=_clean(parse_authors_text(delegate)),
    )


def parse_authors_text(value: str | None) -> str | None:
    names = parse_authors(value)
    return ", ".join(names) if names else None


def strip_comments(lines: list[str]) -> list[str]:
    """Drop RST comments (for example Emacs "Local Variables" blocks) and
    directives that carry no content, such as `.. contents::`."""
    kept: list[str] = []
    skipping = False
    for line in lines:
        if skipping:
            if not line.strip() or line[0].isspace():
                continue
            skipping = False
        if _NO_CONTENT_DIRECTIVE.match(line) or (
            _COMMENT_START.match(line) and not _EXPLICIT_MARKUP.match(line)
        ):
            skipping = True
            continue
        kept.append(line)
    return kept


def _heading_at(lines: list[str], i: int) -> tuple[str, str, int] | None:
    """Return (title, style, lines consumed) when a heading starts at line i."""
    line = lines[i]
    if _ADORNMENT.match(line) and i + 2 < len(lines):
        title, under = lines[i + 1], lines[i + 2]
        if (
            title.strip()
            and not _ADORNMENT.match(title)
            and under.rstrip() == line.rstrip()
            and len(line.rstrip()) >= len(title.strip())
        ):
            return title.strip(), "over" + line[0], 3
    if i + 1 < len(lines):
        under = lines[i + 1]
        if (
            line.strip()
            and not line[0].isspace()
            and not _ADORNMENT.match(line)
            and _ADORNMENT.match(under)
            and len(under.rstrip()) >= len(line.rstrip())
        ):
            return line.strip(), under[0], 2
    return None


def split_sections(body: str) -> tuple[Section, ...]:
    lines = strip_comments(body.split("\n"))
    styles: list[str] = []
    sections: list[Section] = []
    path: list[str] = []
    current_heading, current_level = "", 0
    buffer: list[str] = []
    i = 0

    def close() -> None:
        sections.append(
            Section(
                index=len(sections),
                heading=current_heading,
                path=tuple(path),
                level=current_level,
                text="\n".join(buffer).strip("\n"),
            )
        )

    while i < len(lines):
        found = _heading_at(lines, i)
        if found is None:
            buffer.append(lines[i])
            i += 1
            continue
        close()
        title, style, consumed = found
        if style not in styles:
            styles.append(style)
        level = styles.index(style) + 1
        del path[level - 1 :]
        path.extend([""] * (level - 1 - len(path)))
        path.append(title)
        current_heading, current_level, buffer = title, level, []
        i += consumed
    close()
    return tuple(sections)


def classify_license(statement: str) -> str:
    text = " ".join(statement.lower().split())
    if not text:
        return LICENSE_MISSING
    if any(marker in text for marker in _RESTRICTIVE):
        return LICENSE_OTHER
    public_domain = "public domain" in text
    cc0 = "cc0" in text
    if public_domain and cc0:
        return LICENSE_PUBLIC_DOMAIN_OR_CC0
    if public_domain:
        return LICENSE_PUBLIC_DOMAIN
    if cc0:
        return LICENSE_CC0
    return LICENSE_OTHER


def parse_pep(text: str) -> PepDocument:
    """Parse a PEP file. Raises PepParseError for a malformed header."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    header_text, separator, body = normalized.partition("\n\n")
    if not separator or not header_text.startswith("PEP:"):
        raise PepParseError("A PEP file must start with header fields and a blank line.")
    header = parse_header(header_text + "\n")
    sections = split_sections(body)
    statements = [s.text for s in sections if s.heading.strip().lower() == "copyright"]
    statement = "\n".join(statements).strip()
    return PepDocument(
        header=header,
        sections=sections,
        license_class=classify_license(statement),
        license_statement=statement,
    )
