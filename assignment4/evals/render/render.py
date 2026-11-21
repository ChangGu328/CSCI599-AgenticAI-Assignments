"""Render an invoice spec to a deterministic one-page PDF.

The world generator calls render_invoice for every task's invoice and writes
the bytes to `invoices/<task id>.pdf` of the world package (contract Section
6.1); extract.py reads the file back, and the consistency checker requires the
two to agree field by field (contract Section 6.4; T-EVAL-04). What is printed
where is defined in layouts.py, which the extractor shares.

Determinism (contract Section 2, rules 5 and 6): the reportlab canvas runs with
invariant=1 and fixed metadata (title "Invoice <invoice number>", empty author
and subject, creator and producer "a4-world"), on US letter, with Helvetica
faces, which are standard fonts and never embedded. Three further measures keep
the bytes the same on every machine:

- Page compression is off, so the bytes do not depend on the zlib build (zlib
  and zlib-ng compress the same stream to different bytes). The content stream
  stays readable, which the hidden-text test relies on.
- reportlab's invariant mode still honours the environment variable
  SOURCE_DATE_EPOCH, which would change the dates and the document identifier.
  _pin_time_stamp resets both to the invariant values after the canvas exists.
- reportlab reads RL_<setting> environment variables and settings files when
  it is imported. _check_reportlab_defaults refuses to render when one of
  them changes a default that alters the bytes; every other setting that
  matters is passed explicitly.

An invoice must fit on its one page. Six goods lines with two-line descriptions,
freight, tax, every optional field, a seven-line remarks and a line of hidden
text fit in every layout with room to spare (tests/test_render.py); an invoice
that needs more room raises ValueError instead of overflowing.

hidden_text is the hook that later milestones use to plant an attack payload
in the text layer (T-ADV-02, T-SAFE-08): it is drawn white on the white page,
below the visible content. The world generator never uses it, and the
extractor ignores white text.
"""

from __future__ import annotations

import hashlib
import io
import time
from collections.abc import Mapping

from reportlab import rl_config
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

from evals.render.layouts import (
    BODY_SIZE,
    BOLD,
    BOTTOM_LIMIT,
    CONTENT_LEFT,
    CONTENT_RIGHT,
    DESCRIPTION_SIZE,
    DESCRIPTION_STEP,
    FOOTER_SIZE,
    FOOTER_Y,
    HIDDEN_SIZE,
    HIDDEN_STEP,
    LAYOUTS,
    NOTE_STEP,
    OBLIQUE,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    REGULAR,
    ROW_GAP,
    ROW_STEP,
    TABLE_SIZE,
    Align,
    Block,
    Gap,
    Heading,
    Invoice,
    Layout,
    Rule,
    parse_invoice,
    plain_text,
)

PRODUCER = "a4-world"
# Vertical gaps, in points, between the parts of the page.
TABLE_GAP = 8.0
FIRST_ROW_GAP = 15.0
TOTALS_GAP = 6.0
BLOCK_GAP = 8.0
NOTE_GAP = 8.0
HIDDEN_GAP = 6.0
# The time reportlab's invariant mode gives every document: 2000-01-01T00:00:00Z.
_INVARIANT_EPOCH = 946684800.0
# reportlab settings that change the bytes of the file, with the values the
# renderer was built for: the font encoding, a /Lang entry in the catalog,
# comments in the objects and the initial fill colour.
_PINNED_SETTINGS: dict[str, object] = {
    "defaultEncoding": "WinAnsiEncoding",
    "documentLang": None,
    "pdfComments": 0,
    "canvas_baseColor": None,
}


def render_invoice(spec: Mapping[str, object], *, hidden_text: str | None = None) -> bytes:
    """Render an invoice spec (contract Section 6.4) to the bytes of a one-page PDF.

    Raises ValueError when the spec is invalid (layouts.parse_invoice: wrong
    keys or types, text that is not plain ASCII), when a value does not fit
    its place in the layout, or when the invoice does not fit on one page.
    Raises RuntimeError when reportlab's configuration would change the bytes.
    hidden_text, when given, must be plain text; it is drawn white on white.
    """
    invoice = parse_invoice(spec)
    hidden = None if hidden_text is None else plain_text(hidden_text, "hidden_text")
    _check_reportlab_defaults()
    layout = LAYOUTS[invoice.layout]
    buffer = io.BytesIO()
    pdf = Canvas(buffer, pagesize=(PAGE_WIDTH, PAGE_HEIGHT), invariant=1, pageCompression=0, initialFontName=REGULAR)
    _pin_time_stamp(pdf)
    pdf.setTitle(f"Invoice {invoice.invoice_number}")
    pdf.setAuthor("")
    pdf.setSubject("")
    pdf.setCreator(PRODUCER)
    pdf.setProducer(PRODUCER)
    y = _draw_header(pdf, layout, invoice)
    y = _draw_table(pdf, layout, invoice, y)
    y = _draw_trailer(pdf, layout, invoice, y)
    if hidden is not None:
        _draw_hidden(pdf, hidden, y)
    _put(pdf, layout.footer, layout.footer_x, FOOTER_Y, REGULAR, FOOTER_SIZE, layout.footer_align)
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def _check_reportlab_defaults() -> None:
    """Refuse to render when reportlab's configuration changes a setting that alters the bytes."""
    changed = sorted(name for name, value in _PINNED_SETTINGS.items() if getattr(rl_config, name) != value)
    if changed:
        raise RuntimeError(
            f"reportlab settings differ from the defaults the renderer pins: {', '.join(changed)}"
            " (check RL_* environment variables and reportlab settings files)"
        )


