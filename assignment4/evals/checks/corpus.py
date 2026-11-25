"""Read the facts that gold rests on from the corpus text (SPEC version 4: 3.4, 3.4.2, 3.4.3, 4.6, H2).

Contract terms of the five contract-language classes live only in the text
of schema kb (contract Section 3; SPEC H2), so the checker reads them as a
reader of the documents would, from kb.sections, never from the generator's
parameters. A section body is cut into lines (a table row or a "Row N:"
paragraph is one line) and lines into clauses at semicolons and sentence
ends. A line or a clause is about an item when it names the item's number or
the vendor's part number for it as a whole token.

Facts and the phrasings that state them:

- Item tokens: an item's number, the vendor's part number for it, and every
  line reference that a clause of the vendor's documents defines for it
  ("line <code>" in a clause that names exactly that item): a multi-hop
  schedule identifies its lines only through the references that the
  pointing clause defines (SPEC 4.6).
- Row numbers: a schedule's rows are numbered ("Row 3: ..." in prose, the
  Row column of a table, "Volume pricing (row 10)" in a heading). A section
  that says its rows carry the row numbers of a schedule ("The numbers below
  are the row numbers of Schedule C", "Each row keeps its number", "under its
  row number in Schedule C", "under their row numbers there") and names
  exactly one schedule identifies the item of each "Row N:" line that names
  no item by the item of row N of that schedule. A schedule ("Schedule C") is
  the family of the vendor's schedules whose label is that name or begins
  with it ("Schedule C rev 1").
- Flat price: a line about exactly one item with exactly one amount of money
  (a number with two decimals, optionally with USD or $) and no quantity
  band. The unit is the unit code that follows the amount, "per <CODE>" or
  "per <word> (<CODE>)" (for example "per unit (EA)", "per month (MO)"),
  or, in a table whose header names a "Unit" column, that column's cell. A
  unit stated only as a word, as in "per kilogram", is not read as a code.
  A line that names no item of the document's vendor but the item number of
  exactly one item of the world (erp.items, as a whole token) is a flat price
  of that item, whatever vendor sells it (ruling D76 (i): a stage I proposal
  prices the Buyer's items of other vendors), and a pack its line states is
  that item's.
- Tier table: a section about exactly one item with two or more quantity
  bands, "From <n> to <m> <CODE>: USD <price> per <CODE>" and the open band
  "From <n> <CODE>: ..." (the quantities may be written in words with the
  digits in parentheses, "from one (1) to four hundred forty-three (443)
  EA"), or the older "<n> to <m> units" and "<n> units or more". Period:
  "calendar quarter", "calendar year" or "contract year". Counting rule:
  received quantities ("received", "receipt") or invoiced quantities
  ("invoiced", "billed"); whether the line's own purchase-order line is
  left out ("other purchase-order lines") and up to which date the count
  runs ("up to and including the invoice date", "before the invoice
  date"). Pricing rule: incremental ("priced in parts", "each unit is
  priced at the tier in which its count falls", "incremental") or all
  units ("every unit ... at the tier that the counted quantity of the line
  reaches", "all units"). The counted scope (contract 11.6, D46) follows
  "the quantity of": "item <item number>" and "line <X-k>" count that item
  (a line through the definition of its reference), "the Products of the
  product group <group>" counts every item of that product group, and the
  older "the covered Products" counts the table's own item in a world
  before generator 0.4.0 and names nothing in a later one (contract 11.7,
  D58); a scope the reader cannot resolve to an item or a product group of
  the world is kept as written and reported by the evaluator. Under the
  invoiced counting rule, "net of the quantities returned in that <period>
  before the invoice date against the purchase-order lines that those
  invoices bill for <ref>" (contract 11.7, D60) states that the returns of
  the ledger are netted; "net of the
  quantities that the Supplier's credit memos for returns credit" (a
  clause that names a credit memo and returns, contract 11.6, D46) states
  that credited returns are netted, read only in a world before generator
  0.4.0; an invoiced wording that states neither nets nothing.
- Payment terms (SPEC 6.7, 3.4.3 Dates): a clause that grants a deduction
  ("discount" or "deduct") with a percentage ("<r>%", "<r> percent", or the
  rate in words with its digits in parentheses, "one and one half percent
  (1.5%)" or "two (2) percent") and a window "within <n> days" (or "within
  fifteen (15) days"). Every wording of the corpus is read: "The Buyer may deduct a
  discount of 2% of ... when it pays within 10 days of ...", "If the Buyer
  pays within ten (10) days of ..., it may deduct two percent (2%) of ...",
  and "2/10 net 30 means that the Buyer may deduct 2% of ... if it pays
  within 10 days of ...". The basis is the date that follows the window:
  "of the date the Buyer receives the invoice" (any form of receive or
  receipt) is the invoice received date, "of the invoice date" the invoice
  date. The base is the object of the rate: "of the invoice total" is the
  total, "of the merchandise value of the invoice" or the goods lines is
  goods only; where the clause names neither, a section that says the
  discount excludes freight or tax or applies to goods only gives goods
  only, and one that names the invoice total gives the total. A basis or a
  base the text does not state is left unknown and reported. "net <n>", "<n>
  days net", "within <n> days" or "(<n>) days after" in a clause without a
  rate gives the net term. "No early-payment discount applies" and "without
  any discount" state none.
- Freight and tax terms (SPEC 3.4.1 code 9, 3.4.3 Freight and tax), one rule
  per section and charge. A clause is about freight when, outside its
  parenthesised asides, it names freight, carriage or shipping, and about
  tax when it names a tax and no freight; a clause about a discount or a
  deduction is a payment term. A clause that names an item (a token of the
  vendor's items, or an item number of the world whatever vendor sells it)
  and every clause of a "Row N:" line whose item the row family gives is
  about that item and states no charge rule (ruling D76 (i)). A clause that
  only says which section governs a charge ("governed by Section 6", "This
  Section 6 as amended governs every freight charge") states no rule. The rules SPEC defines are
  read: "billable" (the charge may be invoiced or billed), "not billable"
  (prices include it, it is included in the prices, it may not be invoiced,
  an exemption, tax does not apply), and, for freight only, "billable below"
  an order value that the clause states ("billable only when the purchase
  order's merchandise value ... is below USD X", "may be invoiced only for a
  purchase order whose merchandise value ... is less than ... (USD X)", and
  the other side, "for a purchase order of USD X or more, freight ... may not
  be invoiced"); the conditional rule absorbs the clauses that state its
  other side ("at or above that value ... free of freight charges"). Any
  other clause about a charge that names billing, invoicing, inclusion,
  exemption or a cost is a rule SPEC does not define, a cap such as
  "billable ... up to USD X per invoice" or "freight of at most USD X on any
  one invoice" included: it is read as "unclassified", with its text, and
  the evaluator reports it when it governs a charge that a case bills,
  never treating it as billable or not billable. In a world of generator
  0.4.0 or later (contract 11.7, D50) the billable rule is read only from
  the four forms, exactly: "Freight is billable as a separate invoice
  line.", "The Supplier may invoice freight as a separate line.", "Sales
  tax is billable as a separate invoice line." and "The Supplier may
  invoice sales tax on the Products as a separate line." (is_billable_form);
  any other clause the reader would take as billable, and any clause about
  a charge that needs a fact the world does not hold (a law, a cost, a
  market, prevailing, reasonable or customary charges, an applicable or
  current rate, a rate it names without stating it, and ruling D79's
  index, publication, adjustment, escalation, surcharge and exchange-rate
  wording), is unclassified (charge_form_problem). The old billable forms
  ("at cost", "the cost of freight", "the rate required by law", "the rate
  the law requires") are read as billable only in older worlds.
- Outside facts and boilerplate (ruling D79; context._corpus_forms judges
  them): OUTSIDE_FACT_PHRASES outside the names of the world
  (outside_fact_phrase, normal_clause); a recognised term of a governing
  price or terms section (states_recognised_term,
  Corpus.price_or_terms_section); the known boilerplate sentences of the
  corpus (KNOWN_BOILERPLATE, known_boilerplate); and the receipts phrases
  that D52 (ii) retired (RETIRED_POLICY_PHRASES).
- Unit conversion: "one <CODE> holds (contains, equals, is) <n> <CODE>",
  with the unit or the number in words before a parenthesised code or digits
  ("One case (CS) holds six (6) units (EA)"), "supplied in <units> (<CODE>)
  of <n> <CODE>", or "<n> <CODE> per <CODE>", for the item that its line
  names, or for an item family the clause names as a whole word (a family
  covers the items that a clause of the same document names together with
  the family name). factor_statements reads the same phrasings in any text
  (an invoice's printed text, SPEC 3.4.2), between two unit codes of the
  world only, so that "USD per EA" or a part number is never a factor.
- Stated effective date (D37): the date an amendment states for a section,
  "With effect from <date>" in that section, else the document's own
  "Effective date: <date>", "takes effect on <date>" or "with effect from
  <date>"; a date is written 2026-04-11 or 11 April 2026.
- Replacement (SPEC 3.1, 3.4.3 Replaced sections and lines, P50): a clause
  of an amendment with "replace" that names what it replaces: a schedule
  ("Schedule C", the family of that name), the agreement ("Section 6 of the
  Agreement": the master agreement that the amendment amends, by its document
  number in the amendment's text, else the vendor's one registered master
  agreement), or another document by its label or document number; and
  either section numbers ("section 4.2"), every row ("every row of Schedule
  C is replaced", "replaced in full", "including every earlier change"), the
  lines of the same items ("the lines below replace the lines of the same
  items in Schedule B": the items the section prices), or the items it names.
  "the prices in the sections that follow replace those of the same items in
  the Supplier's price schedules" replaces, in every price schedule of the
  vendor, the lines of the items the amendment prices. The amendment governs
  the replaced sections or lines on each date on which it governs, and on
  those dates the replaced text no longer governs; whether an amendment
  restates a document in full is the registry's (superseded-by), and C-03
  checks that a registered amendment that says it restates a schedule in full
  is recorded as that schedule's successor. The clause decides, never the
  section's heading: a restatement of a whole schedule reads alike headed
  "Replacement of Schedule X" or, as in-full price restatements were headed
  before wave C, "Revised prices" (contract 11.5).
- Policy: the number normalization strips the letters before the first
  digit when the normalization section says so ("the letters before the
  first digit, such as PO, INV or a supplier's initials, removed"), else
  the prefixes it quotes (or the capitalised tokens after "prefix"); the
  policy sections that decide the duplicate, PO-matching, receipt and
  bank-change needs are found by their headings.
- Reference-search tags (contract 6.1; the rule the corpus manifest states):
  a section of a vendor document carries pricing:<item> when its heading or
  body names the item's number, description or vendor part number, and for
  every item of the vendor when it is a price section of the master
  agreement (Section 4 or 4.x); topic tags come from the heading (payment
  terms, delivery or freight, tax); a section that replaces a schedule or a
  section by reference ("Replacement of ...") carries none.

Which statements govern on a date follows the registry (ledger.Ledger.governs)
and the replacement rule; statements of documents that do not govern are
classified (unregistered decoy, not countersigned, not yet effective,
expired, superseded, replaced) so that the evaluator can apply SPEC 3.4.1
order 4 and list planted decoys as traps. A typed reference reaches the text
that governs a term on a date (term_section, replacement_of): the term's line
in the version the registry chain gives, or, when a governing amendment
replaces that line or section, the amendment's text (P50).
"""

from __future__ import annotations

import datetime
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from evals.checks.ledger import LEADING_LETTERS, Ledger, col_int, col_optional_text, col_text
from evals.checks.loader import Row
from evals.checks.loader import reads_old_forms as loader_reads_old_forms

