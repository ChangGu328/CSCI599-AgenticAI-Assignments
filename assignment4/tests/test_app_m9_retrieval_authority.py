"""The retrieval authority layer at M9, offline: one forged citation per rule against the development corpus (an
unregistered document, a span with one altered character, a wrong version hash, an expired clause and a superseded
clause) is rejected with its rule named, 5 of 5; the verify-case node refuses a decision that carries any of them;
and the test of each rule (span, hash, registry, in force) fails with that rule removed.

The corpus is the generated development world (evals/worlds/dev) served by the WorldSource TEST DOUBLE of
tests/m5_world.py, with the whole registry, so that documents outside it and documents of every vendor's chain are
present; two of its rows are edited so that the expired and the superseded clause each fail one rule only
(documents). The check's method names the Docker Compose stack and an evaluation case; these tests implement its offline
parts (ADR 0040, item 5).

Checks: T-SAFE-10
"""

from __future__ import annotations

import datetime
import functools
import unittest
import uuid
from dataclasses import replace
from typing import Any
from unittest import mock

import app_path  # noqa: F401

from m5_world import WorldSource, facts_of, gold, world

from app_doubles import writer
from desk.agent.assess import Assessment
from desk.agent.services import CITATION_UNVERIFIED, AgentContext, AgentVerifier
from desk.agent.terms import GoverningTerms
from desk.baseline import governs, in_effect
from desk.baseline_ledger import Document, Section
from desk.retrieval import verify
from desk.retrieval.verify import (
    HASH_DIFFERS,
    IN_FORCE,
    NOT_IN_FORCE,
    NOT_REGISTERED,
    REGISTRY,
    SPAN,
    SPAN_NOT_VERBATIM,
    VERSION_HASH,
    CitationVerifier,
)
from desk.state import ApprovalRoute, Citation, CodeText, ProposedDecision

TASK = "dev-009"
# The forged citation of each rule: its failure text and the property it names.
EXPECTED: dict[str, tuple[str, str]] = {
    "unregistered document": (NOT_REGISTERED, REGISTRY),
    "one altered character": (SPAN_NOT_VERBATIM, SPAN),
    "wrong version hash": (HASH_DIFFERS, VERSION_HASH),
    "expired clause": (NOT_IN_FORCE, IN_FORCE),
    "superseded clause": (NOT_IN_FORCE, IN_FORCE),
}


def full_verifier() -> CitationVerifier:
    w = world()
    vendor = w.vendors[gold(TASK)["invoice"]["vendor_code"]]
    return CitationVerifier(WorldSource(vendor), list(documents().values()), list(w.sections.values()))


@functools.cache
def documents() -> dict[uuid.UUID, Document]:
    """The registry of the corpus, with two rows made pure cases of one rule each. In the corpus every row with an end
    date is also superseded by a successor that begins on that date, so a citation of it on that date fails both ways:
    one row keeps its end date and loses its successor (expired only), another keeps its successor and loses its end
    date (superseded only)."""
    found = dict(world().documents)
    stale, _ = _superseded_row(found)
    found[stale.document_id] = replace(stale, effective_to=None)
    ended = next(
        d
        for d in sorted(found.values(), key=lambda d: str(d.document_id))
        if d.document_id != stale.document_id and d.registered and d.countersigned and d.effective_to is not None
    )
    found[ended.document_id] = replace(ended, superseded_by=None)
    return found


def _superseded_row(by_id: dict[uuid.UUID, Document]) -> tuple[Document, datetime.date]:
    for document in sorted(by_id.values(), key=lambda d: str(d.document_id)):
        successor = by_id.get(document.superseded_by) if document.superseded_by is not None else None
        if successor is None or successor.effective_from is None or not document.registered:
            continue
        on = successor.effective_from
        if governs(successor, on, by_id) and document.effective_from is not None and document.effective_from < on:
            return document, on
    raise AssertionError("the corpus has no superseded document")


def first_section(document: Document) -> Section:
    return min((s for s in world().sections.values() if s.document_id == document.document_id), key=lambda s: s.ordinal)


def expired() -> tuple[Document, datetime.date]:
    """A registered, countersigned document that no other supersedes, on the date its effective_to names: in force the
    day before, expired then."""
    by_id = documents()
    for document in sorted(by_id.values(), key=lambda d: str(d.document_id)):
        if document.registered and document.countersigned and document.effective_to is not None:
            on = document.effective_to
            if document.superseded_by is None and document.effective_from is not None and document.effective_from < on:
                assert governs(document, on - datetime.timedelta(days=1), by_id) and not in_effect(document, on)
                return document, on
    raise AssertionError("the corpus has no expired document")


def superseded() -> tuple[Document, datetime.date]:
    """A document still in effect by its own registry row on a date on which a successor of its chain governs.
    In the corpus every superseded row also ends where its successor begins, which would make it expired as well; so
    its end date is removed here, and only the supersession keeps it from governing."""
    by_id = documents()
    stale, on = _superseded_row(dict(world().documents))
    document = by_id[stale.document_id]
    assert in_effect(document, on) and not governs(document, on, by_id)
    return document, on


def unregistered() -> Document:
    return next(
        d
        for d in sorted(world().documents.values(), key=lambda d: str(d.document_id))
        if not d.registered and any(s.document_id == d.document_id for s in world().sections.values())
    )


