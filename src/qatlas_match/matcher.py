"""The matching engine: resolve one identifier at a time against the
papers registry, with precision-first rules.

Unlike search (which fans out to external sources), matching only looks
INSIDE the registry: given a qatlas-id / DOI / arXiv id / OpenAlex id /
paper URL / title, decide whether the work is already in qatlas and
return the unified ``qa_…`` id.

Guarantees (the whole point of this service):

- Identifier kinds match EXACTLY after the strict normalizations in
  :mod:`qatlas_match.normalize` (trim / lowercase / known URL prefix /
  arXiv ``vN``). No fuzzy identifier matching of any kind.
- Titles match only when EVERY word matches: the token multiset of the
  query equals the token multiset of a stored title (case-insensitive,
  order-insensitive). Missing or extra words are a no-match.
- Papers merged into another (status ``merged_into:<survivor>``) are
  transparently resolved to the surviving paper, so the returned
  qatlas-id is always the current canonical one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Protocol

from .normalize import (
    KIND_ARXIV,
    KIND_DOI,
    KIND_OPENALEX,
    KIND_QATLAS_ID,
    KIND_TITLE,
    KIND_UNKNOWN,
    KIND_URL,
    Detection,
    ascii_tokens,
    detect,
    force_kind,
    is_doi_shape,
    is_openalex_shape,
    is_qatlas_id_shape,
    is_arxiv_shape,
    title_tokens,
)

#: papers.status prefix marking a paper merged into a survivor
#: (registry.mergeInto). The survivor id follows the colon.
MERGED_INTO_PREFIX = "merged_into:"

#: Merge chains can nest (A merged into B, later B into C). A hard cap
#: keeps a malformed cycle from spinning forever.
_MAX_MERGE_DEPTH = 10

#: Upper bound on title candidates returned per query. Papers sharing an
#: identical token multiset beyond this are pathological; the flag
#: ``truncated`` tells the caller it happened.
TITLE_CANDIDATE_LIMIT = 25


@dataclass(frozen=True)
class PaperRow:
    """One ``papers`` row projection (plus the has_md asset flag)."""

    paper_id: str
    arxiv_id: str = ""
    doi: str = ""
    openalex_id: str = ""
    title: str = ""
    authors: list[str] = field(default_factory=list)
    year: int = 0
    status: str = ""
    has_md: bool = False


class MatchDatabase(Protocol):
    """Read-only registry access the matcher needs. Implemented by
    :class:`qatlas_match.db.PostgresMatchDB` in production and by fakes
    in tests."""

    def paper_by_id(self, paper_id: str) -> PaperRow | None: ...

    def paper_by_doi(self, doi: str) -> PaperRow | None: ...

    def paper_by_arxiv(self, arxiv_bare: str) -> PaperRow | None: ...

    def paper_by_openalex_ci(self, openalex: str) -> PaperRow | None: ...

    def identity_owner(self, identity_key: str) -> str | None: ...

    def papers_by_title_tokens(
        self, raw_title: str, sorted_ascii_tokens: list[str], limit: int
    ) -> tuple[list[PaperRow], bool]: ...


@dataclass
class MatchOutcome:
    """One input's match result (the service/CLI wire shape)."""

    input: str = ""
    kind: str = KIND_UNKNOWN
    normalized: str | None = None
    matched: bool = False
    qatlas_id: str | None = None
    method: str | None = None
    ambiguous: bool = False
    paper: PaperRow | None = None
    candidates: list[PaperRow] = field(default_factory=list)
    truncated: bool = False
    reason: str | None = None


def resolve_merged(db: MatchDatabase, row: PaperRow | None) -> PaperRow | None:
    """Follow ``merged_into:`` chains to the surviving paper.

    The registry re-points a loser's ``paper_identities`` rows at the
    survivor but keeps the loser's UNIQUE columns (arxiv_id / doi /
    openalex_id), so column lookups can land on a loser row. The id
    this service must return is always the survivor's.
    """
    seen = 0
    while row is not None and row.status.startswith(MERGED_INTO_PREFIX):
        seen += 1
        if seen > _MAX_MERGE_DEPTH:
            return None
        row = db.paper_by_id(row.status[len(MERGED_INTO_PREFIX) :])
    return row