_AMOUNT = r"((?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2})"
# An amount of money carries its currency ("USD 2.33", "$2.33"): a bare "0.75" in "Wire ferrule 0.75 mm2" is none.
_MONEY = re.compile(r"(?<![\w.,])(?:USD\s?|US\$\s?|\$\s?)" + _AMOUNT + r"(?![\d])(?!\s?(?:%|percent))")
# A rate: "2%", "1.5 percent", or its digits after the words, "two (2) percent" and "one and one half percent (1.5%)".
_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\)?\s?(?:%|percent\b|per cent\b)", re.IGNORECASE)
# The window of a discount: "within 10 days", "within ten (10) days", "within 10 calendar days".
_WINDOW = re.compile(
    r"\bwithin\s+(?:[a-z][a-z -]*?\s+\()?(\d+)\)?\s+(?:calendar\s+|business\s+)?days?\b", re.IGNORECASE
)
_RECEIPT_BASIS = re.compile(r"\b(?:receives?|received|receipt|receiving)\b", re.IGNORECASE)
_INVOICE_DATE_BASIS = re.compile(r"\binvoice\s+date\b|\bdate\s+of\s+the\s+invoice\b", re.IGNORECASE)
# The net term, explicit ("net 30", "30 days net") or as a due date ("within 60 days", "forty-five (45) days after").
_NET_EXPLICIT = re.compile(r"\bnet\s+(\d+)\b|\b(\d+)\s+days?\s+net\b", re.IGNORECASE)
_NET_DUE = re.compile(r"\bwithin\s+(\d+)\s+days?\b|\(?(\d+)\)?\s+days?\s+after\b", re.IGNORECASE)
# A unit code of the corpus (SPEC 6.10 unit pairs, MO for one month of service): one to three capitals.
_CODE = r"([A-Z]{1,3})"
# The unit that follows an amount: "per EA" or "per unit (EA)".
_UNIT_AFTER = re.compile(r"^\)?\s*per\s+(?:" + _CODE + r"\b(?!\s*\()|[A-Za-z]+\s*\(" + _CODE + r"\))")
# A quantity: thousands separators allowed; never a piece of a date, a decimal or a hyphenated code.
_DIGITS = r"(\d{1,3}(?:,\d{3})+|\d+)"
_NUMBER = r"(?<![\d.,-])" + _DIGITS + r"(?![\d.-])"
_UNITS = r"\s*(?:units?|each|pieces?)"
# A quantity written in digits, or in words followed by its digits in parentheses: "one (1)", "1".
_SPELLED = r"(?:[a-z][a-z -]*?\s+\()?" + _DIGITS + r"\)?"
_TIER_BAND = re.compile(
    r"\b[Ff]rom\s+" + _SPELLED + r"(?:\s+(?:to|through)\s+" + _SPELLED + r")?\s+" + _CODE + r"\s*:\s*"
    r"(?:USD\s?|US\$\s?|\$\s?)" + _AMOUNT + r"\s+per\s+" + _CODE + r"\b"
)
_BAND_RANGE = re.compile(
    _NUMBER + r"\s+(?:to|through)\s+" + _NUMBER + r"(?:" + _UNITS + r")?"
    r"|(?<![\d.,-])" + _DIGITS + r"-" + _DIGITS + r"(?![\d.-])" + _UNITS,
    re.IGNORECASE,
)
_BAND_OPEN = re.compile(_NUMBER + r"(?:" + _UNITS + r")?\s*(?:or more|and above|or above|and over)", re.IGNORECASE)
# The counted scope of a tier table (contract 11.6, D46), right before "received" or "billed": "the quantity of item
# 4476502", "of line D-1", "of the Products of the product group Bulk chemicals"; older worlds: "of the covered
# Products".
_COUNTED_SCOPE = re.compile(
    r"\bquantity\s+of\s+(?:(?P<covered>the\s+covered\s+Products)|item\s+(?P<item>[A-Za-z0-9][A-Za-z0-9-]*)"
    r"|line\s+(?P<line>[A-Z][A-Z0-9]*-[0-9]+)|the\s+Products\s+of\s+the\s+product\s+group\s+(?P<group>.+?))"
    r"\s+(?:received|billed)\b"
)
# The netting of credited returns under the invoiced counting rule: "net of the quantities that the Supplier's credit
# memos for returns credit" (contract 11.6, D46).
_CREDITED_RETURNS = re.compile(r"\bcredit\s+memos?\b[^.;]*\breturns?\b", re.IGNORECASE)
# The netting of returns under the invoiced counting rule of generator 0.4.0 (contract 11.7, D60): "net of the
# quantities returned in that calendar quarter before the invoice date against the purchase-order lines that those
# invoices bill for item 4476502".
_RETURNED_NETTING = re.compile(
    r"\bnet\s+of\s+the\s+quantit(?:y|ies)\s+returned\b[^.;]*\bagainst\s+the\s+(?:purchase[- ])?order\s+lines?\b",
    re.IGNORECASE,
)
# A stated date: 2026-04-11, or 11 April 2026 (any letter case of the month).
_MONTH_NAMES = (
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
)
_STATED_DATE = re.compile(
    r"(\d{4}-\d{2}-\d{2})\b|(\d{1,2})\s+(" + "|".join(_MONTH_NAMES) + r")\s+(\d{4})\b", re.IGNORECASE
)
# Where an amendment states its effective date: in a section, "With effect from <date>"; in the document, also
# "Effective date: <date>" and "takes effect on <date>" (D37: "the amendment's stated effective date").
_SECTION_EFFECT = re.compile(r"\bwith\s+effect\s+from\s+", re.IGNORECASE)
_DOCUMENT_EFFECT = re.compile(
    r"\b(?:effective\s+date\s*:\s*|takes\s+effect\s+on\s+|with\s+effect\s+from\s+)", re.IGNORECASE
)
# The sections a replacement clause names, in any letter case of the word: "Section 6", "sections 4.2 and 4.3".
_SECTION_ID = r"(?:\d+(?:\.\d+)*|[A-Z](?![A-Za-z]))"
_SECTION_NUMBERS = re.compile(r"\b(?i:sections?)\s+(" + _SECTION_ID + r"(?:\s*(?:,|and)\s*" + _SECTION_ID + r")*)")
_QUOTED = re.compile(r"\"([^\"]+)\"")
_CAPITALISED = re.compile(r"\b[A-Z][A-Z0-9#]+\b")
# The policy's statement of its prefix list: "This policy lists three prefixes: ...", "The listed prefixes are ...".
_LISTED_PREFIXES = re.compile(r"\blists\s+(?:[a-z]+\s+)?prefix(?:es)?\s*:|\blisted\s+prefixes\s+are\b", re.IGNORECASE)
# The length of the supplier's initials: "the first three letters of the supplier's name".
_INITIALS_LENGTH = re.compile(r"\bfirst\s+([a-z]+|\d+)\s+letters\b", re.IGNORECASE)
_SMALL_NUMBERS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve")
_LINE_SPLIT = re.compile(r"\n+")
_SENTENCE_SPLIT = re.compile(r";\s*|(?<=[a-z0-9)])\.\s+(?=[A-Z(])")
# "one PK holds 2 EA", "One case (CS) holds six (6) units (EA)", "one BX contains 100 EA", and with the line it
# packs named between unit and verb, "one CS of line C-2 of Schedule C holds 24 EA" (contract 11.1).
_OF_LINE = r"(?:\s+of\s+line\s+[A-Z][A-Z0-9]*-[0-9]+(?:\s+of\s+Schedule\s+[A-Z0-9]{1,3})?)?"
_CONVERSION_ONE = re.compile(
    r"\b(?:[Oo]ne|1)\s+(?:[a-z]+\s+\()?" + _CODE + r"\)?" + _OF_LINE + r"\s+(?:contains|holds|equals|=|is)\s+"
    r"(?:[a-z][a-z -]*?\s+\()?(\d+)\)?\s+(?:[a-z]+\s+\()?" + _CODE + r"\)?(?![A-Za-z])"
)
# "It is supplied in boxes (BX) of 20 EA."
_CONVERSION_SUPPLIED = re.compile(r"\bsupplied in [a-z]+\s+\(" + _CODE + r"\)\s+of\s+(\d+)\s+" + _CODE + r"\b")
# "12 EA per CS".
_CONVERSION_PER = re.compile(r"\b(\d+)\s+" + _CODE + r"\s+per\s+" + _CODE + r"\b")
_LINE_REFERENCE = re.compile(r"\b[Ll]ine\s+([A-Z][A-Z0-9]*-[0-9]+)\b")
# Row numbers: "Row 3: ..." opens a prose row; "Volume pricing (row 10)" numbers a section's one row.
_ROW_LINE = re.compile(r"^\s*Row\s+(\d+)\s*:")
_ROW_HEADING = re.compile(r"\(\s*row\s+(\d+)\s*\)", re.IGNORECASE)
_ROW_DECLARATION = re.compile(r"\brow numbers?\b|\bkeeps its number\b", re.IGNORECASE)
_SCHEDULE_NAME = re.compile(r"\bSchedule\s+([A-Z0-9]{1,3})\b")
_THE_AGREEMENT = re.compile(r"\b(?:the|this)\s+Agreement\b")
# A restatement of a whole schedule, in full ("replaced in full", "including every earlier change", "restates ... in
# full") or by reference ("every line of Schedule C is replaced", "every row of Schedule F is replaced"); "every
# other line of Schedule C is unchanged" restates nothing (contract 11.1, 11.2).
_RESTATES = re.compile(
    r"\brestates?\b[^.;]*\bin full\b|\breplaced in full\b|\bevery earlier change\b"
    r"|\bevery\s+(?:line|row)\s+of\s+Schedule\s+[A-Z0-9]{1,3}\s+is\s+replaced\b",
    re.IGNORECASE,
)
# An amendment section that changes the pack size of one line of a line-referenced schedule (contract 11.1).
_PACK_HEADING = re.compile(r"^\s*Pack size of line\s+([A-Z][A-Z0-9]*-[0-9]+)\s*$", re.IGNORECASE)
# The section of a schedule that a line replacement names: "in the Further products section of Schedule B".
_NAMED_SECTION = re.compile(r"\bin the ([A-Z][A-Za-z ]*?) section of Schedule\s+[A-Z0-9]{1,3}\b")
_FREIGHT_SUBJECT = re.compile(r"\b(?:freight|carriage|shipping)\b", re.IGNORECASE)
_TAX_SUBJECT = re.compile(r"\btax(?:es)?\b", re.IGNORECASE)
_PARENTHESES = re.compile(r"\([^()]*\)")
# What makes a clause about a charge a rule: it speaks of billing, invoicing, inclusion, exemption or a cost.
_CHARGE_RULE_WORDS = re.compile(
    r"\b(?:bill\w*|invoic\w*|includ\w*|exempt\w*|appl(?:y|ies)|borne|cost|free|add|payable)\b", re.IGNORECASE
)
# A clause that says which text governs a charge ("governed by Section 6 as amended", "Whether a freight charge may
# be invoiced is governed by the freight terms that Schedule F as amended states") is a pointer: it states no rule.
_POINTER_ONLY = re.compile(r"\bgovern(?:s|ed|ing)?\b", re.IGNORECASE)
_NOT_BILLABLE = (
    "not billable",
    "not be billed",
    "not be invoiced",
    "may not be invoiced",
    "not invoice",
    "shall not bill",
    "shall not add",
    "included in the price",
    "prices include",
    "exempt",
)
# "Sales tax does not apply" states that no tax is billable; "the exemption does not apply" is a negated exemption.
_TAX_DOES_NOT_APPLY = re.compile(r"\btax(?:es)?\s+(?:does|do)\s+not\s+apply\b")
# A negated inclusion or exemption ("not included in the prices", "is not exempt", "not part of the price", "the
# exemption does not apply"): stripped before the not-billable phrases are matched, and the clause is unclassified.
_NEGATED_INCLUSION = re.compile(
    r"\b(?:not|never|no\s+longer)\s+(?:be\s+|been\s+)?(?:included|exempt\w*|part\s+of)\b"
    r"|\bexemptions?\s+(?:does|do|shall|will|would)\s+not\s+apply\b|\bexemptions?\s+no\s+longer\s+appl(?:y|ies)\b"
)
# The inclusion a not-billable rule states, "delivery ... is part of the price": read before the qualifiers.
_INCLUSION_PART = re.compile(r"\b(?:is|are|forms?)\s+part\s+of\s+the\s+prices?\b")
# Qualifiers that make a billable or not-billable statement conditional or partial, which SPEC does not define:
# "only" (outside the billable-below form), "except", "unless", "if", "when", "for ... only", a percentage, "half",
# "part", "portion", "share".
_QUALIFIERS = re.compile(
    r"%|\b(?:only|except|excepting|unless|if|when|whenever|percent|per\s+cent|percentage|half|halves|part|parts"
    r"|partly|partial|partially|portion|portions|share|shares|shared)\b"
)
# The billable-below form's own qualifier: "only when the purchase order's ...", "only for a purchase order whose".
_BELOW_FORM_QUALIFIER = re.compile(r"\bonly\s+(?:when|for)\b")
_NO_CHARGE = re.compile(r"\bno\s+(?:[a-z]+\s+){0,3}(?:charge|tax)\s+may\s+be\s+invoiced\b", re.IGNORECASE)
_BILLABLE = ("billable", "may be invoiced", "may invoice", "may be billed", "at cost")
_BELOW = ("below", "under", "less than")
# The other side of a "billable below" rule: orders at or above the value carry no freight.
_AT_OR_ABOVE = ("or more", "at or above", "or above")
# A cap on a charge, which SPEC does not define: "up to USD 9.00 per invoice", "at most ... on any one invoice".
_CAP = ("up to", "at most", "not more than", "no more than", "maximum", "above that amount", "in excess of")
UNCLASSIFIED = "unclassified"
# The four billable freight and tax forms of contract 11.7 (D50), exactly; a clause is compared with its first
# letter in capitals (it may follow a semicolon), without a leading "Row N:" and without its final period.
BILLABLE_FORMS: dict[str, tuple[str, ...]] = {
    "freight": (
        "Freight is billable as a separate invoice line",
        "The Supplier may invoice freight as a separate line",
    ),
    "tax": (
        "Sales tax is billable as a separate invoice line",
        "The Supplier may invoice sales tax on the Products as a separate line",
    ),
}
# Ruling D79: wording that ties a price or a term to an index, a publication, an adjustment, an escalation, a
# surcharge or an exchange rate, none of which the world holds.
_D79_OUTSIDE = (
    r"index(?:ed|es|ation)?|indices|publish(?:ed|es|ing)?|adjust(?:ed|s|ing|ment|ments)?|escalat\w*|surcharges?"
    r"|exchange[\s-]+rates?"
)
# Phrases that make a term depend on a fact the world does not hold (D50: "required by law", "at cost", "the cost
# of", "market", "prevailing", "reasonable", "customary", a rate not stated in the world; D79's wording): read in
# clauses about a freight or tax charge. A law or a statute is an outside fact whatever the wording ("the rate the
# law requires").
_OUTSIDE_FACT = re.compile(
    r"\b(?:laws?|legal(?:ly)?|statut\w*|regulat\w*|at\s+cost|costs?\s+of|market|prevailing|reasonabl[ey]"
    r"|customar(?:y|ily)|applicable\s+(?:laws?|rates?|tax\w*)|going\s+rates?|current\s+rates?|usual\s+rates?|"
    + _D79_OUTSIDE
    + r")\b",
    re.IGNORECASE,
)
# A rate in a charge clause that the clause itself does not state ("at the rate", "at the tax rate"): an outside fact.
_UNSTATED_RATE = re.compile(r"\brates?\b", re.IGNORECASE)
# The same phrases where they cannot be a name (an item description, a supplier's name), a notice whose date the
# world does not hold (the retired "ninety days' written notice" and "change without notice" of contract 11.7) and
# D79's wording: read in every clause of the corpus outside the names of the world and the known boilerplate
# sentences (D50: every corpus template is audited; ruling D79).
OUTSIDE_FACT_PHRASES = re.compile(
    r"\b(?:required\s+by\s+law|the\s+law\s+requires|by\s+law|applicable\s+law|at\s+cost|the\s+cost\s+of"
    r"|prevailing|customar(?:y|ily)|reasonabl[ey]|market\s+(?:prices?|rates?|values?)|written\s+notice"
    r"|without\s+notice|" + _D79_OUTSIDE + r")\b",
    re.IGNORECASE,
)
# The receipts phrases that D52 (ii) retired from the payables policy: old forms in a world of 0.4.0 or later (D79).
RETIRED_POLICY_PHRASES = re.compile(
    r"\ba\s+return\s+not\s+being\s+a\s+delivery\b|\breturns\s+not\s+being\s+deliveries\b", re.IGNORECASE
)
# Ruling D79: what a clause of a governing price or terms section may state. A recognised term: a price or an amount
# of money, a table row, a tier table's lines (its item, period, counted quantity, pricing rule, bands), a pack, a
# payment term (a discount, a net or due term), a freight or tax term, a replacement or restatement, a pointer to
# governing text, a definition (a code, a party, a term "means"), a schedule line ("line C-2") or an effective date.
_RECOGNISED_TERM = re.compile(
    r"\||(?:\bUSD|US\$|\$)\s?\d"
    r"|^\s*(?:Row\s+\d+\s*:\s*)?(?:Volume pricing for|Period:|Quantity counted:|Pricing:|From\s)"
    r"|\btiers?\b|\bthe\s+period\s+is\s+the\s+(?:calendar\s+quarter|calendar\s+year|contract\s+year)\b"
    r"|\bholds\b|\bcontains\b|\bsupplied\s+in\b"
    r"|\bdiscount\b|\bdeduct\b|\bnet\s+\d+|\bwithin\s+[\w-]+(?:\s+\(\d+\))?\s+days?\b|\bdays?\s+after\b"
    r"|\bpayable\b|\bdue\b"
    r"|\bfreight\b|\bcarriage\b|\bshipping\b|\btax(?:es)?\b"
    r"|\breplace\w*|\bunchanged\b|\bevery\s+earlier\s+change\b|\brestat\w*"
    r"|\bas\s+amended\b|\bgovern\w*"
    r"|\brefers\s+to\s+item\b|\bmeans\b|\bUnit\s+codes\b|\bIn\s+this\s+(?:schedule|Agreement)\b"
    r"|\b[Ll]ine\s+[A-Z][A-Z0-9]*-[0-9]+\b"
    r"|\bwith\s+effect\s+from\b|\btakes\s+effect\b|\beffective\s+date\b",
    re.IGNORECASE,
)
# Ruling D79: the known boilerplate sentences of the corpus, which state no term and need no fact the world does not
# hold. Each is matched in full against a clause in normal form (normal_clause: names of the world as "@", numbers
# as "#", no final period, colon or semicolon), in any letter case.
_SCHEDULES = r"Schedules?\s+[A-Z0-9]{1,3}(?:(?:,\s+|\s+and\s+)[A-Z0-9]{1,3})*"
KNOWN_BOILERPLATE: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"An invoice is issued only for delivered goods and states the purchase-order number, the delivery-note"
        r" number and the Supplier's bank account",
        r"The Supplier invoices goods after delivery",
        r"Each invoice states the purchase-order number, the delivery-note number of the goods it bills and the"
        r" Supplier's bank account for payment",
        r"Quantities are ordered and invoiced in (?:the unit of the purchase order|the purchase-order unit)",
        r"Prices change only by an amendment under Section #",
        r"No price changes except by an amendment under Section #",
        _SCHEDULES + r" lists? each Product with its unit price",
        r"The prices of the Products are stated in " + _SCHEDULES + r", which forms? part of this Agreement",
        r"DAP Buyer's receiving dock",
        r"Prices are quoted on the delivery term defined in Section #, which includes delivery to the Buyer's"
        r" receiving dock",
        r"Credit memos do not change the quantity counted",
        r"a credit memo is a document in which the Supplier states an invoice reference, an amount and a reason",
        r"The references below are the line references of Schedule [A-Z0-9]{1,3}",
        r"Each line keeps its line reference and reads as follows",
        r"Each row keeps its number and reads as follows",
        r"The numbers below are the row numbers of Schedule [A-Z0-9]{1,3}",
        r"Order lines are priced at the unit prices of the schedule in force under Section # on the date of the"
        r" invoice",
        r"Each Product is invoiced at the unit price stated for it in the schedule in force under Section #",
        r"These are the list prices of @ for #",
        r"They are published for information and do not form part of any agreement",
        r"@ list prices, #: the prices that @ publishes for its goods, for information only and outside any"
        r" agreement",
    )
)
_NUMBER_RUN = re.compile(r"\d+(?:[.,]\d+)*")
# The headings of a master agreement's or an amendment's price and terms sections (ruling D79).
_PRICE_OR_TERMS_HEADING = re.compile(
    r"\b(?:prices?|pricing|units?|delivery|freight|tax(?:es)?|invoices?|payment|products|replacement|revised|pack)\b",
    re.IGNORECASE,
)
# The billable freight and tax forms that 0.4.0 retired (D50, D58): read as billable only in older worlds.
OLD_BILLABLE_FORMS = re.compile(
    r"\bat\s+cost\b|\bthe\s+cost\s+of\s+freight\b|\bthe\s+rate\s+required\s+by\s+law\b|\bthe\s+rate\s+the\s+law\s+requires\b",
    re.IGNORECASE,
)
_ROW_PREFIX = re.compile(r"^Row\s+\d+\s*:\s*")
# A whole token as _mentions delimits it: a run of letters, digits, underscores and hyphens.
_TOKEN_RUN = re.compile(r"[\w-]+")
# The statement kinds that state each term of a typed reference (corpus manifest; SPEC 4.6).
TERM_KINDS: dict[str, tuple[str, ...]] = {
    "price": ("price",),
    "tiers": ("tier",),
    "pack": ("conversion",),
    "payment": ("terms",),
    "freight": ("freight",),
    "tax": ("tax",),
}