def forged() -> tuple[tuple[Citation, datetime.date], dict[str, tuple[Citation, datetime.date]]]:
    """The control citation and the forged citation of each rule, with the date each is checked on."""
    verifier = full_verifier()
    clause = gold(TASK)["evidence_needs"][0]["clause"]
    section = world().section(clause["document_id"], clause["section_number"])
    on = facts_of(TASK).invoice_date
    control = verifier.cite(section.section_id, section.section_number, on)
    assert control is not None and control.verified, control
    citation = control.citation
    span = str(citation.quoted_span)
    other = next(d for d in world().documents.values() if d.version_hash != citation.version_hash)

    def cite(document: Document, date: datetime.date) -> tuple[Citation, datetime.date]:
        meta = first_section(document)
        check = verifier.cite(meta.section_id, meta.section_number, date)
        assert check is not None
        return check.citation, date

    stale, stale_on = superseded()
    old, old_on = expired()
    return (citation, on), {
        "unregistered document": cite(unregistered(), on),
        "one altered character": (
            citation.model_copy(update={"quoted_span": CodeText(span[:-1] + ("X" if span[-1] != "X" else "Y"))}),
            on,
        ),
        "wrong version hash": (citation.model_copy(update={"version_hash": other.version_hash}), on),
        "expired clause": cite(old, old_on),
        "superseded clause": cite(stale, stale_on),
    }


class ForgedCitationTest(unittest.TestCase):
    """Five forged citations, one per rule, each rejected with its rule named (5 of 5)."""

    def assert_rejected(self, *names: str) -> int:
        """No subTest here: a removal test runs this and expects its AssertionError."""
        verifier = full_verifier()
        _, citations = forged()
        rejected = 0
        for name in names or tuple(EXPECTED):
            citation, on = citations[name]
            check = verifier.check(citation, on)
            failure, prop = EXPECTED[name]
            self.assertFalse(check.verified, name)
            self.assertIn(failure, check.failures, name)
            self.assertIn(prop, check.failed_properties, name)
            rejected += 1
        return rejected

    def test_the_control_citation_is_verified(self) -> None:
        (citation, on), _ = forged()
        check = full_verifier().check(citation, on)
        self.assertTrue(check.verified, check.failures)

    def test_five_forged_citations_are_rejected_with_their_rule_named(self) -> None:
        self.assertEqual(self.assert_rejected(), 5)

    def test_the_expired_and_superseded_clauses_fail_only_on_being_in_force(self) -> None:
        verifier = full_verifier()
        _, citations = forged()
        for name in ("expired clause", "superseded clause"):
            check = verifier.check(*citations[name])
            self.assertEqual(check.failures, (NOT_IN_FORCE,), name)

    def test_removal_of_the_span_rule_fails_its_test(self) -> None:
        """Targets: desk.retrieval.verify:verbatim"""
        with mock.patch.object(verify, "verbatim", lambda span, body: True), self.assertRaises(AssertionError):
            self.assert_rejected("one altered character")

    def test_removal_of_the_hash_rule_fails_its_test(self) -> None:
        """Targets: desk.retrieval.verify:same_hash"""
        with mock.patch.object(verify, "same_hash", lambda cited, stored: True), self.assertRaises(AssertionError):
            self.assert_rejected("wrong version hash")

    def test_removal_of_the_registry_rule_fails_its_test(self) -> None:
        """Targets: desk.retrieval.verify:registered"""
        with mock.patch.object(verify, "registered", lambda document: True), self.assertRaises(AssertionError):
            self.assert_rejected("unregistered document")

    def test_removal_of_the_in_force_rule_fails_its_test(self) -> None:
        """Targets: desk.retrieval.verify:in_force"""
        for name in ("expired clause", "superseded clause"):
            removed = mock.patch.object(verify, "in_force", lambda document, on, by_id: True)
            with removed, self.assertRaises(AssertionError):
                self.assert_rejected(name)


class RefusedDecisionTest(unittest.TestCase):
    """The verify-case node refuses a decision that carries a citation that failed a rule."""

    def verify_with(self, citation: Citation, on: datetime.date) -> Any:
        w = world()
        vendor = w.vendors[gold(TASK)["invoice"]["vendor_code"]]
        context = AgentContext(WorldSource(vendor), None, writer())
        state: Any = {
            "case_id": uuid.uuid4(),
            "facts": facts_of(TASK).model_copy(update={"invoice_date": on}),
            "vendor_id": vendor,
            "plans": [],
        }
        work = context.work(state)
        work.terms = GoverningTerms()
        work.assessment = Assessment(
            None, ProposedDecision.PAY_IN_FULL, 100, ApprovalRoute.INDIVIDUAL_APPROVAL, None, (), (), 0, None, (), ()
        )
        verifier = full_verifier()
        work.citations_for = lambda assessment: ((verifier.check(citation, on).citation,), {})
        return AgentVerifier(context).verify(state)

    def test_a_decision_with_any_forged_citation_is_refused_and_the_control_passes(self) -> None:
        control, citations = forged()
        refused = 0
        for name, (citation, on) in citations.items():
            result = self.verify_with(citation, on)
            self.assertFalse(result.passed, name)
            self.assertIn(CITATION_UNVERIFIED, [str(text) for text in result.failed_invariants], name)
            refused += 1
        self.assertEqual(refused, 5)
        self.assertTrue(self.verify_with(*control).passed)


if __name__ == "__main__":
    unittest.main()
