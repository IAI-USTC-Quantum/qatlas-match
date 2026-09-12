"""Identifier normalization for high-precision paper matching.

Every rule here mirrors the canonical Go implementation in QuantumAtlas so
a value normalized by qatlas-match compares equal to the form stored in
the PostgreSQL registry:

- DOI      — ``internal/paperassets/doi.go``  (``NormalizeDOI``)
- arXiv    — ``internal/paperassets/path.go`` (``NormalizeIdentifier`` /
             ``StripVersion``) plus the shape grammars of
             ``internal/paperassets/parse.go``
- OpenAlex — ``internal/registry/registry.go`` (``normalizeRef``: trim only;
             comparison is case-insensitive because ids are ``W`` + digits)
- title    — ``internal/registry/identity.go`` (``normalizeTitle`` tokens)

The rules are deliberately STRICT: only whitespace trimming, case folding
to lowercase, well-known URL-prefix stripping, and the arXiv ``vN``
version-suffix rule. No fuzzy matching, no alias expansion, no
percent-decoding — a value either normalizes to the stored form exactly
or it does not match.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

#: DOI URL prefixes, verbatim from paperassets.DOIURLPrefixes (doi.go).
#: Stripped longest-form-first within one pass; only the FIRST matching
#: prefix is removed.
DOI_URL_PREFIXES = (
    "https://doi.org/",
    "http://doi.org/",
    "https://dx.doi.org/",
    "http://dx.doi.org/",
    "doi.org/",
    "dx.doi.org/",
    "doi:",
)

#: paperassets.doiShapeRE: "10.<registrant>/<suffix>" (suffix = non-space run).
DOI_SHAPE_RE = re.compile(r"^10\.\d{4,9}/\S+$")

#: paperassets.arxivPrefixRE — case-insensitive "arxiv:" with optional
#: following whitespace.
ARXIV_PREFIX_RE = re.compile(r"(?i)^arxiv:\s*")

#: paperassets.arxivVersionRE — trailing "v<digits>", case-insensitive.
ARXIV_VERSION_RE = re.compile(r"(?i)v\d+$")

#: Shape grammars from paperassets.parse.go, applied to the bare
#: (version-stripped, lowercased) id:
#:   new-style        2501.00010        ^\d{4}\.\d{4,6}$
#:   old-style full   quant-ph/9508027  ^<category>/\d{7}$
#:   old-style bare   9508027           ^\d{7}$
ARXIV_NEW_STYLE_RE = re.compile(r"^\d{4}\.\d{4,6}$")
ARXIV_OLD_STYLE_FULL_RE = re.compile(
    r"^[a-z][a-z\-]*(?:\.[a-z][a-z\-]*)?/\d{7}$"
)
ARXIV_OLD_STYLE_BARE_RE = re.compile(r"^\d{7}$")

#: OpenAlex work ids are "W" followed by digits (case-insensitive here;
#: the registry stores them verbatim, comparison lowercases both sides).
OPENALEX_SHAPE_RE = re.compile(r"^w\d{1,15}$")
OPENALEX_URL_PREFIXES = (
    "https://openalex.org/",
    "http://openalex.org/",
    "openalex.org/",
    "openalex:",
)

#: qatlas paper ids: "qa_" + 26-char Crockford-base32 ULID (lowercase;
#: alphabet excludes i, l, o, u). See registry.newPaperID.
QATLAS_ID_SHAPE_RE = re.compile(r"^qa_[0-9a-hjkmnp-tv-z]{26}$")

#: Title tokenization mirrors registry.normalizeTitle: lowercase, then
#: keep only unicode letter/digit runs (FieldsFunc over non-alphanumerics).
_TITLE_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)

#: ASCII-only counterpart of the SQL prefilter in db.py
#: (regexp_replace(lower(title), '[^a-z0-9]+', ' ', 'g')): non-ASCII word
#: characters split differently here, so this can only UNDER-select
#: candidates — the unicode re-verification in matcher keeps that from
#: ever becoming a false positive.
_ASCII_TOKEN_SPLIT_RE = re.compile(r"[^a-z0-9]+")

#: Match kinds, in detection-precedence order.
KIND_QATLAS_ID = "qatlas_id"
KIND_DOI = "doi"
KIND_ARXIV = "arxiv"
KIND_OPENALEX = "openalex"
KIND_URL = "url"
KIND_TITLE = "title"
KIND_UNKNOWN = "unknown"

#: Hosts whose URLs reduce to a matchable identifier. Scheme-less
#: "arxiv.org/..." inputs are accepted as a convenience (users paste
#: them constantly) — the host list is exact, never inferred.
_URL_HOSTS = {
    "arxiv.org": "arxiv",
    "www.arxiv.org": "arxiv",
    "export.arxiv.org": "arxiv",
    "doi.org": "doi",
    "www.doi.org": "doi",
    "dx.doi.org": "doi",
    "openalex.org": "openalex",
    "www.openalex.org": "openalex",
}


def normalize_doi(raw: str) -> str:
    """Mirror paperassets.NormalizeDOI: lowercase, trim, strip ONE leading
    DOI URL prefix, trim again. No percent-decode."""
    v = raw.strip().lower()
    for prefix in DOI_URL_PREFIXES:
        if v.startswith(prefix):
            v = v[len(prefix) :]
            break
    return v.strip()


def is_doi_shape(value: str) -> bool:
    return bool(DOI_SHAPE_RE.match(value))


@dataclass(frozen=True)
class ArxivID:
    """A normalized arXiv identifier: bare id plus optional version."""

    bare: str
    version: str  # "" when the input carried no version suffix


def normalize_arxiv(raw: str) -> ArxivID:
    """Trim, strip a case-insensitive ``arXiv:`` prefix, lowercase, and
    split a trailing ``vN`` suffix (paperassets.NormalizeIdentifier +
    StripVersion, plus one deliberate extra: full lowercase folding —
    stored categories are lowercase)."""
    v = ARXIV_PREFIX_RE.sub("", raw.strip()).lower()
    version = ""
    m = ARXIV_VERSION_RE.search(v)
    if m:
        version = m.group(0)
        v = v[: -len(version)]
    return ArxivID(bare=v, version=version)


def is_arxiv_shape(bare: str) -> bool:
    return bool(
        ARXIV_NEW_STYLE_RE.match(bare)
        or ARXIV_OLD_STYLE_FULL_RE.match(bare)
        or ARXIV_OLD_STYLE_BARE_RE.match(bare)
    )


def normalize_openalex(raw: str) -> str:
    """Trim and strip an openalex.org URL / ``openalex:`` namespace prefix.
    Case is preserved (comparison lowercases both sides)."""
    v = raw.strip()
    for prefix in OPENALEX_URL_PREFIXES:
        if v.lower().startswith(prefix):
            v = v[len(prefix) :].strip()
            break
    return v


def is_openalex_shape(value: str) -> bool:
    return bool(OPENALEX_SHAPE_RE.match(value.strip().lower()))


def normalize_qatlas_id(raw: str) -> str:
    return raw.strip().lower()


def is_qatlas_id_shape(value: str) -> bool:
    return bool(QATLAS_ID_SHAPE_RE.match(value))


def title_tokens(title: str) -> list[str]:
    """registry.normalizeTitle tokenization: lowercase, keep unicode
    letter/digit runs. Used both for matching (every word must match) and
    for disambiguating candidate verification."""
    return _TITLE_TOKEN_RE.findall(title.lower())


def ascii_tokens(title: str) -> list[str]:
    """ASCII-only tokenization matching the SQL prefilter (see db.py)."""
    return [t for t in _ASCII_TOKEN_SPLIT_RE.split(title.lower()) if t]


@dataclass(frozen=True)
class Detection:
    """Result of auto-detecting what kind of identifier an input is."""

    kind: str
    value: str = ""  # normalized principal value ("" for unknown)
    arxiv_version: str = ""  # set only when the value is an arXiv id
    derived_kind: str = ""  # for kind == "url": arxiv / doi / openalex
    reason: str = ""  # human hint when kind == "unknown"


def _starts_with_known_host(lowered: str) -> bool:
    return any(lowered.startswith(host + "/") for host in _URL_HOSTS)


def _detect_value(raw: str) -> Detection:
    """Detection for a value already stripped of any ``kind:`` namespace."""
    qid = normalize_qatlas_id(raw)
    if is_qatlas_id_shape(qid):
        return Detection(KIND_QATLAS_ID, qid)

    # Anything with a URL scheme — or starting with a known paper host —
    # is treated as a URL first: kind="url" with the embedded identifier
    # in derived_kind. Unrecognized hosts/paths fall to unknown rather
    # than being guessed at as free text.
    lowered = raw.lower()
    if lowered.startswith(("http://", "https://")) or _starts_with_known_host(lowered):
        return _wrap_url(_parse_paper_url(raw))

    doi = normalize_doi(raw)
    if is_doi_shape(doi):
        return Detection(KIND_DOI, doi)

    arx = normalize_arxiv(raw)
    if is_arxiv_shape(arx.bare):
        return Detection(KIND_ARXIV, arx.bare, arxiv_version=arx.version)

    oa = normalize_openalex(raw)
    if is_openalex_shape(oa):
        return Detection(KIND_OPENALEX, oa)

    # Only multi-word free text is treated as a title: single tokens are
    # too ambiguous to silently become title queries.
    if any(not c.isspace() for c in raw) and any(c.isspace() for c in raw):
        return Detection(KIND_TITLE, raw.strip())

    return Detection(KIND_UNKNOWN, reason="unrecognized identifier form")


_NAMESPACED_RE = re.compile(r"(?i)^(arxiv|doi|openalex)\s*:\s*(.+)$")


def detect(raw: str) -> Detection:
    """Auto-detect the identifier kind of a free-form input.

    Precedence: qatlas-id shape -> namespaced ``kind:`` ref -> DOI shape
    (incl. doi.org prefixes) -> arXiv shape (incl. ``arXiv:`` prefix) ->
    OpenAlex shape -> http(s) URL -> whitespace-containing free text as
    title -> unknown. Every branch normalizes exactly as the registry
    stores the value.
    """
    s = raw.strip()
    if not s:
        return Detection(KIND_UNKNOWN, reason="empty input")

    m = _NAMESPACED_RE.match(s)
    if m:
        kind = m.group(1).lower()
        inner = detect(m.group(2).strip())
        if inner.kind in (KIND_UNKNOWN, KIND_TITLE):
            # e.g. "doi:not-a-doi" — keep the declared kind but report the
            # value unnormalized-ish so the caller can explain the miss.
            return Detection(kind, m.group(2).strip())
        return inner

    return _detect_value(s)


def _parse_paper_url(url: str) -> Detection:
    """Reduce a paper URL to the identifier it embeds.

    Recognized hosts (exact list, never inferred): arxiv.org (+ /abs/,
    /pdf/ paths), doi.org / dx.doi.org, openalex.org. Anything else is
    kind=unknown — matching on an arbitrary publisher URL would require
    heuristics this service deliberately refuses.
    """
    raw = url.strip()
    if not raw.lower().startswith(("http://", "https://")):
        # Scheme-less convenience form: "www.arxiv.org/abs/..." — only for
        # hosts on the known list, and only with a path separator.
        candidate = raw.lower()
        for host in _URL_HOSTS:
            if candidate.startswith(host + "/"):
                raw = "https://" + raw
                break
        else:
            return Detection(KIND_UNKNOWN, reason="unrecognized URL host")

    try:
        parts = urlsplit(raw)
    except ValueError:
        return Detection(KIND_UNKNOWN, reason="malformed URL")

    host = (parts.hostname or "").lower()
    kind = _URL_HOSTS.get(host)
    if kind is None:
        return Detection(KIND_UNKNOWN, reason=f"unrecognized URL host: {host}")

    segments = [seg for seg in parts.path.split("/") if seg]
    if kind == "arxiv":
        # /abs/<id> and /pdf/<id>(.pdf) are the only paper-facing paths.
        # Old-style ids contain a slash themselves (quant-ph/9508027), so
        # the id is EVERYTHING after /abs/ or /pdf/.
        if len(segments) >= 2 and segments[0] in ("abs", "pdf"):
            ident = "/".join(segments[1:])
            if ident.lower().endswith(".pdf"):
                ident = ident[: -len(".pdf")]
            arx = normalize_arxiv(ident)
            if is_arxiv_shape(arx.bare):
                return Detection(KIND_ARXIV, arx.bare, arxiv_version=arx.version)
        return Detection(KIND_UNKNOWN, reason="unrecognized arxiv.org URL path")

    if not segments:
        return Detection(KIND_UNKNOWN, reason=f"no identifier path on {host}")
    value = "/".join(segments)
    if kind == KIND_DOI:
        return Detection(KIND_DOI, normalize_doi(value))
    return Detection(KIND_OPENALEX, normalize_openalex(value))


def force_kind(kind: str, raw: str) -> Detection:
    """Normalize ``raw`` under an explicitly declared kind (CLI flags /
    typed request fields). Malformed values still detect, but the shape
    check in the matcher turns them into a precise no-match."""
    s = raw.strip()
    if kind == KIND_QATLAS_ID:
        v = normalize_qatlas_id(s)
        return Detection(kind, v)
    if kind == KIND_DOI:
        return Detection(kind, normalize_doi(s))
    if kind == KIND_ARXIV:
        arx = normalize_arxiv(s)
        return Detection(kind, arx.bare, arxiv_version=arx.version)
    if kind == KIND_OPENALEX:
        return Detection(kind, normalize_openalex(s))
    if kind == KIND_URL:
        return _wrap_url(_parse_paper_url(s))
    if kind == KIND_TITLE:
        return Detection(kind, s)
    return Detection(KIND_UNKNOWN, reason=f"unsupported kind: {kind}")


def _wrap_url(det: Detection) -> Detection:
    """Re-tag a successfully parsed URL as kind="url" carrying the
    identifier kind it reduced to (kind="arxiv" + derived stays for the
    matcher to report e.g. ``url_arxiv_exact``)."""
    if det.kind == KIND_UNKNOWN:
        return det
    return Detection(
        KIND_URL, det.value, arxiv_version=det.arxiv_version, derived_kind=det.kind
    )