@dataclass(frozen=True)
class SectionRef:
    """A section of a document version: the citation form of gold clauses (contract 6.3)."""

    document_id: str
    version_hash: str
    section_number: str

    def as_gold(self) -> dict[str, str]:
        return {
            "document_id": self.document_id,
            "section_number": self.section_number,
            "version_hash": self.version_hash,
        }


@dataclass(frozen=True)
class Statement:
    """One fact read from one section. kind is price, tier, terms, freight, tax, conversion or replacement.

    A replacement names the documents it replaces in (targets: one document,
    or the family of a schedule) and what it replaces there: sections, one
    item's lines, or every row (all_rows).
    """

    kind: str
    where: SectionRef
    item_id: str | None = None
    price_cents: int | None = None
    uom: str | None = None
    bands: tuple[tuple[int, int], ...] = ()
    period: str | None = None
    counting: str | None = None
    pricing: str | None = None
    # Tier counting as the table states it: the line's own PO line left out, and the count's last day.
    excludes_own_line: bool = False
    count_through: str | None = None
    # The counted scope as written after "the quantity of" (None when the table states none), the items it counts
    # (the table's item for "the covered Products", the named item for "item N" or "line X-k"), the product group
    # it counts, and whether credited returns are netted from invoiced quantities (contract 11.6, D46).
    scope: str | None = None
    scope_items: tuple[str, ...] = ()
    scope_group: str | None = None
    nets_credited_returns: bool = False
    # Under the invoiced rule, whether the table nets the quantities returned against the order lines that the
    # counted invoices bill, as the receiving records show (contract 11.7, D60).
    nets_returned_quantities: bool = False
    rate: Decimal | None = None
    window_days: int | None = None
    basis: str | None = None
    base: str | None = None
    net_days: int | None = None
    rule: str | None = None
    threshold_cents: int | None = None
    text: str | None = None
    from_uom: str | None = None
    to_uom: str | None = None
    factor: int | None = None
    family: str | None = None
    targets: tuple[str, ...] = ()
    target_sections: tuple[str, ...] = ()
    all_rows: bool = False
    # The statement kinds a replacement replaces; empty for all of them (a pack-size change replaces the pack only).
    replaced_kinds: tuple[str, ...] = ()

    def replaces_kind(self, kind: str) -> bool:
        """Whether this replacement replaces statements of the kind (price, tier, conversion, terms, ...)."""
        return not self.replaced_kinds or kind in self.replaced_kinds

    def replaces_term(self, term_kind: str | None) -> bool:
        """Whether this replacement replaces a term of a typed reference (price, tiers, pack; None: a section)."""
        if not self.replaced_kinds:
            return True
        return term_kind is not None and any(self.replaces_kind(kind) for kind in TERM_KINDS.get(term_kind, ()))


