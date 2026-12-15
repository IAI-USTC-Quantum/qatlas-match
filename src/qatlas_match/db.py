"""Read-only PostgreSQL access to the QuantumAtlas papers registry.

The connection enforces ``default_transaction_read_only=on`` at the
server side, so even a bug in this module cannot write. All queries are
single SELECTs against ``papers`` / ``paper_identities`` (schema:
``QuantumAtlas/internal/registry/migrations/00001_init.sql``).
"""

from __future__ import annotations

import threading

import psycopg
from psycopg.rows import dict_row

from .matcher import PaperRow

#: Shared projection of one papers row (+ has_md asset flag).
_ROW_SQL = """
    SELECT p.paper_id,
           coalesce(p.arxiv_id, '')   AS arxiv_id,
           coalesce(p.doi, '')        AS doi,
           coalesce(p.openalex_id, '') AS openalex_id,
           coalesce(p.title, '')      AS title,
           coalesce(p.authors, '{}')  AS authors,
           coalesce(extract(year from p.publication_date)::int, 0) AS year,
           p.status,
           EXISTS (SELECT 1 FROM paper_assets a
                   WHERE a.paper_id = p.paper_id
                     AND a.mineru_md_path IS NOT NULL) AS has_md
    FROM papers p
"""

#: Title candidate prefilter: exact case-insensitive string equality OR
#: equal ASCII-token multisets (reordered titles). The unicode
#: re-verification happens in matcher._match_title, so this prefilter can
#: only under-select, never over-select.
_TITLE_SQL = _ROW_SQL + """
    WHERE p.title IS NOT NULL
      AND ( lower(p.title) = lower(%(raw)s)
            OR (SELECT array_agg(t ORDER BY t)
                FROM unnest(string_to_array(
                     btrim(regexp_replace(lower(p.title), '[^a-z0-9]+', ' ', 'g')),
                     ' ')) AS t) = %(tokens)s::text[] )
    ORDER BY p.paper_id
    LIMIT %(limit)s
"""


# Detect the accelerator on the same read-only connection. A rolling install,
# failed concurrent build or rollback must keep older registries usable.
_TITLE_INDEX_READY = """
    SELECT EXISTS (
        SELECT 1 FROM pg_catalog.pg_index
        WHERE indexrelid = to_regclass('public.papers_match_title_v1_idx')
          AND indrelid = to_regclass('public.papers')
          AND indisvalid AND indisready
          AND to_regprocedure('public.qatlas_match_title_key_v1(text)') IS NOT NULL
    ) AS ready
"""

_INDEXED_TITLE_SQL = _ROW_SQL + """
    WHERE p.title IS NOT NULL
      AND public.qatlas_match_title_key_v1(p.title) =
          public.qatlas_match_title_key_v1(%(raw)s)
    ORDER BY p.paper_id
    LIMIT %(limit)s
"""


def _row_to_paper(row: dict) -> PaperRow:
    return PaperRow(
        paper_id=row["paper_id"],
        arxiv_id=row["arxiv_id"] or "",
        doi=row["doi"] or "",
        openalex_id=row["openalex_id"] or "",
        title=row["title"] or "",
        authors=list(row["authors"] or []),
        year=int(row["year"] or 0),
        status=row["status"] or "",
        has_md=bool(row["has_md"]),
    )


class PostgresMatchDB:
    """Single-connection, thread-safe, read-only registry reader.

    Match traffic is lightweight (a handful of indexed lookups per
    request); one guarded connection with a transparent reconnect is
    simpler and fully sufficient for this service.
    """

    def __init__(self, dsn: str):
        self._dsn = dsn
        self._conn: psycopg.Connection | None = None
        self._lock = threading.Lock()

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:  # noqa: BLE001 — best-effort close
                    pass
                self._conn = None

    def _connection(self) -> psycopg.Connection:
        # Caller holds self._lock.
        if self._conn is None or self._conn.closed:
            self._conn = psycopg.connect(
                self._dsn,
                autocommit=True,
                row_factory=dict_row,
                options="-c default_transaction_read_only=on",
            )
        return self._conn

    def _one(self, sql: str, params: dict) -> PaperRow | None:
        row = self._fetch(sql, params)
        return _row_to_paper(row) if row is not None else None

    def _fetch(self, sql: str, params: dict) -> dict | None:
        with self._lock:
            try:
                cur = self._connection().cursor()
                try:
                    cur.execute(sql, params)
                    return cur.fetchone()
                finally:
                    cur.close()
            except (psycopg.OperationalError, psycopg.InterfaceError):
                # Stale/broken connection: drop it and retry ONCE on a
                # fresh connection (Postgres restarts, network blips).
                self._drop_locked()
                cur = self._connection().cursor()
                try:
                    cur.execute(sql, params)
                    return cur.fetchone()
                finally:
                    cur.close()

    def _drop_locked(self) -> None:
        # Caller holds self._lock.
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:  # noqa: BLE001
                pass
        self._conn = None

    # -- MatchDatabase protocol ------------------------------------------

    def paper_by_id(self, paper_id: str) -> PaperRow | None:
        return self._one(_ROW_SQL + " WHERE p.paper_id = %(id)s", {"id": paper_id})

    def paper_by_doi(self, doi: str) -> PaperRow | None:
        return self._one(_ROW_SQL + " WHERE p.doi = %(doi)s", {"doi": doi})

    def paper_by_arxiv(self, arxiv_bare: str) -> PaperRow | None:
        return self._one(
            _ROW_SQL + " WHERE p.arxiv_id = %(arxiv)s", {"arxiv": arxiv_bare}
        )

    def paper_by_openalex_ci(self, openalex: str) -> PaperRow | None:
        # Registry stores OpenAlex ids verbatim (only trimmed); compare
        # case-insensitively so "w274…" and "W274…" both resolve.
        return self._one(
            _ROW_SQL + " WHERE lower(p.openalex_id) = lower(%(oa)s)",
            {"oa": openalex},
        )

    def identity_owner(self, identity_key: str) -> str | None:
        row = self._fetch(
            "SELECT paper_id FROM paper_identities WHERE identity_key = %(key)s",
            {"key": identity_key},
        )
        if row is None:
            return None
        return row["paper_id"]

    def papers_by_title_tokens(
        self, raw_title: str, sorted_ascii_tokens: list[str], limit: int
    ) -> tuple[list[PaperRow], bool]:
        params = {"raw": raw_title, "tokens": sorted_ascii_tokens, "limit": limit + 1}
        with self._lock:
            for attempt in range(2):
                try:
                    with self._connection().cursor() as cur:
                        cur.execute(_TITLE_INDEX_READY)
                        ready = cur.fetchone()["ready"]
                        try:
                            cur.execute(_INDEXED_TITLE_SQL if ready else _TITLE_SQL, params)
                        except psycopg.errors.UndefinedFunction:
                            # The operator removed the optional function after
                            # the probe. This connection is in autocommit mode.
                            if not ready:
                                raise
                            cur.execute(_TITLE_SQL, params)
                        rows = cur.fetchall()
                    break
                except (psycopg.OperationalError, psycopg.InterfaceError):
                    self._drop_locked()
                    if attempt:
                        raise
        truncated = len(rows) > limit
        return [_row_to_paper(r) for r in rows[:limit]], truncated

    # -- health -----------------------------------------------------------

    def healthy(self) -> bool:
        try:
            return self._fetch("SELECT 1 AS ok", {}) is not None
        except Exception:  # noqa: BLE001 — health probe never raises
            with self._lock:
                self._drop_locked()
            return False
