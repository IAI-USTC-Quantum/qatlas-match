"""Pydantic wire models for the /v1/match endpoint."""

from __future__ import annotations

from pydantic import BaseModel, Field

from .matcher import MatchOutcome, PaperRow


class MatchRequest(BaseModel):
    """One match call. Free-form ``inputs`` are auto-detected per entry;
    the typed fields force a kind. ``author``/``year`` only affect title
    entries (disambiguation hints, treated as assertions)."""

    inputs: list[str] = Field(default_factory=list)
    doi: str | None = None
    arxiv_id: str | None = None
    openalex_id: str | None = None
    qatlas_id: str | None = None
    url: str | None = None
    title: str | None = None
    author: str | None = None
    year: int | None = None


class MatchPaper(BaseModel):
    paper_id: str
    arxiv_id: str | None = None
    doi: str | None = None
    openalex_id: str | None = None
    title: str | None = None
    authors: list[str] = Field(default_factory=list)
    year: int | None = None
    status: str | None = None
    has_md: bool = False


class MatchResultEntry(BaseModel):
    input: str
    kind: str
    normalized: str | None = None
    matched: bool = False
    qatlas_id: str | None = None
    method: str | None = None
    ambiguous: bool = False
    paper: MatchPaper | None = None
    candidates: list[MatchPaper] = Field(default_factory=list)
    truncated: bool = False
    reason: str | None = None


class MatchResponse(BaseModel):
    results: list[MatchResultEntry] = Field(default_factory=list)


def _paper_model(row: PaperRow | None) -> MatchPaper | None:
    if row is None:
        return None
    return MatchPaper(
        paper_id=row.paper_id,
        arxiv_id=row.arxiv_id or None,
        doi=row.doi or None,
        openalex_id=row.openalex_id or None,
        title=row.title or None,
        authors=list(row.authors),
        year=row.year or None,
        status=row.status or None,
        has_md=row.has_md,
    )


def outcome_to_entry(outcome: MatchOutcome) -> MatchResultEntry:
    return MatchResultEntry(
        input=outcome.input,
        kind=outcome.kind,
        normalized=outcome.normalized,
        matched=outcome.matched,
        qatlas_id=outcome.qatlas_id,
        method=outcome.method,
        ambiguous=outcome.ambiguous,
        paper=_paper_model(outcome.paper),
        candidates=[_paper_model(c) for c in outcome.candidates if c is not None],
        truncated=outcome.truncated,
        reason=outcome.reason,
    )