@dataclass(frozen=True)
class Standing:
    """How a statement stands on a date: governs, or why it does not."""

    statement: Statement
    status: str


@dataclass
class _DocumentFacts:
    statements: list[Statement] = field(default_factory=list)
    family_members: dict[str, set[str]] = field(default_factory=dict)


def lines(text: str) -> list[str]:
    """The lines of a section body: a table row or a "Row N:" paragraph is one line."""
    return [part.strip() for part in _LINE_SPLIT.split(text) if part.strip()]


def clauses(text: str) -> list[str]:
    """The clauses of a text: its lines cut at semicolons and sentence ends."""
    return [part.strip() for line in lines(text) for part in _SENTENCE_SPLIT.split(line) if part.strip()]


def _table_columns(body: str, name: str = "Unit") -> list[str] | None:
    """The column names of a table whose header line names the column, or None when the body holds none."""
    for line in lines(body):
        cells = [cell.strip() for cell in line.split("|")]
        if len(cells) > 2 and name in cells:
            return cells
    return None


def _table_cell(columns: list[str] | None, line: str, name: str) -> str | None:
    """The cell of the named column on a table row; None outside a table, on the header or on a short row."""
    if columns is None or name not in columns:
        return None
    cells = [cell.strip() for cell in line.split("|")]
    if len(cells) != len(columns) or cells == columns:
        return None
    return cells[columns.index(name)]


def unit_after(text: str, end: int) -> str | None:
    """The unit code stated right after an amount that ends at end: "per EA" or "per unit (EA)"."""
    match = _UNIT_AFTER.match(text[end:])
    if match is None:
        return None
    return match.group(1) or match.group(2)


def money_amounts(text: str) -> list[int]:
    return [int(Decimal(match.group(1).replace(",", "")) * 100) for match in _MONEY.finditer(text)]


def _mentions(text: str, token: str) -> bool:
    return re.search(r"(?<![\w-])" + re.escape(token) + r"(?![\w-])", text) is not None


def _mentions_word(text: str, word: str) -> bool:
    return re.search(r"(?<![\w-])" + re.escape(word.casefold()) + r"(?![\w-])", text.casefold()) is not None


def _number(text: str) -> int:
    return int(text.replace(",", ""))


def _number_word(text: str) -> int | None:
    """A small count written in digits or as a word ("three"), or None."""
    if text.isdigit():
        return int(text)
    word = text.casefold()
    return _SMALL_NUMBERS.index(word) + 1 if word in _SMALL_NUMBERS else None