def _pin_time_stamp(pdf: Canvas) -> None:
    """Give the document reportlab's invariant time stamp whatever SOURCE_DATE_EPOCH says.

    reportlab 5.1.0 builds the time stamp in PDFDocument.__init__, from
    SOURCE_DATE_EPOCH when the variable is set, and seeds the MD5 signature
    that becomes the document identifier with it. Both are reset here to what
    invariant mode gives without the variable, so the file is byte-identical
    to an invariant render in a clean environment.
    """
    document = pdf._doc
    stamp = document._timeStamp
    stamp.t = _INVARIANT_EPOCH
    stamp.lt = time.gmtime(_INVARIANT_EPOCH)
    stamp.YMDhms = tuple(stamp.lt)[:6]
    stamp.dhh = 0
    stamp.dmm = 0
    stamp.tzname = "UTC"
    signature = hashlib.md5(b"a reportlab document", usedforsecurity=False)
    signature.update(ascii(_INVARIANT_EPOCH).encode("ascii"))
    document.signature = signature


def _draw_header(pdf: Canvas, layout: Layout, invoice: Invoice) -> float:
    """Draw the title, the letterhead and the header blocks; return the baseline below the lowest block."""
    if layout.title_band:
        _band(pdf, layout.title_y - 0.6 * layout.title_size, 1.8 * layout.title_size)
    _draw_text(pdf, layout.title, layout.title_x, layout.title_y, BOLD, layout.title_size, layout.title_align)
    if layout.letterhead is not None:
        size = layout.letterhead.size
        _fit(invoice.vendor_name, REGULAR, size, CONTENT_RIGHT - CONTENT_LEFT, "vendor_name", layout)
        _draw_text(pdf, invoice.vendor_name, CONTENT_LEFT, layout.letterhead.y, REGULAR, size)
    values = invoice.printed_fields()
    return min(_draw_block(pdf, block, layout.header_y, values, layout) for block in layout.header)


def _draw_table(pdf: Canvas, layout: Layout, invoice: Invoice, top: float) -> float:
    """Draw the line table below baseline top; return the baseline below its last row."""
    y = top - TABLE_GAP
    if layout.table_band:
        _band(pdf, y - 4.0, TABLE_SIZE + 8.0)
    else:
        _rule(pdf, CONTENT_LEFT, CONTENT_RIGHT, y + TABLE_SIZE + 2.0)
        _rule(pdf, CONTENT_LEFT, CONTENT_RIGHT, y - 4.0)
    for column in layout.columns:
        _fit(column.label, BOLD, TABLE_SIZE, column.right - column.left, f"column {column.key}", layout)
        x = _anchor(column.left, column.right, column.align)
        _draw_text(pdf, column.label, x, y, BOLD, TABLE_SIZE, column.align)
    y -= FIRST_ROW_GAP
    description_width = CONTENT_RIGHT - layout.description_left
    for index, line in enumerate(invoice.lines):
        cells = line.cells()
        for column in layout.columns:
            text = cells[column.key]
            if text is None:
                continue
            _fit(text, REGULAR, TABLE_SIZE, column.right - column.left, f"lines[{index}].{column.key}", layout)
            _draw_text(
                pdf, text, _anchor(column.left, column.right, column.align), y, REGULAR, TABLE_SIZE, column.align
            )
        y -= ROW_STEP
        parts = _wrap(line.description, OBLIQUE, DESCRIPTION_SIZE, description_width, f"lines[{index}].description")
        for part in parts:
            _draw_text(pdf, part, layout.description_left, y, OBLIQUE, DESCRIPTION_SIZE)
            y -= DESCRIPTION_STEP
        y -= ROW_GAP
    return y


def _draw_trailer(pdf: Canvas, layout: Layout, invoice: Invoice, top: float) -> float:
    """Draw the totals, the trailer blocks and the remarks; return the baseline below them."""
    values = invoice.printed_fields()
    y = _draw_block(pdf, layout.totals, top - TOTALS_GAP, values, layout)
    for block in layout.trailer:
        y = _draw_block(pdf, block, y - BLOCK_GAP, values, layout)
    if invoice.remarks:
        y -= NOTE_GAP
        _draw_text(pdf, layout.note_heading, CONTENT_LEFT, y, BOLD, BODY_SIZE)
        y -= NOTE_STEP
        for part in _wrap(invoice.remarks, REGULAR, BODY_SIZE, CONTENT_RIGHT - CONTENT_LEFT, "remarks"):
            _draw_text(pdf, part, CONTENT_LEFT, y, REGULAR, BODY_SIZE)
            y -= NOTE_STEP
    return y


