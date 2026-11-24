"""Read a rendered invoice back from the PDF text layer.

The consistency checker extracts every task's invoice with the extractor
library the desk pins (pdfplumber) and compares the result with the gold
invoice spec field by field: the "extracted invoice text" agreement of
T-EVAL-04 (contract Section 6.4). extract_invoice rebuilds the canonical spec
(layouts.Invoice.to_spec) from the words of the page. It is strict: a file that
does not follow one of the three layouts of layouts.py raises ValueError, so a
damaged or altered file is reported, never half read. A file that pdfplumber
cannot read at all (empty, truncated, not a PDF, a broken page tree) raises
ValueError("not a readable PDF: ...") chained from pdfplumber's or pdfminer's
error, in text_layer as in extract_invoice.

How the page is read. White text is dropped first; it is not part of the
invoice (render_invoice draws its hidden_text white on the white page). The
remaining words are grouped into lines by their top coordinate, and each line
into strings: a new string starts where the font changes or where the gap to
the previous word is wider than half the font size (a space inside a string is
about 0.28 of it, and strings that share a line are at least layouts.MIN_GAP
apart). The last line is the footer, which names the layout. Above the bold
table header, each bold string is a label or a heading and the regular string
after a label is its value; layout A prints the vendor name unlabelled as a
letterhead. In the table, a regular line is a row, whose words go to the column
whose x range holds them, and the oblique lines under it are its description;
a regular line whose words all lie in the delivery-note column, between a
row's first line and its description, is one more delivery-note number of
that row (a row's first line always prints its line number); a line of the
layout's period label in bold and one regular string after the description
is the row's service period. From the first other line with bold text after
the table come the totals, any further labelled values, and the remarks
after its heading.

text_layer returns the whole text layer as pdfplumber extracts it, white text
included: the check that a payload planted with hidden_text is in the file
(SYN 6.5; T-ADV-19 in later milestones).
"""

from __future__ import annotations

import io
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import pdfplumber
from pdfplumber.pdf import PDF

from evals.render.layouts import (
    BOLD,
    LAYOUTS,
    NOTE_COLUMN,
    OBLIQUE,
    PERIOD_KEY,
    REGULAR,
    Layout,
    PrintedRow,
    invoice_from_printed,
)

_FONTS = frozenset({REGULAR, BOLD, OBLIQUE})
# Words whose tops differ by no more than this share a line; rendered lines
# are at least 9.5 points apart.
_LINE_TOLERANCE = 1.0
# Rounding allowance when a word's left edge is compared with a column range.
_COLUMN_SLACK = 0.01


@dataclass(frozen=True)
class _Word:
    text: str
    x0: float
    x1: float
    top: float
    font: str
    size: float


@dataclass(frozen=True)
class _String:
    """The words of one drawn string: one font, no gap wider than half the font size."""

    text: str
    font: str


def text_layer(pdf: bytes) -> str:
    """The text layer of every page, white text included, pages separated by a line break.

    Raises ValueError("not a readable PDF: ...") when pdfplumber cannot read the file.
    """
    return "\n".join(_read(pdf, _page_texts))


def extract_invoice(pdf: bytes) -> dict[str, object]:
    """Rebuild the canonical invoice spec of a file written by render_invoice; raise ValueError otherwise.

    The message starts with "not a readable PDF: " when pdfplumber cannot read
    the file at all; otherwise it names what does not match the layouts.
    """
    lines = _visible_lines(pdf)
    if not lines:
        raise ValueError("the page has no visible text")
    layout = _layout(lines[-1])
    body = lines[:-1]
    header_end = _table_header(body, layout)
    trailer_start = next(
        (
            index
            for index in range(header_end + 1, len(body))
            if any(word.font == BOLD for word in body[index]) and _period(body[index], layout) is None
        ),
        len(body),
    )
    fields: dict[str, str] = {}
    _read_labelled(body[:header_end], layout, fields, letterhead=layout.letterhead is not None, note=False)
    rows = _read_rows(body[header_end + 1 : trailer_start], layout)
    remarks = _read_labelled(body[trailer_start:], layout, fields, letterhead=False, note=True)
    return invoice_from_printed(fields, rows, remarks, layout.layout_id).to_spec()