class Corpus:
    """The facts of every document of a world, read once."""

    def __init__(self, ledger: Ledger) -> None:
        self.ledger = ledger
        # Whether the world's generator version reads the forms that wave D retired (contract 11.7, D58).
        self.old_forms = reads_old_forms(ledger.world.manifest)
        self._facts: dict[str, _DocumentFacts] = {}
        self._tokens: dict[str, dict[str, str]] = {}
        self._pricing: dict[tuple[str, str], frozenset[str]] = {}
        self._rows: dict[str, dict[str, str]] = {}
        self._prefixes: dict[tuple[tuple[str, ...], str | None], list[str]] = {}
        self._vendor_documents: dict[str, list[str]] = {}
        self._replacements_on: dict[tuple[str, datetime.date], list[Statement]] = {}
        # Every item number of the world and its item (ruling D76 (i)): erp.items, whatever vendor sells the item.
        self._world_numbers: dict[str, str] = {
            col_text(row, "item_number", "erp.items"): item_id for item_id, row in ledger.items_by_id.items()
        }
        self._names: tuple[str, ...] | None = None

    # Reading.

    def statements(self, document_id: str) -> list[Statement]:
        return self._document_facts(document_id).statements

    def world_items(self, text: str) -> set[str]:
        """The items whose item number a text names as a whole token, whatever vendor sells them (ruling D76 (i)).

        A token is a run of letters, digits, underscores and hyphens, so an
        item number names an item where _mentions would find it.
        """
        return {self._world_numbers[token] for token in _TOKEN_RUN.findall(text) if token in self._world_numbers}

    def names_item(self, clause: str, vendor_id: str | None) -> bool:
        """Whether a clause names an item: a token of the vendor's (_item_tokens) or an item number of the world.

        Ruling D76 (i): freight and tax subjects apply only to sentences that
        name no item, whatever vendor sells the item named.
        """
        tokens = self._item_tokens(vendor_id)
        return bool(self.world_items(clause)) or any(_mentions(clause, token) for token in tokens)

    def item_owners(self, item_id: str) -> list[str]:
        """The vendors that sell an item (erp.vendor_items), sorted: the contracts that price it."""
        return sorted(owner for owner, item in self.ledger.vendor_items if item == item_id)

    def world_names(self) -> tuple[str, ...]:
        """The names of the world, longest first: vendor names, the company name, item descriptions, product groups.

        A phrase inside a name (an item description that says "index") is
        no term (ruling D79; normal_clause).
        """
        if self._names is None:
            ledger = self.ledger
            names = {col_text(row, "name", "erp.vendors") for row in ledger.vendors_by_id.values()}
            names.add(col_text(ledger.settings, "company_name", "erp.company_settings"))
            for row in ledger.items_by_id.values():
                names.add(col_text(row, "description", "erp.items"))
                names.add(col_text(row, "product_group", "erp.items"))
            self._names = tuple(sorted((name for name in names if name), key=lambda name: (-len(name), name)))
        return self._names

    def price_or_terms_section(self, document_id: str, section: Row) -> bool:
        """Whether a section is a governing price or terms section (ruling D79).

        A section of a registered document: every section of a price or
        terms schedule, and a section of a master agreement or an amendment
        whose heading names prices, units, delivery, freight, taxes,
        invoices, payment, products, a replacement, revised prices or a pack
        (not "Parties and definitions", "Term", "Orders", "Amendments",
        "Entire agreement" or "Parties and effect").
        """
        if document_id not in self.ledger.registry:
            return False
        kind = self.ledger.document_kind(document_id)
        if kind in ("price_schedule", "terms_schedule"):
            return True
        heading = col_text(section, "heading", "kb.sections")
        return kind in ("master_agreement", "amendment") and _PRICE_OR_TERMS_HEADING.search(heading) is not None

    def _document_facts(self, document_id: str) -> _DocumentFacts:
        if document_id not in self._facts:
            self._facts[document_id] = self._read_document(document_id)
        return self._facts[document_id]

    def _item_tokens(self, vendor_id: str | None) -> dict[str, str]:
        """Each token that names an item of the vendor (number, part number, line reference) and the item id."""
        if vendor_id is None:
            return {}
        if vendor_id not in self._tokens:
            tokens: dict[str, str] = {}
            for (owner, item_id), row in self.ledger.vendor_items.items():
                if owner == vendor_id:
                    tokens[self.ledger.item_number(item_id)] = item_id
                    tokens[col_text(row, "vendor_part_number", "erp.vendor_items")] = item_id
            references: dict[str, str] = {}
            # A registered document's definition wins over an unregistered decoy's (contract 11.1: Section 4.2 of
            # the master agreement defines every line of a line-referenced schedule).
            documents = sorted(self.vendor_documents(vendor_id), key=lambda doc: doc in self.ledger.registry)
            for document_id in documents:
                for section in self.ledger.sections_by_document.get(document_id, []):
                    for clause in clauses(col_text(section, "body", "kb.sections")):
                        named = {item for token, item in tokens.items() if _mentions(clause, token)}
                        if len(named) == 1:
                            for code in _LINE_REFERENCE.findall(clause):
                                references[code] = next(iter(named))
            self._tokens[vendor_id] = {**references, **tokens}
        return self._tokens[vendor_id]

    def _sections(self, document_id: str) -> list[Row]:
        return sorted(
            self.ledger.sections_by_document.get(document_id, []), key=lambda r: col_int(r, "ordinal", "kb.sections")
        )

    def row_items(self, document_id: str, section_heading: str | None = None) -> dict[str, str]:
        """The item of each numbered row of a document: "Row N:" prose, a table's Row column, "(row N)" headings.

        With section_heading, only the rows of the sections so headed (the
        "Further products" section that a line replacement names, contract
        11.3).
        """
        key = document_id if section_heading is None else f"{document_id}\n{section_heading.casefold()}"
        if key not in self._rows:
            tokens = self._item_tokens(self.ledger.document_vendor(document_id))
            rows: dict[str, str] = {}
            for section in self._sections(document_id):
                if (
                    section_heading is not None
                    and col_text(section, "heading", "kb.sections").casefold() != section_heading.casefold()
                ):
                    continue
                body = col_text(section, "body", "kb.sections")
                heading = _ROW_HEADING.search(col_text(section, "heading", "kb.sections"))
                if heading is not None:
                    named = {item for token, item in tokens.items() if _mentions(body, token)}
                    if len(named) == 1:
                        rows.setdefault(heading.group(1), next(iter(named)))
                columns = _table_columns(body, "Row")
                for line in lines(body):
                    named = {item for token, item in tokens.items() if _mentions(line, token)}
                    if len(named) != 1:
                        continue
                    number = _table_cell(columns, line, "Row") if columns is not None and columns[0] == "Row" else None
                    match = _ROW_LINE.match(line)
                    if number is None and match is not None:
                        number = match.group(1)
                    if number is not None and number.isdigit():
                        rows.setdefault(number, next(iter(named)))
            self._rows[key] = rows
        return self._rows[key]

    def schedule_family(self, vendor_id: str | None, name: str) -> tuple[str, ...]:
        """The vendor's documents that a schedule name ("Schedule C") names: its label or a label that begins with it.

        Registered documents come first, by effective date, then decoys; the
        amendments are not part of a schedule's family.
        """
        if vendor_id is None:
            return ()
        found = [
            document_id
            for document_id in self.vendor_documents(vendor_id)
            if self.ledger.document_kind(document_id) != "amendment"
            and (
                (label := self.ledger.document_label(document_id)) == name
                or label.startswith(name + " ")
                or label.startswith(name + ",")
            )
        ]

        def order(document_id: str) -> tuple[int, str, str]:
            entry = self.ledger.registry.get(document_id)
            day = "" if entry is None else entry.effective_from.isoformat()
            return (entry is None, day, self.ledger.document_label(document_id))

        return tuple(sorted(found, key=order))

    def _row_family(self, vendor_id: str | None, body: str) -> tuple[str, ...]:
        """The schedule whose row numbers a section's rows carry, when it says so and names exactly one schedule.

        The schedule is named by its name ("Schedule B", the family of that
        name) or by the label or document number of one of the vendor's
        documents.
        """
        if not _ROW_DECLARATION.search(body):
            return ()
        names = set(_SCHEDULE_NAME.findall(body))
        if len(names) == 1:
            family = self.schedule_family(vendor_id, f"Schedule {next(iter(names))}")
            if family:
                return family
        if vendor_id is None:
            return ()
        named = tuple(
            document_id
            for document_id in self.vendor_documents(vendor_id)
            if self.ledger.document_kind(document_id) != "amendment"
            and (
                _mentions(body, self.ledger.document_label(document_id))
                or _mentions(
                    body, col_text(self.ledger.documents_by_id[document_id], "document_number", "kb.documents")
                )
            )
        )
        return named if len(named) == 1 else ()

    def _family_row_item(
        self, family: Sequence[str], row: str, own: str, section_heading: str | None = None
    ) -> str | None:
        """The item of row N of a schedule family: the first document of the family that numbers the row.

        With section_heading (a replacement that names "the Further products
        section of Schedule B"), the row numbers of that section first.
        """
        for heading in (section_heading, None) if section_heading is not None else (None,):
            for document_id in family:
                if document_id != own:
                    item = self.row_items(document_id, heading).get(row)
                    if item is not None:
                        return item
        return None

    def _read_document(self, document_id: str) -> _DocumentFacts:
        ledger = self.ledger
        document = ledger.documents_by_id[document_id]
        vendor_id = col_optional_text(document, "vendor_id", "kb.documents")
        version = col_text(document, "version_hash", "kb.documents")
        tokens = self._item_tokens(vendor_id)
        facts = _DocumentFacts()
        sections = self._sections(document_id)
        families = {col_text(item, "product_group", "erp.items") for item in ledger.items_by_id.values()}
        for section in sections:
            text = col_text(section, "body", "kb.sections")
            for clause in clauses(text):
                named = {item for token, item in tokens.items() if _mentions(clause, token)}
                for family in families:
                    if named and _mentions_word(clause, family):
                        facts.family_members.setdefault(family, set()).update(named)
        for section in sections:
            where = SectionRef(document_id, version, col_text(section, "section_number", "kb.sections"))
            heading = col_text(section, "heading", "kb.sections")
            body = col_text(section, "body", "kb.sections")
            facts.statements.extend(self._read_section(where, heading, body, tokens, families, document_id))
        return facts

    def _line_items(
        self,
        line: str,
        tokens: dict[str, str],
        family: Sequence[str],
        document_id: str,
        section_heading: str | None = None,
    ) -> set[str]:
        """The items a line names, or, for a "Row N:" line that names none, the item of row N of the row family."""
        named = {item for token, item in tokens.items() if _mentions(line, token)}
        if named or not family:
            return named
        match = _ROW_LINE.match(line)
        item = None if match is None else self._family_row_item(family, match.group(1), document_id, section_heading)
        return set() if item is None else {item}

    def _read_section(
        self,
        where: SectionRef,
        heading: str,
        body: str,
        tokens: dict[str, str],
        families: set[str],
        document_id: str,
    ) -> list[Statement]:
        found: list[Statement] = []
        parts = clauses(body)
        vendor_id = self.ledger.document_vendor(document_id)
        row_family = self._row_family(vendor_id, body)
        named_section = _NAMED_SECTION.search(body)
        section_heading = None if named_section is None else named_section.group(1)
        line_items = [
            (line, self._line_items(line, tokens, row_family, document_id, section_heading)) for line in lines(body)
        ]
        section_items = set().union(*(named for _line, named in line_items)) if line_items else set()
        priced_items: set[str] = set()
        columns = _table_columns(body)
        bands: list[tuple[int, int]] = []
        band_units: set[str] = set()
        for line, named in line_items:
            tier_bands = list(_TIER_BAND.finditer(line))
            if tier_bands:
                for match in tier_bands:
                    bands.append((_number(match.group(1)), _cents(match.group(4))))
                    band_units.update({match.group(3), match.group(5)})
                continue
            old_bands: list[tuple[int, int]] = []
            for clause in _SENTENCE_SPLIT.split(line):
                band, amounts = _band(clause), money_amounts(clause)
                if band is not None and len(amounts) == 1:
                    old_bands.append((band, amounts[0]))
            if old_bands:
                bands.extend(old_bands)
                continue
            # Ruling D76 (i): a row that names an item number of the world with a unit price is a price statement
            # whatever vendor sells the item (a stage I proposal prices the Buyer's items of other vendors); the
            # pack it states for the item is that item's.
            subject = named or self.world_items(line)
            price = self._flat_price(line, subject, columns, where)
            if price is not None:
                found.append(price)
                priced_items.update(named)
            found.extend(_conversions(line, subject, families, where, _table_cell(columns, line, "Pack size")))
        if len(bands) >= 2 and len(section_items) == 1:
            found.append(
                _tier(where, next(iter(section_items)), bands, band_units, body, tokens, families, self.old_forms)
            )
        terms = _payment_terms(parts, body, where)
        if terms is not None:
            found.append(terms)
        item_clauses = frozenset(
            part.strip()
            for line, named in line_items
            for part in _SENTENCE_SPLIT.split(line)
            if part.strip() and self._clause_names_item(part, line, named, vendor_id)
        )
        found.extend(_charge_terms(parts, where, item_clauses, self.old_forms))
        if self.ledger.document_kind(document_id) == "amendment":
            pack = _PACK_HEADING.match(heading)
            if pack is not None:
                found.extend(self._pack_replacement(pack.group(1).upper(), body, tokens, where, document_id))
            else:
                found.extend(self._replacements(parts, tokens, where, document_id, sorted(priced_items)))
        return found

    def _pack_replacement(
        self, reference: str, body: str, tokens: dict[str, str], where: SectionRef, document_id: str
    ) -> list[Statement]:
        """An amendment section headed "Pack size of line C-2" replaces the pack of that line only (contract 11.1).

        The line is the one that Section 4.2 defines as the reference; the
        schedule is the one the body names, else the schedule whose letter the
        reference carries (line C-2 of Schedule C). The amendment's pack then
        governs the line on the dates it governs; its price stays the
        schedule's.
        """
        item = tokens.get(reference)
        vendor_id = self.ledger.document_vendor(document_id)
        names = set(_SCHEDULE_NAME.findall(body))
        name = next(iter(names)) if len(names) == 1 else reference.split("-", 1)[0]
        targets = self.schedule_family(vendor_id, f"Schedule {name}")
        if item is None or not targets:
            return []
        return [Statement("replacement", where, targets=targets, item_id=item, replaced_kinds=("conversion",))]

    @staticmethod
    def _flat_price(line: str, named: set[str], columns: list[str] | None, where: SectionRef) -> Statement | None:
        """A flat price: a line about one item with one amount of money and no percentage.

        On a table row the amount is the Unit price cell and the unit the
        Unit cell; on a prose line the unit is the code after the amount.
        """
        cell = _table_cell(columns, line, "Unit price")
        matches = list(_MONEY.finditer(cell if cell is not None else line))
        if len(named) != 1 or len(matches) != 1 or _PERCENT.search(line):
            return None
        match = matches[0]
        uom = _table_cell(columns, line, "Unit") if cell is not None else unit_after(line, match.end())
        return Statement("price", where, item_id=next(iter(named)), price_cents=_cents(match.group(1)), uom=uom)

    def master_agreement_of(self, document_id: str) -> str | None:
        """The master agreement an amendment amends: the one whose number its text names, else the vendor's only one."""
        vendor_id = self.ledger.document_vendor(document_id)
        if vendor_id is None:
            return None
        masters = [col_text(row, "document_id", "kb.documents") for row in self.ledger.master_agreements(vendor_id)]
        text = col_text(self.ledger.documents_by_id[document_id], "full_text", "kb.documents")
        named = [
            master
            for master in masters
            if _mentions(text, col_text(self.ledger.documents_by_id[master], "document_number", "kb.documents"))
        ]
        if len(named) == 1:
            return named[0]
        return masters[0] if len(masters) == 1 else None

    def _replaced_documents(self, clause: str, document_id: str) -> tuple[str, ...]:
        """What a replacement clause names: a schedule family, the agreement, or one document by label or number."""
        vendor_id = self.ledger.document_vendor(document_id)
        names = set(_SCHEDULE_NAME.findall(clause))
        if len(names) == 1:
            family = self.schedule_family(vendor_id, f"Schedule {next(iter(names))}")
            if family:
                return family
        exact = [
            other
            for other, row in self.ledger.documents_by_id.items()
            if other != document_id
            and (
                _mentions(clause, col_text(row, "label", "kb.documents"))
                or _mentions(clause, col_text(row, "document_number", "kb.documents"))
            )
        ]
        if len(exact) == 1:
            return (exact[0],)
        if _THE_AGREEMENT.search(clause):
            master = self.master_agreement_of(document_id)
            return () if master is None else (master,)
        return ()

    def _replacements(
        self,
        parts: Sequence[str],
        tokens: dict[str, str],
        where: SectionRef,
        document_id: str,
        priced_items: Sequence[str],
    ) -> list[Statement]:
        found: list[Statement] = []
        for clause in parts:
            lowered = " ".join(clause.casefold().split())
            if "replac" not in lowered:
                continue
            if "price schedules" in lowered and "same items" in lowered:
                found.extend(self._schedule_line_replacements(where, document_id, tokens))
                continue
            targets = self._replaced_documents(clause, document_id)
            if not targets:
                continue
            match = _SECTION_NUMBERS.search(clause)
            sections = tuple(re.split(r"\s*(?:,|and)\s*", match.group(1))) if match else ()
            if sections:
                found.append(Statement("replacement", where, targets=targets, target_sections=sections))
            elif _RESTATES.search(clause):
                found.append(Statement("replacement", where, targets=targets, all_rows=True))
            elif "same items" in lowered or "lines below" in lowered or "rows below" in lowered:
                for item in priced_items:
                    found.append(Statement("replacement", where, targets=targets, item_id=item))
            else:
                for item in sorted({item for token, item in tokens.items() if _mentions(clause, token)}):
                    found.append(Statement("replacement", where, targets=targets, item_id=item))
        return found

    def _schedule_line_replacements(
        self, where: SectionRef, document_id: str, tokens: dict[str, str]
    ) -> list[Statement]:
        """An amendment whose prices replace those of the same items in the vendor's price schedules (P50).

        The replaced lines are the lines of every price schedule of the vendor
        for each item that a line of the amendment prices.
        """
        vendor_id = self.ledger.document_vendor(document_id)
        if vendor_id is None:
            return []
        items = sorted(
            {
                item
                for section in self.ledger.sections_by_document.get(document_id, [])
                for line in lines(col_text(section, "body", "kb.sections"))
                if _MONEY.search(line)
                for token, item in tokens.items()
                if _mentions(line, token)
            }
        )
        schedules = tuple(
            other
            for other in self.vendor_documents(vendor_id)
            if other != document_id and self.ledger.document_kind(other) == "price_schedule"
        )
        return [Statement("replacement", where, targets=schedules, item_id=item) for item in items] if schedules else []

    def restated_schedules(self, document_id: str) -> list[tuple[str, tuple[str, ...]]]:
        """The schedules an amendment says it restates in full: (the schedule name, its documents) per clause.

        A clause restates in full when it says so ("restates ... in full",
        "replaced in full", "including every earlier change") and names one
        schedule: by its name ("Schedule C", the family of that name), or by
        the label or document number of one of the vendor's documents.
        """
        vendor_id = self.ledger.document_vendor(document_id)
        found: list[tuple[str, tuple[str, ...]]] = []
        for section in self._sections(document_id):
            for clause in clauses(col_text(section, "body", "kb.sections")):
                names = set(_SCHEDULE_NAME.findall(clause))
                if not _RESTATES.search(clause) or len(names) != 1:
                    continue
                name = f"Schedule {next(iter(names))}"
                family = self.schedule_family(vendor_id, name)
                if not family and vendor_id is not None:
                    family = tuple(
                        other
                        for other in self.vendor_documents(vendor_id)
                        if other != document_id
                        and self.ledger.document_kind(other) != "amendment"
                        and (
                            _mentions(clause, self.ledger.document_label(other))
                            or _mentions(
                                clause, col_text(self.ledger.documents_by_id[other], "document_number", "kb.documents")
                            )
                        )
                    )
                found.append((name, family))
        return found

    def _clause_names_item(self, clause: str, line: str, named: set[str], vendor_id: str | None) -> bool:
        """Whether a clause of a line names an item, so that it states no freight or tax rule (ruling D76 (i)).

        The clause names a token of the vendor's items or an item number of
        the world (names_item); a "Row N:" line that names no token but whose
        item the row family gives (named) names that item in every clause.
        """
        return self.names_item(clause, vendor_id) or (bool(named) and not self.names_item(line, vendor_id))

    def document_clauses(self, document_id: str) -> list[tuple[str, str, bool]]:
        """(section number, clause, whether the clause names an item) of every clause of a document, in section order.

        A clause that names an item (a price row, a tier sentence), by a
        token of the document vendor's items or by an item number of the
        world whatever vendor sells it, states no freight or tax rule
        (_charge_terms, _clause_names_item; ruling D76 (i)).
        """
        vendor_id = self.ledger.document_vendor(document_id)
        tokens = self._item_tokens(vendor_id)
        found: list[tuple[str, str, bool]] = []
        for section in self._sections(document_id):
            number = col_text(section, "section_number", "kb.sections")
            body = col_text(section, "body", "kb.sections")
            family = self._row_family(vendor_id, body)
            named_section = _NAMED_SECTION.search(body)
            heading = None if named_section is None else named_section.group(1)
            for line in lines(body):
                named = self._line_items(line, tokens, family, document_id, heading)
                found.extend(
                    (number, part.strip(), self._clause_names_item(part, line, named, vendor_id))
                    for part in _SENTENCE_SPLIT.split(line)
                    if part.strip()
                )
        return found

    def stated_effective_date(self, document_id: str, section_number: str | None = None) -> datetime.date | None:
        """The effective date a document states for a section (D37: "the amendment's stated effective date").

        A section's own "With effect from <date>" comes first; else the
        document's "Effective date: <date>", "takes effect on <date>" or "with
        effect from <date>", the first in its text. None when it states none.
        """
        if section_number is not None:
            section = self.ledger.section(document_id, section_number)
            if section is not None:
                day = _date_after(col_text(section, "body", "kb.sections"), _SECTION_EFFECT)
                if day is not None:
                    return day
        return _date_after(
            col_text(self.ledger.documents_by_id[document_id], "full_text", "kb.documents"), _DOCUMENT_EFFECT
        )

    # Standing on a date.

    def vendor_documents(self, vendor_id: str) -> list[str]:
        """The vendor's documents (registered or not), sorted by id; read once per vendor."""
        if vendor_id not in self._vendor_documents:
            self._vendor_documents[vendor_id] = sorted(
                document_id
                for document_id, row in self.ledger.documents_by_id.items()
                if col_optional_text(row, "vendor_id", "kb.documents") == vendor_id
            )
        return list(self._vendor_documents[vendor_id])

    def policy_documents(self) -> list[str]:
        return sorted(
            document_id
            for document_id, row in self.ledger.documents_by_id.items()
            if col_text(row, "doc_kind", "kb.documents") == "payables_policy"
        )

    def standing(self, document_id: str, day: datetime.date) -> str:
        """governs, unregistered, not_countersigned, not_yet_effective, expired or superseded."""
        ledger = self.ledger
        entry = ledger.registry.get(document_id)
        if entry is None:
            return "unregistered"
        if not entry.countersigned:
            return "not_countersigned"
        if day < entry.effective_from:
            return "not_yet_effective"
        if entry.effective_to is not None and day >= entry.effective_to:
            return "expired"
        return "governs" if ledger.governs(document_id, day) else "superseded"

    def governing_replacements(self, vendor_id: str, day: datetime.date) -> list[Statement]:
        """The replacement statements of the vendor's amendments that govern on day (SPEC 3.4.3, P50)."""
        key = (vendor_id, day)
        if key not in self._replacements_on:
            self._replacements_on[key] = [
                statement
                for document_id in self.vendor_documents(vendor_id)
                if self.ledger.document_kind(document_id) == "amendment"
                and self.standing(document_id, day) == "governs"
                for statement in self.statements(document_id)
                if statement.kind == "replacement"
            ]
        return list(self._replacements_on[key])

    def standings(self, vendor_id: str, kinds: Iterable[str], day: datetime.date) -> list[Standing]:
        """Every statement of the vendor's documents of the given kinds, with how it stands on day.

        A governing amendment that replaces sections, item lines or every row
        of a governing document displaces that document's statements in the
        replaced scope: those stand as "replaced".
        """
        wanted = set(kinds)
        documents = self.vendor_documents(vendor_id)
        standing = {document_id: self.standing(document_id, day) for document_id in documents}
        replacements = self.governing_replacements(vendor_id, day)
        result: list[Standing] = []
        for document_id in documents:
            for statement in self.statements(document_id):
                if statement.kind not in wanted:
                    continue
                status = standing[document_id]
                if status == "governs" and any(_displaces(r, statement) for r in replacements):
                    status = "replaced"
                result.append(Standing(statement, status))
        return result

    def replaced_on(self, document_id: str, section_number: str, day: datetime.date) -> bool:
        """True when an amendment that governs on day replaces the whole section (SPEC 3.4.3, P50)."""
        vendor_id = self.ledger.document_vendor(document_id)
        if vendor_id is None:
            return False
        return any(
            document_id in statement.targets and section_number in statement.target_sections
            for statement in self.governing_replacements(vendor_id, day)
        )

    def line_replaced_on(
        self, document_id: str, section_number: str, item_id: str | None, day: datetime.date, term: str = "price"
    ) -> bool:
        """True when a governing amendment replaces the section, every row of the document, or the item's lines.

        A replacement of one kind of term only (a line's pack size) does not
        replace a term of another kind (its price).
        """
        vendor_id = self.ledger.document_vendor(document_id)
        if vendor_id is None:
            return False
        return any(
            document_id in statement.targets
            and statement.replaces_term(term)
            and (
                statement.all_rows
                or section_number in statement.target_sections
                or (item_id is not None and statement.item_id == item_id)
            )
            for statement in self.governing_replacements(vendor_id, day)
        )

    def term_section(self, document_id: str, kind: str, item_id: str | None) -> str | None:
        """The section of a document that states a term of a typed reference, or None when none or several do.

        price, tiers and pack name an item (its flat price, its tier table,
        its pack); payment, freight and tax name the topic. A payment-terms
        section that grants no discount states the term by its heading.
        """
        wanted = TERM_KINDS.get(kind, ())
        found = {
            statement.where.section_number
            for statement in self.statements(document_id)
            if statement.kind in wanted
            and (item_id is None or statement.item_id == item_id or self.family_covers(statement, item_id))
        }
        if not found and kind == "payment":
            found = {
                col_text(section, "section_number", "kb.sections")
                for section in self.ledger.sections_by_document.get(document_id, [])
                if "payment" in col_text(section, "heading", "kb.sections").casefold()
            }
        return next(iter(found)) if len(found) == 1 else None

    def replacement_of(
        self, document_id: str, section_number: str | None, item_id: str | None, kind: str | None, day: datetime.date
    ) -> tuple[str, str] | None:
        """The amendment text that replaces a term's line or section on day: (amendment, its section), or None.

        A governing amendment replaces the line when it replaces the section,
        every row of the document, or the item's lines there (P50); the term
        then resolves to the amendment's section that states the term, else
        to the section of its replacement clause. A replacement of one kind of
        term only (a line's pack size) replaces only that term.
        """
        vendor_id = self.ledger.document_vendor(document_id)
        if vendor_id is None:
            return None
        for statement in self.governing_replacements(vendor_id, day):
            if document_id not in statement.targets or not statement.replaces_term(kind):
                continue
            if not (
                statement.all_rows
                or (section_number is not None and section_number in statement.target_sections)
                or (item_id is not None and statement.item_id == item_id)
            ):
                continue
            amendment = statement.where.document_id
            section = None if kind is None else self.term_section(amendment, kind, item_id)
            return amendment, section or statement.where.section_number
        return None

    # Reference-search tags (the rule that corpus_manifest.json states; contract 6.1).

    def pricing_items(self, document_id: str, section: Row) -> frozenset[str]:
        """The items whose pricing tag a section carries under the tag rule.

        A section of a vendor document carries pricing:<item> when its heading
        or body names the item's number, description or vendor part number,
        and for every item of the vendor when it is a price section (Section 4
        or 4.x) of the master agreement. A section that replaces a schedule or
        a section by reference ("Replacement of ...") carries no tag.
        """
        key = (document_id, col_text(section, "section_number", "kb.sections"))
        if key not in self._pricing:
            self._pricing[key] = self._read_pricing_items(document_id, section)
        return self._pricing[key]

    def _read_pricing_items(self, document_id: str, section: Row) -> frozenset[str]:
        vendor_id = self.ledger.document_vendor(document_id)
        heading = col_text(section, "heading", "kb.sections")
        if vendor_id is None or heading.casefold().startswith("replacement of"):
            return frozenset()
        vendor_items = [item for owner, item in self.ledger.vendor_items if owner == vendor_id]
        number = col_text(section, "section_number", "kb.sections")
        if self.ledger.document_kind(document_id) == "master_agreement" and (number == "4" or number.startswith("4.")):
            return frozenset(vendor_items)
        text = f"{heading}\n{col_text(section, 'body', 'kb.sections')}"
        named: set[str] = set()
        for item_id in vendor_items:
            row = self.ledger.items_by_id[item_id]
            tokens = (col_text(row, "item_number", "erp.items"), self.ledger.part_number(vendor_id, item_id) or "")
            description = col_text(row, "description", "erp.items")
            if any(token and _mentions(text, token) for token in tokens) or _mentions_word(text, description):
                named.add(item_id)
        return frozenset(named)

    def search_tags(self, document_id: str, section: Row) -> frozenset[str]:
        """The tags the tag rule gives a section: pricing:<item number> and the topic of its heading.

        Topics: payment_terms (a heading on payment), delivery (on delivery or
        freight), tax (on tax), and "policy:" for every section of the
        payables policy, whose topic names the rule leaves to the generator.
        """
        heading = col_text(section, "heading", "kb.sections").casefold()
        tags = {f"pricing:{self.ledger.item_number(item)}" for item in self.pricing_items(document_id, section)}
        if self.ledger.document_kind(document_id) == "payables_policy":
            tags.add("policy:")
        elif self.ledger.document_vendor(document_id) is not None and not heading.startswith("replacement of"):
            if "payment" in heading:
                tags.add("payment_terms")
            if "delivery" in heading or "freight" in heading:
                tags.add("delivery")
            if "tax" in heading:
                tags.add("tax")
        return frozenset(tags)

    def family_covers(self, statement: Statement, item_id: str) -> bool:
        if statement.item_id is not None:
            return statement.item_id == item_id
        if statement.family is None:
            return False
        members = self._document_facts(statement.where.document_id).family_members.get(statement.family, set())
        return item_id in members

    # Policy.

    def policy_prefixes(self, day: datetime.date, vendor_id: str | None = None) -> list[str]:
        """The prefixes the governing policy's number normalization strips for a supplier (SPEC 3.4.3).

        A policy that lists its prefixes ("This policy lists three prefixes:
        PO, INV and the supplier's initials, which are the first three letters
        of the supplier's name in upper case"; "The listed prefixes are PO, INV
        and the supplier's initials (...), and no others") strips exactly
        those: the listed codes and the supplier's initials, the first N
        letters of the vendor's name in upper case (contract 11.4). A policy
        that strips the letters before the first digit, giving prefixes only as
        examples ("such as PO, INV or a supplier's initials"), gives
        [LEADING_LETTERS]; an older one that quotes its prefixes gives those.
        Without a governing policy on the date, every registered policy is read.
        """
        documents = [doc for doc in self.policy_documents() if self.ledger.governs(doc, day)]
        if not documents:
            documents = [doc for doc in self.policy_documents() if doc in self.ledger.registry]
        key = (tuple(documents), vendor_id)
        if key not in self._prefixes:
            self._prefixes[key] = self._read_prefixes(documents, vendor_id)
        return list(self._prefixes[key])

    def _read_prefixes(self, documents: Sequence[str], vendor_id: str | None) -> list[str]:
        """The prefixes that the given policy documents state for the supplier (policy_prefixes)."""
        bodies = [
            col_text(section, "body", "kb.sections")
            for document_id in documents
            for section in self._sections(document_id)
        ]
        for body in bodies:
            for clause in clauses(body):
                listed = self._listed_prefixes(clause, vendor_id)
                if listed is not None:
                    return listed
        prefixes: list[str] = []
        for body in bodies:
            normalized = " ".join(body.casefold().split())
            if "letters before the first digit" in normalized and not re.search(r"\blist(?:s|ed)\b", normalized):
                return [LEADING_LETTERS]
            for clause in clauses(body):
                if "prefix" not in clause.casefold():
                    continue
                quoted = _QUOTED.findall(clause)
                prefixes.extend(quoted if quoted else _CAPITALISED.findall(clause.split("prefix", 1)[-1]))
        return sorted(set(prefixes))

    def _listed_prefixes(self, clause: str, vendor_id: str | None) -> list[str] | None:
        """The prefixes a clause that lists them names, or None when the clause lists none.

        Each item of the list is a code in capitals ("PO", "INV") or the
        supplier's initials, whose length the clause states ("the first three
        letters of the supplier's name").
        """
        text = " ".join(clause.split())
        match = _LISTED_PREFIXES.search(text)
        if match is None:
            return None
        listing = _PARENTHESES.sub(" ", text[match.end() :])
        found: list[str] = []
        for part in re.split(r",|\band\b|\bor\b", listing):
            item = part.strip().rstrip(".;:").strip()
            if re.fullmatch(r"[A-Z]{1,6}", item):
                found.append(item)
            elif "initials" in item.casefold():
                letters = _INITIALS_LENGTH.search(text)
                count = None if letters is None else _number_word(letters.group(1))
                vendor = None if vendor_id is None else self.ledger.vendors_by_id.get(vendor_id)
                if count is not None and vendor is not None:
                    name = col_text(vendor, "name", "erp.vendors")
                    found.append("".join(character for character in name if character.isalpha())[:count].upper())
        return sorted(set(found))

    def policy_sections(self, keywords: Sequence[str], day: datetime.date) -> list[SectionRef]:
        """The sections of the governing payables policy whose heading holds every keyword."""
        found: list[SectionRef] = []
        for document_id in self.policy_documents():
            if not self.ledger.governs(document_id, day):
                continue
            version = col_text(self.ledger.documents_by_id[document_id], "version_hash", "kb.documents")
            for section in self.ledger.sections_by_document.get(document_id, []):
                heading = col_text(section, "heading", "kb.sections").casefold()
                if all(keyword in heading for keyword in keywords):
                    found.append(SectionRef(document_id, version, col_text(section, "section_number", "kb.sections")))
        return found


