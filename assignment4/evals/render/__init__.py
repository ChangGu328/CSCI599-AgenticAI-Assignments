"""Invoice files of the evaluation world: rendering and extraction (contract Sections 2 and 6.4; T-EVAL-04).

- layouts.py: the invoice model, the printed formats and the three layouts,
  shared by both sides; standard library only.
- render.py: render_invoice, an invoice spec to a deterministic one-page PDF
  (reportlab).
- extract.py: extract_invoice, the PDF back to the canonical spec, and
  text_layer, the whole text layer (pdfplumber).

The package imports none of them, so importing it needs neither reportlab nor
pdfplumber.
"""