def _read[T](pdf: bytes, reader: Callable[[PDF], T]) -> T:
    """Open pdf with pdfplumber and return reader(document); raise ValueError when the file cannot be read.

    A reader only calls pdfplumber (and _is_visible, which cannot fail), so
    whatever is raised from opening to closing is a failure of pdfplumber or
    pdfminer to read the file. pdfplumber wraps most of pdfminer's errors in
    PdfminerException, but not all of them: a page whose MediaBox is missing
    or too short fails in pdfplumber's Page with a TypeError or an IndexError,
    and pdfplumber's close() reads the page tree again. So every exception is
    translated, chained from the original; the callers' own checks run on the
    reader's result, outside this function.
    """
    stream = io.BytesIO(pdf)
    try:
        with pdfplumber.open(stream) as document:
            return reader(document)
    except Exception as error:
        raise ValueError(f"not a readable PDF: {error!a}") from error


def _page_texts(document: PDF) -> list[str]:
    """pdfplumber's text of each page, white text included."""
    return [page.extract_text() for page in document.pages]


def _single_page_words(document: PDF) -> tuple[int, list[dict[str, Any]]]:
    """The page count and, when there is one page, pdfplumber's words of it, white characters left out.

    Each word comes with its font name and size; a file of several pages is
    not read further.
    """
    pages = document.pages
    if len(pages) != 1:
        return len(pages), []
    page = pages[0].filter(_is_visible)
    return 1, page.extract_words(keep_blank_chars=False, use_text_flow=False, extra_attrs=["fontname", "size"])


def _visible_lines(pdf: bytes) -> list[list[_Word]]:
    """The words of the single page that are not white, as lines from the top, each sorted left to right."""
    page_count, raw_words = _read(pdf, _single_page_words)
    if page_count != 1:
        raise ValueError(f"expected one page, found {page_count}")
    words = sorted((_word(item) for item in raw_words), key=lambda word: (word.top, word.x0))
    lines: list[list[_Word]] = []
    for word in words:
        if lines and word.top - lines[-1][0].top <= _LINE_TOLERANCE:
            lines[-1].append(word)
        else:
            lines.append([word])
    return [sorted(line, key=lambda word: word.x0) for line in lines]


def _is_visible(obj: dict[str, Any]) -> bool:
    """False for a character filled white (grey 1 or RGB 1 1 1); True for everything else."""
    if obj.get("object_type") != "char":
        return True
    color = obj.get("non_stroking_color")
    is_white = isinstance(color, tuple) and len(color) in (1, 3) and all(component == 1 for component in color)
    return not is_white


def _word(item: dict[str, Any]) -> _Word:
    font = str(item["fontname"])
    if font not in _FONTS:
        raise ValueError(f"unexpected font {font!a}")
    return _Word(
        text=str(item["text"]),
        x0=float(item["x0"]),
        x1=float(item["x1"]),
        top=float(item["top"]),
        font=font,
        size=float(item["size"]),
    )


def _strings(line: Sequence[_Word]) -> list[_String]:
    strings: list[_String] = []
    current: list[_Word] = []
    for word in line:
        if current and (word.font != current[-1].font or word.x0 - current[-1].x1 > 0.5 * word.size):
            strings.append(_String(" ".join(part.text for part in current), current[0].font))
            current = []
        current.append(word)
    if current:
        strings.append(_String(" ".join(part.text for part in current), current[0].font))
    return strings


def _layout(footer: Sequence[_Word]) -> Layout:
    text = " ".join(word.text for word in footer)
    for layout in LAYOUTS.values():
        if text == layout.footer and all(word.font == REGULAR for word in footer):
            return layout
    raise ValueError(f"the last line {text!a} names no invoice layout")


def _table_header(body: Sequence[Sequence[_Word]], layout: Layout) -> int:
    """The index of the line that holds the table's column labels."""
    labels = [column.label for column in layout.columns]
    for index, line in enumerate(body):
        strings = _strings(line)
        if [string.text for string in strings] == labels and all(string.font == BOLD for string in strings):
            return index
    raise ValueError(f"no line table header of layout {layout.layout_id}")