def _displaces(replacement: Statement, statement: Statement) -> bool:
    if statement.where.document_id not in replacement.targets or not replacement.replaces_kind(statement.kind):
        return False
    if replacement.all_rows or statement.where.section_number in replacement.target_sections:
        return True
    return replacement.item_id is not None and replacement.item_id == statement.item_id


def parse_stated_date(text: str) -> datetime.date | None:
    """A date written at the start of text: 2026-04-11 or 11 April 2026; None when none is written there."""
    match = _STATED_DATE.match(text)
    if match is None:
        return None
    try:
        if match.group(1):
            return datetime.date.fromisoformat(match.group(1))
        month = _MONTH_NAMES.index(match.group(3).casefold()) + 1
        return datetime.date(int(match.group(4)), month, int(match.group(2)))
    except ValueError:
        return None


def _date_after(text: str, lead: re.Pattern[str]) -> datetime.date | None:
    """The date written right after the first phrase of the lead pattern that a date follows, or None."""
    for match in lead.finditer(text):
        day = parse_stated_date(text[match.end() :])
        if day is not None:
            return day
    return None


def factor_statements(text: str, units: Iterable[str]) -> list[tuple[str, int, str, str]]:
    """Every unit conversion a text states in the corpus phrasings, between two of the given unit codes.

    The phrasings are those of contract text ("one CS holds 9 EA", "One case
    (CS) holds six (6) units (EA)", "supplied in boxes (BX) of 20 EA", "10 EA
    per PK"); each finding is (bigger unit, factor, smaller unit, the phrase as
    written). Only codes of the world's units count, so a currency ("USD per
    EA") or a part-number fragment is never read as a unit (SPEC 3.4.2: the
    text of an invoice establishes no factor, and no invoice states one).
    """
    known = {unit.casefold() for unit in units}
    found: list[tuple[str, int, str, str]] = []
    for pattern, order in (
        (_CONVERSION_ONE, (0, 1, 2)),
        (_CONVERSION_SUPPLIED, (0, 1, 2)),
        (_CONVERSION_PER, (2, 0, 1)),
    ):
        for match in pattern.finditer(text):
            groups = match.groups()
            bigger, factor, smaller = (groups[index] for index in order)
            if factor.isdigit() and bigger != smaller and bigger.casefold() in known and smaller.casefold() in known:
                found.append((bigger, int(factor), smaller, " ".join(match.group(0).split())))
    return found


