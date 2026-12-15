"""Matcher tests against a fake in-memory registry."""

from __future__ import annotations

import pytest

from qatlas_match.matcher import PaperRow, match_one
from qatlas_match.normalize import ascii_tokens


class FakeDB:
    """In-memory MatchDatabase mirroring the SQL semantics of db.py."""

    def __init__(self, papers: list[PaperRow], identities: dict[str, str] | None = None):
        self.papers = {p.paper_id: p for p in papers}
        self.identities = identities or {}

    def paper_by_id(self, paper_id):
        return self.papers.get(paper_id)

    def paper_by_doi(self, doi):
        return next((p for p in self.papers.values() if p.doi == doi), None)

    def paper_by_arxiv(self, arxiv_bare):
        return next((p for p in self.papers.values() if p.arxiv_id == arxiv_bare), None)

    def paper_by_openalex_ci(self, openalex):
        return next(
            (p for p in self.papers.values() if p.openalex_id.lower() == openalex.strip().lower()),
            None,
        )

    def identity_owner(self, identity_key):
        return self.identities.get(identity_key)

    def healthy(self) -> bool:
        return True

    def papers_by_title_tokens(self, raw_title, sorted_ascii_tokens, limit):
        hits = []
        for p in self.papers.values():
            if p.title is None:
                continue
            if p.title.strip().lower() == raw_title.strip().lower() or sorted(
                ascii_tokens(p.title)
            ) == sorted_ascii_tokens:
                hits.append(p)
        hits.sort(key=lambda p: p.paper_id)
        return hits[:limit], len(hits) > limit


P1 = PaperRow(
    paper_id="qa_01aaaaaaaaaaaaaaaaaaaaaaaa",
    arxiv_id="2401.12345",
    doi="10.1103/physrevlett.123.070501",
    openalex_id="W2741809807",
    title="Quantum Error Correction for Beginners",
    authors=["Michael A. Nielsen", "Isaac L. Chuang"],
    year=2010,
    status="ready",
    has_md=True,
)
# Same words as P1's title in a different order -> ambiguity case.
P2 = PaperRow(
    paper_id="qa_01bbbbbbbbbbbbbbbbbbbbbbbb",
    doi="10.1234/duplicate-title",
    title="Beginners for Correction Error Quantum",
    authors=["Bob Smith"],
    year=2011,
    status="ready",
)
# Uniquely-titled paper for the exact-title tests.
P3 = PaperRow(
    paper_id="qa_01dddddddddddddddddddddddd",
    arxiv_id="quant-ph/9508027",
    title="Surface Codes for Practical Quantum Computing",
    authors=["Austin G. Fowler"],
    year=2012,
    status="ready",
)
# A merged loser: keeps the UNIQUE columns but points at P1.
P_LOSER = PaperRow(
    paper_id="qa_01cccccccccccccccccccccccc",
    doi="10.5555/merged-away",
    arxiv_id="quant-ph/9508027",
    title="Merged Away",
    status="merged_into:qa_01aaaaaaaaaaaaaaaaaaaaaaaa",
)
# Two-hop merge chain: CHAIN_MID -> CHAIN_TOP (survivor).
CHAIN_TOP = PaperRow(paper_id="qa_top0000000000000000000000top", title="Top", status="ready")
CHAIN_MID = PaperRow(
    paper_id="qa_mid0000000000000000000000mid",
    doi="10.6666/mid",
    status="merged_into:qa_top0000000000000000000000top",
)


@pytest.fixture()
def db():
    return FakeDB(
        [P1, P2, P3, P_LOSER, CHAIN_TOP, CHAIN_MID],
        identities={
            "doi:10.1103/physrevlett.123.070501": P1.paper_id,
            "arxiv:2401.12345": P1.paper_id,
            "doi:10.6666/mid": CHAIN_MID.paper_id,
        },
    )