def _identity_lookup(db: MatchDatabase, identity_key: str) -> PaperRow | None:
    """paper_identities is authoritative for doi/arxiv kinds: merge
    re-points identity rows at the survivor even while the loser still
    holds the UNIQUE column value."""
    owner = db.identity_owner(identity_key)
    if owner is None:
        return None
    return db.paper_by_id(owner)


def _match_title(
    db: MatchDatabase, det: Detection, author: str | None, year: int | None
) -> MatchOutcome:
    out = MatchOutcome(kind=KIND_TITLE, normalized=det.value)
    tokens = title_tokens(det.value)
    if not tokens:
        out.reason = "title contains no words to match"
        return out

    sorted_tokens = sorted(tokens)
    # ASCII-only token prefilter (SQL-side); verification below re-checks
    # with the unicode tokenizer so the SQL can never over-match.
    prefilter_tokens = sorted(ascii_tokens(det.value))
    rows, truncated = db.papers_by_title_tokens(det.value, prefilter_tokens, TITLE_CANDIDATE_LIMIT)

    verified: list[PaperRow] = []
    for row in rows:
        row = resolve_merged(db, row)
        if row is None:
            continue
        if sorted(title_tokens(row.title)) == sorted_tokens:
            verified.append(row)

    # Author / year hints narrow ambiguous titles: when provided they are
    # assertions, not fuzzy filters — a hint that excludes everything is
    # a no-match, not a fall-back-to-all.
    if author is not None or year is not None:
        narrowed = [
            r for r in verified if _author_matches(r, author) and _year_matches(r, year)
        ]
        verified = narrowed

    # Dedupe survivors (two losers of different merges can converge).
    by_id: dict[str, PaperRow] = {}
    for r in verified:
        by_id.setdefault(r.paper_id, r)
    verified = list(by_id.values())

    out.truncated = truncated
    if not verified:
        out.reason = (
            "title candidate limit reached; retry with an identifier"
            if truncated else "no stored title matches every word"
        )
        return out

    exact = any(
        r.title.strip().lower() == det.value.strip().lower() for r in verified
    )
    out.matched = True
    out.method = "title_exact" if exact else "title_all_words"
    if len(verified) == 1 and not truncated:
        out.paper = verified[0]
        out.qatlas_id = verified[0].paper_id
    else:
        out.ambiguous = True
        out.candidates = verified
        out.reason = (
            "title candidate limit reached; retry with an identifier"
            if truncated else f"{len(verified)} papers share this title; refine with --author/--year"
        )
    return out


def _author_matches(row: PaperRow, author: str | None) -> bool:
    if author is None:
        return True
    if not row.authors:
        return False
    # registry.firstAuthorLastname: last whitespace token of the first
    # author, alphanumeric-only, lowercased.
    fields = row.authors[0].split()
    if not fields:
        return False
    lastname = "".join(re.findall(r"[^\W_]+", fields[-1].lower(), re.UNICODE))
    hint = "".join(re.findall(r"[^\W_]+", author.strip().lower(), re.UNICODE))
    return bool(lastname) and lastname == hint


def _year_matches(row: PaperRow, year: int | None) -> bool:
    if year is None:
        return True
    return row.year == year


