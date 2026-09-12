"""FastAPI app for qatlas-match.

Endpoints (network-internal; qatlasd proxies user traffic):

- ``GET  /healthz``  — never authenticated. ``{"status", "db", "version"}``.
- ``POST /v1/match`` — ``Authorization: Bearer <service_token>`` when the
  token is configured. Body: :class:`qatlas_match.models.MatchRequest`;
  response: ``{"results": [MatchResultEntry...]}``.

The DB handle is injectable (``create_app(db=...)``) so tests run fully
offline against a fake registry.
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .. import __version__
from ..config import Settings, get_settings
from ..db import PostgresMatchDB
from ..matcher import MatchDatabase, match_one
from ..models import MatchRequest, MatchResponse, outcome_to_entry

#: Cap on free-form inputs per request (matches the Go-side proxy guard).
MAX_INPUTS = 50

#: Reject bodies larger than this before parsing.
MAX_BODY_BYTES = 64 * 1024


def _check_token(settings: Settings, authorization: str | None) -> bool:
    if not settings.service_token:
        return True
    return authorization == f"Bearer {settings.service_token}"


def create_app(
    settings: Settings | None = None,
    db: MatchDatabase | None = None,
) -> FastAPI:
    if settings is None:
        settings = get_settings()
    if db is None and settings.postgres_dsn:
        db = PostgresMatchDB(settings.postgres_dsn)

    app = FastAPI(title="qatlas-match", version=__version__)
    app.state.settings = settings
    app.state.db = db

    @app.get("/healthz")
    def healthz() -> dict:
        db_ok = db is not None and db.healthy()  # type: ignore[union-attr]
        return {
            "status": "ok" if db_ok else "degraded",
            "db": db_ok,
            "version": __version__,
        }

    @app.post("/v1/match")
    def match(request: Request, body: MatchRequest) -> JSONResponse:
        if not _check_token(settings, request.headers.get("authorization")):
            return JSONResponse({"detail": "invalid or missing service token"}, status_code=401)

        content_length = request.headers.get("content-length")
        if content_length is not None and content_length.isdigit() and int(content_length) > MAX_BODY_BYTES:
            return JSONResponse({"detail": "request body too large"}, status_code=413)

        if db is None:
            return JSONResponse(
                {"detail": "match database not configured (match.postgres.dsn)"}, status_code=503
            )

        inputs = [s for s in (x.strip() for x in body.inputs) if s]
        if len(inputs) > MAX_INPUTS:
            return JSONResponse(
                {"detail": f"too many inputs (max {MAX_INPUTS})"}, status_code=400
            )

        queries: list[tuple[str, str | None]] = [(s, None) for s in inputs]
        for value, kind in (
            (body.qatlas_id, "qatlas_id"),
            (body.doi, "doi"),
            (body.arxiv_id, "arxiv"),
            (body.openalex_id, "openalex"),
            (body.url, "url"),
            (body.title, "title"),
        ):
            if value is not None and value.strip():
                queries.append((value.strip(), kind))

        if not queries:
            return JSONResponse(
                {"detail": "nothing to match: provide inputs or a typed field (doi/arxiv_id/openalex_id/qatlas_id/url/title)"},
                status_code=400,
            )

        results = []
        for raw, kind in queries:
            outcome = match_one(db, raw, kind=kind, author=body.author, year=body.year)
            results.append(outcome_to_entry(outcome))
        return JSONResponse(MatchResponse(results=results).model_dump())

    return app


app = create_app()