class TestIdentifierKinds:
    def test_qatlas_id_exact(self, db):
        out = match_one(db, " qa_01AAAAAAAAAAAAAAAAAAAAAAAA ")
        assert out.matched and out.qatlas_id == P1.paper_id
        assert out.method == "qatlas_id_exact"
        assert out.paper.title == P1.title

    def test_qatlas_id_miss(self, db):
        out = match_one(db, "qa_01zzzzzzzzzzzzzzzzzzzzzzzz")
        assert not out.matched

    def test_doi_via_identity(self, db):
        out = match_one(db, "https://doi.org/10.1103/PhysRevLett.123.070501")
        assert out.kind == "url" and out.matched
        assert out.qatlas_id == P1.paper_id
        assert out.method == "url_doi_exact"

    def test_doi_bare(self, db):
        out = match_one(db, "10.1103/PhysRevLett.123.070501")
        assert out.matched and out.method == "doi_exact"
        assert out.normalized == "10.1103/physrevlett.123.070501"

    def test_doi_malformed_is_no_match_not_crash(self, db):
        out = match_one(db, "10.noslash", kind="doi")
        assert not out.matched
        assert "well-formed DOI" in out.reason

    def test_arxiv_with_prefix_and_version(self, db):
        out = match_one(db, "arXiv:2401.12345v3")
        assert out.matched and out.qatlas_id == P1.paper_id
        assert out.method == "arxiv_exact"
        assert out.normalized == "2401.12345"

    def test_arxiv_url(self, db):
        out = match_one(db, "https://arxiv.org/abs/2401.12345v2")
        assert out.kind == "url" and out.matched
        assert out.method == "url_arxiv_exact"
        assert out.qatlas_id == P1.paper_id

    def test_openalex_case_insensitive(self, db):
        out = match_one(db, "w2741809807")
        assert out.matched and out.method == "openalex_exact"
        assert out.qatlas_id == P1.paper_id

    def test_openalex_url(self, db):
        out = match_one(db, "https://openalex.org/W2741809807")
        assert out.matched and out.method == "url_openalex_exact"


class TestMergedPapers:
    def test_doi_column_on_loser_resolves_to_survivor(self, db):
        # The identity table has no doi:10.5555/merged-away row (merge
        # re-pointed it); the loser still HOLDS the column value.
        out = match_one(db, "10.5555/merged-away")
        assert out.matched
        assert out.qatlas_id == P1.paper_id
        assert out.paper.paper_id == P1.paper_id

    def test_two_hop_chain(self, db):
        out = match_one(db, "10.6666/mid")
        assert out.matched and out.qatlas_id == CHAIN_TOP.paper_id

    def test_dangling_merge_is_no_match(self, db):
        dangling = FakeDB(
            [PaperRow(paper_id="qa_x", status="merged_into:qa_missing")]
        )
        out = match_one(dangling, "qa_x")
        assert not out.matched


class TestTitles:
    def test_exact_title(self, db):
        out = match_one(db, "Surface Codes for Practical Quantum Computing")
        assert out.matched and out.qatlas_id == P3.paper_id
        assert out.method == "title_exact"
        assert not out.ambiguous

    def test_case_and_punctuation_tolerant(self, db):
        out = match_one(db, "SURFACE codes: for PRACTICAL quantum—computing!")
        assert out.matched and out.qatlas_id == P3.paper_id

    def test_reordered_words_still_all_match(self, db):
        out = match_one(db, "correction error quantum beginners for")
        assert out.matched
        assert out.ambiguous and out.qatlas_id is None
        # P1 and P2 carry the same words in different orders.
        assert {c.paper_id for c in out.candidates} == {P1.paper_id, P2.paper_id}
        assert out.method == "title_all_words"

    def test_missing_word_is_no_match(self, db):
        out = match_one(db, "Quantum Error Correction for")  # dropped "Beginners"
        assert not out.matched

    def test_extra_word_is_no_match(self, db):
        out = match_one(db, "Surface Codes for Practical Quantum Computing Too")
        assert not out.matched

    def test_author_hint_disambiguates(self, db):
        out = match_one(db, "correction error quantum beginners for", author="Nielsen")
        assert out.matched and not out.ambiguous
        assert out.qatlas_id == P1.paper_id

    def test_wrong_author_hint_is_no_match(self, db):
        out = match_one(db, "correction error quantum beginners for", author="einstein")
        assert not out.matched

    def test_year_hint(self, db):
        out = match_one(db, "correction error quantum beginners for", year=2011)
        assert out.matched and out.qatlas_id == P2.paper_id

    def test_single_word_never_auto_detected_as_title(self, db):
        out = match_one(db, "Beginners")
        assert out.kind == "unknown" and not out.matched

    def test_forced_single_word_title(self, db):
        out = match_one(db, "Beginners", kind="title")
        assert not out.matched  # single word, no candidate has ONLY that word


def test_truncated_title_is_never_a_unique_match(db, monkeypatch):
    monkeypatch.setattr(db, "papers_by_title_tokens", lambda *a: ([P1], True))
    out = match_one(db, P1.title, kind="title")
    assert out.matched and out.ambiguous and out.truncated
    assert not out.qatlas_id and out.candidates == [P1]
    out = match_one(db, P1.title, kind="title", author="Absent")
    assert not out.matched and out.truncated and not out.qatlas_id