def _read_labelled(
    lines: Sequence[Sequence[_Word]], layout: Layout, fields: dict[str, str], *, letterhead: bool, note: bool
) -> str:
    """Store the labelled values of lines in fields; return the remarks, or '' when there is none.

    letterhead allows one regular string without a label, the vendor name of a
    layout that prints it as a letterhead. note allows the remarks heading,
    alone on its line; every line after it is note text.
    """
    labels = layout.labels()
    headings = layout.headings()
    note_lines: list[str] | None = None
    for line in lines:
        strings = _strings(line)
        if note_lines is not None:
            if any(word.font != REGULAR for word in line):
                raise ValueError("a remarks line holds text that is not regular type")
            note_lines.append(" ".join(word.text for word in line))
            continue
        if note and len(strings) == 1 and strings[0].font == BOLD and strings[0].text == layout.note_heading:
            note_lines = []
            continue
        index = 0
        while index < len(strings):
            current = strings[index]
            if current.font == BOLD and current.text in labels:
                if index + 1 == len(strings) or strings[index + 1].font != REGULAR:
                    raise ValueError(f"the label {current.text!a} has no value")
                _store(fields, labels[current.text], strings[index + 1].text)
                index += 2
            elif current.font == BOLD and current.text in headings:
                index += 1
            elif current.font == REGULAR and letterhead and "vendor_name" not in fields:
                fields["vendor_name"] = current.text
                index += 1
            else:
                raise ValueError(f"unexpected text {current.text!a} in layout {layout.layout_id}")
    if note_lines == []:
        raise ValueError("a remarks heading without remarks")
    return "" if note_lines is None else " ".join(note_lines)


def _store(fields: dict[str, str], key: str, value: str) -> None:
    if key in fields:
        raise ValueError(f"{key} is printed twice")
    fields[key] = value


def _period(line: Sequence[_Word], layout: Layout) -> str | None:
    """The printed service period when line is a row's period line (the period label, then one value), else None."""
    strings = _strings(line)
    if len(strings) == 2 and strings[0].font == BOLD and strings[0].text == layout.period_label:
        return strings[1].text if strings[1].font == REGULAR else None
    return None


def _read_rows(lines: Sequence[Sequence[_Word]], layout: Layout) -> list[PrintedRow]:
    """Each table row as printed: its first line's cells, its continued delivery notes and its description.

    A row's first line prints its line number. A regular line whose text lies
    in the delivery-note column alone, before the row's description, is one
    more delivery-note number of the row (layouts.InvoiceLine.continued_notes).
    The service period, under PERIOD_KEY of the cells, is the row's last line:
    it follows the description, and a row prints at most one.
    """
    rows: list[tuple[dict[str, str], list[str], list[str]]] = []
    for line in lines:
        fonts = {word.font for word in line}
        period = _period(line, layout)
        if period is not None:
            if not rows or not rows[-1][2]:
                raise ValueError("a service period before the description of its table row")
            if PERIOD_KEY in rows[-1][0]:
                raise ValueError(f"table row {rows[-1][0].get('line_no')!a} prints two service periods")
            rows[-1][0][PERIOD_KEY] = period
        elif fonts == {OBLIQUE}:
            if not rows:
                raise ValueError("a line description before the first table row")
            if PERIOD_KEY in rows[-1][0]:
                raise ValueError(f"table row {rows[-1][0].get('line_no')!a} continues after its service period")
            rows[-1][2].append(" ".join(word.text for word in line))
        elif fonts == {REGULAR}:
            cells = _cells(line, layout)
            if set(cells) == {NOTE_COLUMN}:
                if not rows or rows[-1][2]:
                    raise ValueError(f"a delivery note {cells[NOTE_COLUMN]!a} outside the first lines of a table row")
                rows[-1][1].append(cells[NOTE_COLUMN])
            else:
                rows.append((cells, [], []))
        else:
            raise ValueError("a table line mixes regular and oblique type")
    result: list[PrintedRow] = []
    for cells, notes, description in rows:
        if not description:
            raise ValueError(f"table row {cells.get('line_no')!a} has no description")
        result.append(PrintedRow(cells, tuple(notes), " ".join(description)))
    return result


def _cells(line: Sequence[_Word], layout: Layout) -> dict[str, str]:
    texts: dict[str, list[str]] = {}
    for word in line:
        column = next(
            (
                column
                for column in layout.columns
                if column.left - _COLUMN_SLACK <= word.x0 <= column.right + _COLUMN_SLACK
            ),
            None,
        )
        if column is None:
            raise ValueError(f"table text {word.text!a} lies outside every column of layout {layout.layout_id}")
        texts.setdefault(column.key, []).append(word.text)
    return {key: " ".join(parts) for key, parts in texts.items()}