def match_one(
    db: MatchDatabase,
    raw: str,
    kind: str | None = None,
    author: str | None = None,
    year: int | None = None,
) -> MatchOutcome:
    """Match one free-form input (or an explicitly kinded value) against
    the registry."""
    if kind is not None:
        det = force_kind(kind, raw)
    else:
        det = detect(raw)

    out = MatchOutcome(input=raw, kind=det.kind, normalized=det.value or None)

    if det.kind == KIND_UNKNOWN:
        out.reason = det.reason or "unrecognized identifier form"
        return out

    if det.kind == KIND_TITLE:
        title_out = _match_title(db, det, author, year)
        title_out.input = raw
        return title_out

    if det.kind == KIND_URL:
        derived = det.derived_kind
        sub = force_kind(derived, det.value)
        if derived == KIND_ARXIV:
            if not is_arxiv_shape(sub.value):
                out.reason = f"URL does not embed a well-formed arXiv id (got {sub.value!r})"
                return out
            row = _resolve_arxiv(db, sub)
            out.matched = row is not None
            out.method = "url_arxiv_exact" if row else None
        elif derived == KIND_DOI:
            if not is_doi_shape(sub.value):
                out.reason = f"URL does not embed a well-formed DOI (got {sub.value!r})"
                return out
            row = _resolve_doi(db, sub.value)
            out.matched = row is not None
            out.method = "url_doi_exact" if row else None
        elif derived == KIND_OPENALEX:
            row = _resolve_openalex(db, sub.value)
            out.matched = row is not None
            out.method = "url_openalex_exact" if row else None
        else:
            out.reason = "URL does not reduce to a matchable identifier"
            return out
        if row is not None:
            out.paper = row
            out.qatlas_id = row.paper_id
        else:
            out.reason = "not in the qatlas registry"
        return out

    if det.kind == KIND_QATLAS_ID:
        if not is_qatlas_id_shape(det.value):
            out.reason = "not a well-formed qatlas id (qa_ + 26 chars)"
            return out
        row = resolve_merged(db, db.paper_by_id(det.value))
        out.matched = row is not None
        out.method = "qatlas_id_exact" if row else None
        if row is not None:
            out.paper = row
            out.qatlas_id = row.paper_id
        else:
            out.reason = "no paper with this qatlas id"
        return out

    if det.kind == KIND_DOI:
        if not is_doi_shape(det.value):
            out.reason = f"not a well-formed DOI (got {det.value!r})"
            return out
        row = _resolve_doi(db, det.value)
        out.matched = row is not None
        out.method = "doi_exact" if row else None
        if row is not None:
            out.paper = row
            out.qatlas_id = row.paper_id
        else:
            out.reason = "no paper with this DOI"
        return out

    if det.kind == KIND_ARXIV:
        if not is_arxiv_shape(det.value):
            out.reason = f"not a well-formed arXiv id (got {det.value!r})"
            return out
        row = _resolve_arxiv(db, det)
        out.matched = row is not None
        out.method = "arxiv_exact" if row else None
        if row is not None:
            out.paper = row
            out.qatlas_id = row.paper_id
        else:
            out.reason = "no paper with this arXiv id"
        return out

    if det.kind == KIND_OPENALEX:
        if not is_openalex_shape(det.value):
            out.reason = f"not a well-formed OpenAlex id (got {det.value!r})"
            return out
        row = _resolve_openalex(db, det.value)
        out.matched = row is not None
        out.method = "openalex_exact" if row else None
        if row is not None:
            out.paper = row
            out.qatlas_id = row.paper_id
        else:
            out.reason = "no paper with this OpenAlex id"
        return out

    out.reason = "unhandled kind"
    return out


def _resolve_doi(db: MatchDatabase, doi: str) -> PaperRow | None:
    row = _identity_lookup(db, f"doi:{doi}")
    if row is None:
        row = db.paper_by_doi(doi)
    return resolve_merged(db, row)


def _resolve_arxiv(db: MatchDatabase, det: Detection) -> PaperRow | None:
    row = _identity_lookup(db, f"arxiv:{det.value}")
    if row is None:
        row = db.paper_by_arxiv(det.value)
    return resolve_merged(db, row)


def _resolve_openalex(db: MatchDatabase, openalex: str) -> PaperRow | None:
    # OpenAlex has no identity-table kind (registry stores it only as the
    # papers.openalex_id column), so this is column-only, case-insensitive.
    return resolve_merged(db, db.paper_by_openalex_ci(openalex))