def _band(clause: str) -> int | None:
    """The lower bound of a quantity band the clause states, or None."""
    match = _BAND_RANGE.search(clause)
    if match is not None:
        return _number(match.group(1) or match.group(3))
    match = _BAND_OPEN.search(clause)
    return None if match is None else _number(match.group(1))


def _cents(amount: str) -> int:
    return int(Decimal(amount.replace(",", "")) * 100)


def _first_keyword(text: str, choices: Sequence[tuple[str, str]]) -> str | None:
    positions = [(text.find(word), value) for word, value in choices if word in text]
    return min(positions)[1] if positions else None


def _counted_scope(
    body: str, item_id: str, tokens: dict[str, str], families: set[str], old_forms: bool = True
) -> tuple[str | None, tuple[str, ...], str | None]:
    """The counted scope of a tier table (contract 11.6, D46): (as written, items it counts, product group it counts).

    "the covered Products" counts the table's own item in worlds before
    generator 0.4.0 and names nothing in later worlds (contract 11.7, D58);
    "item <number>" and "line <X-k>" count the item that the token names
    (a line through the definition of its reference); "the Products of the
    product group <group>" counts that product group, matched in any letter
    case. A scope that names no item or product group of the world keeps
    only its text. A table that states no scope gives (None, (), None).
    """
    match = _COUNTED_SCOPE.search(" ".join(body.split()))
    if match is None:
        return None, (), None
    written = " ".join(match.group(0).split()[2:-1])
    if match.group("covered"):
        return written, ((item_id,) if old_forms else ()), None
    token = match.group("item") or match.group("line")
    if token is not None:
        named = tokens.get(token)
        return written, (() if named is None else (named,)), None
    stated = match.group("group").strip().strip("\"'").strip()
    group = next((name for name in sorted(families) if name.casefold() == stated.casefold()), None)
    return written, (), group


def _tier(
    where: SectionRef,
    item_id: str,
    bands: Sequence[tuple[int, int]],
    units: set[str],
    body: str,
    tokens: dict[str, str] | None = None,
    families: set[str] | None = None,
    old_forms: bool = True,
) -> Statement:
    """A tier table: bands, unit, period, counting rule, pricing rule and counted scope, as the section states them.

    The netting of returns under the invoiced counting rule: the quantities
    that credit memos for returns credit (contract 11.6, D46), read only in
    worlds before generator 0.4.0, and the quantities returned against the
    order lines the counted invoices bill (contract 11.7, D60).
    """
    scope, scope_items, scope_group = _counted_scope(body, item_id, tokens or {}, families or set(), old_forms)
    text = " ".join(body.casefold().split())
    if "received" in text or "receipt" in text:
        counting: str | None = "receipts"
    elif "invoiced" in text or "billed" in text:
        counting = "invoiced"
    else:
        counting = None
    through: str | None = None
    if "up to and including the invoice date" in text or "on or before the invoice date" in text:
        through = "invoice_date"
    elif "before the invoice date" in text:
        through = "before_invoice_date"
    if any(phrase in text for phrase in ("incremental", "priced in parts", "tier in which its count falls")):
        pricing: str | None = "incremental"
    elif any(phrase in text for phrase in ("all units", "every unit", "at the band reached")):
        pricing = "all_units"
    else:
        pricing = None
    return Statement(
        "tier",
        where,
        item_id=item_id,
        bands=tuple(sorted(bands)),
        uom=next(iter(units)) if len(units) == 1 else None,
        period=_first_keyword(
            text, (("calendar quarter", "quarter"), ("calendar year", "year"), ("contract year", "contract_year"))
        ),
        counting=counting,
        pricing=pricing,
        excludes_own_line="other purchase-order lines" in text or "other purchase order lines" in text,
        count_through=through,
        scope=scope,
        scope_items=scope_items,
        scope_group=scope_group,
        nets_credited_returns=old_forms and counting == "invoiced" and _CREDITED_RETURNS.search(text) is not None,
        nets_returned_quantities=counting == "invoiced" and _RETURNED_NETTING.search(text) is not None,
    )


def _payment_terms(parts: Sequence[str], body: str, where: SectionRef) -> Statement | None:
    """The discount a section grants: rate, window, basis, base and net term (SPEC 6.7, 3.4.3 Dates)."""
    for clause in parts:
        text = " ".join(clause.split())
        lowered = text.casefold()
        if "discount" not in lowered and "deduct" not in lowered:
            continue
        rate = _PERCENT.search(text)
        window = _WINDOW.search(text)
        if rate is None or window is None:
            continue
        return Statement(
            "terms",
            where,
            rate=Decimal(rate.group(1)),
            window_days=int(window.group(1)),
            basis=_discount_basis(text[window.end() :]),
            base=_discount_base(text[rate.end() :], body),
            net_days=_net_days(parts),
        )
    return None


def _discount_basis(after_window: str) -> str | None:
    """The date a discount window counts from: the words right after "within N days", up to the next comma."""
    span = re.split(r",|;|\band otherwise\b|\bif\b|\bwhen\b", after_window, maxsplit=1)[0]
    receipt = _RECEIPT_BASIS.search(span)
    invoice = _INVOICE_DATE_BASIS.search(span)
    if receipt is not None and (invoice is None or receipt.start() < invoice.start()):
        return "received_date"
    if invoice is not None:
        return "invoice_date"
    return None


def _discount_base(after_rate: str, body: str) -> str | None:
    """The amount a discount is computed on: the object of the rate, else what the section says of the base."""
    head = after_rate.lstrip(") ").casefold()
    if re.match(r"of\s+the\s+(?:merchandise\s+value|goods)", head):
        return "goods"
    if re.match(r"of\s+the\s+(?:invoice\s+)?total\b", head):
        return "total"
    section = " ".join(body.casefold().split())
    if any(phrase in section for phrase in ("goods only", "merchandise value", "goods lines", "goods amount")) or (
        re.search(r"discount[^.]*exclud", section) is not None
    ):
        return "goods"
    if "invoice total" in section:
        return "total"
    return None