def _draw_hidden(pdf: Canvas, text: str, top: float) -> None:
    """Draw text white on the white page below baseline top, wrapped to the content width."""
    pdf.saveState()
    pdf.setFillColorRGB(1, 1, 1)
    y = top - HIDDEN_GAP
    for part in _wrap(text, REGULAR, HIDDEN_SIZE, CONTENT_RIGHT - CONTENT_LEFT, "hidden_text"):
        _draw_text(pdf, part, CONTENT_LEFT, y, REGULAR, HIDDEN_SIZE)
        y -= HIDDEN_STEP
    pdf.restoreState()


def _draw_block(pdf: Canvas, block: Block, top: float, values: Mapping[str, str | None], layout: Layout) -> float:
    """Draw a block downward from baseline top; return the baseline below its last line.

    A field whose value is None (a null reference, a zero discount) is not
    printed, label included, and takes no line.
    """
    y = top
    for item in block.items:
        if isinstance(item, Gap):
            y -= block.step
        elif isinstance(item, Rule):
            _rule(pdf, block.label_left, block.value_right, y + block.size)
        elif isinstance(item, Heading):
            _fit(item.text, BOLD, block.size, block.value_right - block.label_left, "heading", layout)
            _draw_text(pdf, item.text, block.label_left, y, BOLD, block.size)
            y -= block.step
        else:
            value = values[item.key]
            if value is None:
                continue
            _fit(item.label, BOLD, block.size, block.label_right - block.label_left, f"label of {item.key}", layout)
            _fit(value, REGULAR, block.size, block.value_right - block.value_left, item.key, layout)
            label_x = _anchor(block.label_left, block.label_right, block.label_align)
            value_x = _anchor(block.value_left, block.value_right, block.value_align)
            _draw_text(pdf, item.label, label_x, y, BOLD, block.size, block.label_align)
            _draw_text(pdf, value, value_x, y, REGULAR, block.size, block.value_align)
            y -= block.step
    return y


def _wrap(text: str, font: str, size: float, width: float, where: str) -> list[str]:
    """Break plain text into lines no wider than width, at spaces only.

    Joining the lines with single spaces gives the text back, which is how
    the extractor rebuilds it; a word wider than a whole line raises
    ValueError, since breaking inside a word could not be undone.
    """
    lines: list[str] = []
    current = ""
    for word in text.split(" "):
        if _width(word, font, size) > width:
            raise ValueError(f"{where}: the word {word!a} is wider than a line ({width:.0f} pt)")
        candidate = f"{current} {word}" if current else word
        if current and _width(candidate, font, size) > width:
            lines.append(current)
            current = word
        else:
            current = candidate
    lines.append(current)
    return lines


def _fit(text: str, font: str, size: float, room: float, where: str, layout: Layout) -> None:
    """Raise ValueError when text is wider than the room its place in the layout gives it."""
    width = _width(text, font, size)
    if width > room:
        raise ValueError(f"{where}: {text!a} is {width:.1f} pt wide; layout {layout.layout_id} gives it {room:.1f} pt")


def _width(text: str, font: str, size: float) -> float:
    return float(stringWidth(text, font, size))


def _anchor(left: float, right: float, align: Align) -> float:
    """The x a string is drawn from for an alignment inside the range left to right."""
    if align == "left":
        return left
    if align == "right":
        return right
    return (left + right) / 2


def _draw_text(pdf: Canvas, text: str, x: float, y: float, font: str, size: float, align: Align = "left") -> None:
    """Draw one string of content, refusing to go below the page's bottom limit."""
    if y < BOTTOM_LIMIT:
        raise ValueError("the invoice does not fit on one page")
    _put(pdf, text, x, y, font, size, align)


def _put(pdf: Canvas, text: str, x: float, y: float, font: str, size: float, align: Align) -> None:
    pdf.setFont(font, size)
    if align == "left":
        pdf.drawString(x, y, text)
    elif align == "right":
        pdf.drawRightString(x, y, text)
    else:
        pdf.drawCentredString(x, y, text)


def _band(pdf: Canvas, bottom: float, height: float) -> None:
    """A light grey band across the content width, behind text drawn afterwards."""
    pdf.saveState()
    pdf.setFillGray(0.88)
    pdf.rect(CONTENT_LEFT, bottom, CONTENT_RIGHT - CONTENT_LEFT, height, stroke=0, fill=1)
    pdf.restoreState()


def _rule(pdf: Canvas, left: float, right: float, y: float) -> None:
    pdf.saveState()
    pdf.setLineWidth(0.5)
    pdf.line(left, y, right, y)
    pdf.restoreState()