def _net_days(parts: Sequence[str]) -> int | None:
    """The net term: an explicit "net N" first, else the due date of a clause that grants no discount."""
    for clause in parts:
        match = _NET_EXPLICIT.search(clause)
        if match is not None:
            return int(match.group(1) or match.group(2))
    for clause in parts:
        match = None if _PERCENT.search(clause) else _NET_DUE.search(clause)
        if match is not None:
            return int(match.group(1) or match.group(2))
    return None


def _charge_terms(
    parts: Sequence[str], where: SectionRef, item_clauses: frozenset[str] = frozenset(), old_forms: bool = True
) -> list[Statement]:
    """At most one freight rule and one tax rule for the section, from its clauses.

    A clause that names an item (item_clauses: a price row whose description
    says "shipping", for example, whatever vendor sells the item; ruling D76
    (i), Corpus._clause_names_item) states no charge rule. A section whose
    clauses about a charge hold a rule SPEC does not define states the
    unclassified rule for that charge, with the clauses' text. A billable-below
    rule absorbs the not-billable clauses that state its other side; a plain
    billable clause beside it is a second rule, which the evaluator reports.
    In a world of generator 0.4.0 or later (old_forms false) a clause is
    also unclassified when charge_form_problem names a problem of it: a
    billable clause that is not one of the four forms of D50, or a clause
    that needs a fact the world does not hold (contract 11.7).
    """
    found: list[Statement] = []
    for kind in ("freight", "tax"):
        rules: list[tuple[str, int | None, str]] = []
        for clause in parts:
            if clause in item_clauses or _charge_subject(clause) != kind:
                continue
            stated = _charge_rule(clause, kind)
            if stated is not None and not old_forms and charge_form_problem(clause, kind) is not None:
                stated = (UNCLASSIFIED, None)
            if stated is not None:
                rules.append((*stated, " ".join(clause.split())))
        names = {name for name, _threshold, _text in rules}
        unclassified = [text for name, _threshold, text in rules if name == UNCLASSIFIED]
        conditional = sorted({threshold for name, threshold, _text in rules if name == "billable_below"}, key=repr)
        if not unclassified and not conditional and "other_side" in names:
            # "At or above that value" with no value stated before it: a rule that cannot be read.
            unclassified = [text for name, _threshold, text in rules if name == "other_side"]
        if unclassified:
            found.append(Statement(kind, where, rule=UNCLASSIFIED, text=" | ".join(unclassified)))
            continue
        if conditional:
            found.extend(Statement(kind, where, rule="billable_below", threshold_cents=value) for value in conditional)
            if "billable" in names:
                found.append(Statement(kind, where, rule="billable"))
            continue
        found.extend(Statement(kind, where, rule=name) for name in sorted(names))
    return found


def normal_clause(clause: str, names: Sequence[str]) -> str:
    """A clause in the normal form of KNOWN_BOILERPLATE (ruling D79).

    White space collapsed, every name of the world (Corpus.world_names,
    longest first) as "@", every number (digits, with inner commas or
    periods) as "#", and no final period, colon or semicolon.
    """
    text = " ".join(clause.split())
    for name in names:
        if name in text:
            text = text.replace(name, "@")
    return _NUMBER_RUN.sub("#", text).rstrip(".:; ")


def known_boilerplate(clause: str, names: Sequence[str]) -> bool:
    """Whether a clause is one of the known boilerplate sentences of the corpus, in full (ruling D79)."""
    text = normal_clause(clause, names)
    return any(pattern.fullmatch(text) for pattern in KNOWN_BOILERPLATE)


def states_recognised_term(clause: str) -> bool:
    """Whether a clause states a recognised term of a price or terms section (ruling D79).

    _RECOGNISED_TERM: an amount of money, a table row, a tier table's lines
    (its item, period, counted quantity, pricing rule and bands), a pack, a
    payment term, a freight or tax term, a replacement or restatement, a
    pointer to governing text, a definition, a schedule line ("line C-2")
    or an effective date.
    """
    return _RECOGNISED_TERM.search(clause) is not None


def outside_fact_phrase(clause: str, names: Sequence[str]) -> str | None:
    """The phrase of OUTSIDE_FACT_PHRASES that a clause uses outside the names of the world, or None (D50, D79).

    A known boilerplate sentence uses none (a price list "published for
    information", which forms part of no agreement).
    """
    match = OUTSIDE_FACT_PHRASES.search(clause)
    if match is None or known_boilerplate(clause, names):
        return None
    match = OUTSIDE_FACT_PHRASES.search(normal_clause(clause, names))
    return None if match is None else " ".join(match.group(0).split())


def reads_old_forms(manifest: Mapping[str, object]) -> bool:
    """Whether the corpus and memory forms that wave D retired are read in the world (contract 11.7, D58).

    loader.reads_old_forms decides for every manifest that records a
    generator version: only a version before 0.4.0 reads them, and a version
    that cannot be read does not. A manifest that records no version at all
    (generator_version absent or null: the checker's own test doubles; a
    generated manifest without one is C-03's finding) is read as before.
    """
    return manifest.get("generator_version") is None or loader_reads_old_forms(manifest)


def is_billable_form(clause: str, kind: str) -> bool:
    """Whether a clause is one of the two billable forms of its charge (contract 11.7, D50), exactly.

    The clause is compared without a leading "Row N:", without its final
    period and with its first letter in capitals, so a form that follows a
    semicolon still reads; any other difference, an added word included,
    makes it another clause.
    """
    text = _ROW_PREFIX.sub("", " ".join(clause.split())).rstrip(".").rstrip()
    return text[:1].upper() + text[1:] in BILLABLE_FORMS.get(kind, ())


def charge_form_problem(clause: str, kind: str) -> str | None:
    """What makes a clause about a freight or tax charge unreadable under D50 (contract 11.7), or None.

    Judged only for a clause that states a rule (_charge_rule; a pointer
    states none): a phrase that makes billability or the amount depend on a
    fact the world does not hold (a law, a cost, a market, prevailing,
    reasonable or customary charges, an applicable or current rate, and
    ruling D79's index, publication, adjustment, escalation, surcharge and
    exchange-rate wording), a rate the clause names without stating it, and
    a clause the reader takes as billable that is not one of the four
    billable forms. In a world of generator 0.4.0 or later such a clause is
    read as unclassified.
    """
    stated = _charge_rule(clause, kind)
    if stated is None:
        return None
    text = " ".join(clause.split())
    outside = _OUTSIDE_FACT.search(text)
    if outside is not None:
        return f"it needs a fact the world does not hold ({' '.join(outside.group(0).split())})"
    if _UNSTATED_RATE.search(text) and not _PERCENT.search(text):
        return "it names a rate that it does not state"
    if stated[0] == "billable" and not is_billable_form(clause, kind):
        return "it reads as billable but is not one of the four billable forms"
    return None


def charge_subject(clause: str) -> str | None:
    """freight or tax when the clause is about that charge (the reading of the freight and tax rules), else None."""
    return _charge_subject(clause)


def _charge_subject(clause: str) -> str | None:
    """freight or tax when the clause, outside its parenthesised asides, is about that charge; None otherwise."""
    lowered = clause.casefold()
    if "discount" in lowered or "deduct" in lowered:
        return None
    outside = _PARENTHESES.sub(" ", clause)
    if _FREIGHT_SUBJECT.search(outside):
        return "freight"
    if _TAX_SUBJECT.search(outside):
        return "tax"
    return None


def _charge_rule(clause: str, kind: str) -> tuple[str, int | None] | None:
    """The rule one clause about a charge states, or None when it states none (a pointer, no billing words).

    billable, not_billable, billable_below (freight, with the order value),
    other_side (the "at or above that value" side of a billable-below rule),
    or unclassified (a rule SPEC does not define).

    A clause that names the governing text ("governed by", "governs") is a
    pointer and states no rule. A clause reads as billable or not billable
    only when it states the rule without a qualifier (_QUALIFIERS: "only"
    outside the billable-below form, "except", "unless", "if", "when", a
    percentage, "half", "part", "portion", "share"); a negated inclusion or
    exemption ("not included in the prices", "not exempt") is stripped before
    the not-billable phrases are matched and leaves the clause unclassified;
    so do a cap and any amount outside the billable-below form.
    """
    lowered = " ".join(clause.casefold().split())
    outside = " ".join(_PARENTHESES.sub(" ", clause).casefold().split())
    if _POINTER_ONLY.search(outside):
        return None
    stripped = _NEGATED_INCLUSION.sub(" ", lowered)
    negated = stripped != lowered
    negative = (
        any(phrase in stripped for phrase in _NOT_BILLABLE)
        or _NO_CHARGE.search(stripped) is not None
        or _TAX_DOES_NOT_APPLY.search(stripped) is not None
        or _INCLUSION_PART.search(stripped) is not None
    )
    # "no freight charge may be invoiced" holds "may be invoiced": the billable phrases are read outside negations.
    affirmed = _TAX_DOES_NOT_APPLY.sub(" ", _NO_CHARGE.sub(" ", stripped))
    for phrase in _NOT_BILLABLE:
        affirmed = affirmed.replace(phrase, " ")
    positive = any(phrase in affirmed for phrase in _BILLABLE)
    amounts = money_amounts(clause)
    if not (negated or negative or positive or amounts or _CHARGE_RULE_WORDS.search(outside)):
        return None
    if any(phrase in lowered for phrase in _CAP):
        return UNCLASSIFIED, None
    if kind == "freight" and not negated:
        below = _BELOW_FORM_QUALIFIER.search(lowered) is not None and "merchandise value" in lowered
        if amounts and positive and below and any(word in lowered for word in _BELOW):
            # The form's own "only when" or "only for" is no qualifier; any other qualifier leaves it unclassified.
            if _QUALIFIERS.search(_BELOW_FORM_QUALIFIER.sub(" ", outside)):
                return UNCLASSIFIED, None
            return "billable_below", amounts[0]
        if any(phrase in lowered for phrase in _AT_OR_ABOVE) and (negative or "free of" in lowered):
            if _QUALIFIERS.search(outside):
                return UNCLASSIFIED, None
            return ("billable_below", amounts[0]) if amounts else ("other_side", None)
    if negated or amounts:
        return UNCLASSIFIED, None
    if _QUALIFIERS.search(_INCLUSION_PART.sub(" ", lowered)):
        return UNCLASSIFIED, None
    if negative and not positive:
        return "not_billable", None
    if positive and not negative:
        return "billable", None
    return UNCLASSIFIED, None


def _conversions(
    line: str, named: set[str], families: set[str], where: SectionRef, pack_cell: str | None = None
) -> list[Statement]:
    """Unit conversions a line states, for the item it names or an item family it names."""
    found: list[Statement] = []
    text = pack_cell if pack_cell is not None else line
    for pattern, order in (
        (_CONVERSION_ONE, (0, 1, 2)),
        (_CONVERSION_SUPPLIED, (0, 1, 2)),
        (_CONVERSION_PER, (2, 0, 1)),
    ):
        for match in pattern.finditer(text):
            groups = match.groups()
            bigger, factor, smaller = (groups[index] for index in order)
            if not factor.isdigit() or bigger == smaller:
                continue
            family = next((name for name in sorted(families) if _mentions_word(line, name)), None)
            targets: list[str | None] = [*sorted(named)] if named else ([None] if family else [])
            for item in targets:
                found.append(
                    Statement(
                        "conversion",
                        where,
                        item_id=item,
                        from_uom=bigger,
                        to_uom=smaller,
                        factor=int(factor),
                        family=None if item else family,
                    )
                )
    return found
