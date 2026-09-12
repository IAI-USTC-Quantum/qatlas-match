"""``qatlas match`` / standalone ``qatlas-match`` CLI.

Two modes:

- **server mode (default)**: POST ``/api/papers/match`` on qatlasd with
  the user PAT (auth handled by qatlasd; the microservice stays
  network-internal). When the ``qatlas`` client package is installed —
  the normal case, since this command mounts as its plugin — requests
  go through ``qatlas.client.pluginsupport.server_request`` and inherit
  auth headers + version negotiation for free.
- ``--direct``: run the matcher in-process against the registry using
  the local ``match:`` config file (``~/.qatlas/match.yaml`` or
  ``/etc/qatlas-match/config.yaml``). Intended for operators on the
  deployment host; no qatlasd involvement.

Exit codes (grep-style, scripting friendly): 0 at least one input
matched, 1 none matched, 2 usage/configuration error.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Optional

import requests

from . import __version__
from .config import get_config_path, get_settings

_SERVER_TIMEOUT = 60.0

_DOCS_URL = "https://qatlas.hfnl.app.chenzhaoyun.com/doc/guide/cli.html"

_EPILOG = """\
matching rules (precision first):
  qatlas-id   exact match after trim + lowercase
  doi         trim + lowercase + strip https://doi.org/ style prefixes, exact
  arxiv       trim + strip "arXiv:" prefix + lowercase + drop trailing vN, exact
  openalex    trim + strip openalex.org/ URL prefix, case-insensitive exact
  url         only arxiv.org (abs/pdf), doi.org and openalex.org hosts;
              reduces to the identifier the URL embeds
  title       EVERY word must match (case-insensitive, order-insensitive);
              use --author/--year to disambiguate duplicate titles

examples:
  qatlas match 2401.12345 10.1103/physrevlett.123.070501
  qatlas match https://arxiv.org/abs/quant-ph/9508027
  qatlas match --title "Quantum error correction for beginners" --author Nielsen
  qatlas match --doi "https://doi.org/10.1103/PhysRevA.12.010101" --json
  qatlas-match --direct 2401.12345            # on the deployment host

authentication (server mode): a qatlasd PAT with the papers:read scope
(`qatlas auth login`), or plugin-provided context. Exit codes: 0 at
least one match, 1 no match, 2 usage/config error.

documentation: {_DOCS_URL}\
""".format(_DOCS_URL=_DOCS_URL)


def build_parser(prog: str = "qatlas-match") -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog,
        description="Decide whether papers are already in the qatlas registry "
        "and return the unified qatlas-id (qa_…). Registry-only, "
        "high-precision matching — not a search.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=_EPILOG,
    )
    parser.add_argument(
        "inputs",
        nargs="*",
        metavar="INPUT",
        help="free-form identifiers (qatlas-id, DOI, arXiv id, OpenAlex id, "
        "paper URL, or a multi-word title); each is auto-detected",
    )
    parser.add_argument("--doi", help="treat the value as a DOI (forces the kind)")
    parser.add_argument("--arxiv", dest="arxiv_id", help="treat the value as an arXiv id")
    parser.add_argument("--openalex", dest="openalex_id", help="treat the value as an OpenAlex id")
    parser.add_argument("--qatlas-id", dest="qatlas_id", help="treat the value as a qa_… id")
    parser.add_argument("--url", help="treat the value as a paper URL (arxiv.org / doi.org / openalex.org)")
    parser.add_argument("--title", help="treat the value as a title (every word must match)")
    parser.add_argument("--author", help="first-author surname hint for title matching")
    parser.add_argument("--year", type=int, help="publication-year hint for title matching")
    parser.add_argument("--json", action="store_true", help="print the raw server response as JSON")
    parser.add_argument(
        "--direct",
        action="store_true",
        help="run the matcher locally against the registry (reads the local "
        "match: config; intended for the deployment host)",
    )
    parser.add_argument("--server", help=argparse.SUPPRESS)
    parser.add_argument("--token", help=argparse.SUPPRESS)
    parser.add_argument(
        "--request-timeout",
        type=float,
        default=_SERVER_TIMEOUT,
        help=f"HTTP timeout in seconds (default {_SERVER_TIMEOUT:.0f})",
    )
    parser.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _build_payload(args: argparse.Namespace) -> dict[str, Any] | None:
    payload: dict[str, Any] = {"inputs": args.inputs}
    for key in ("doi", "arxiv_id", "openalex_id", "qatlas_id", "url", "title", "author"):
        value = getattr(args, key, None)
        if value is not None and value.strip():
            payload[key] = value.strip()
    if args.year is not None:
        payload["year"] = args.year
    if not payload["inputs"] and not any(
        k in payload for k in ("doi", "arxiv_id", "openalex_id", "qatlas_id", "url", "title")
    ):
        return None
    return payload


def _resolve_server(
    args: argparse.Namespace, ctx: Optional[object] = None
) -> tuple[Optional[str], Optional[str]]:
    """(base_url, token): CLI flags -> plugin CliContext -> qatlas client
    context -> client config.yaml. Mirrors the qatlas-search CLI."""
    base = args.server
    token = args.token
    if not (base and token) and ctx is not None:
        base = base or (getattr(ctx, "server_base_url", "") or None)
        token = token or (getattr(ctx, "token", "") or None)
    if not (base and token):
        try:
            from qatlas.client.plugins.registry import build_cli_context

            resolved = build_cli_context()
            base = base or (resolved.server_base_url or None)
            token = token or (resolved.token or None)
        except Exception:  # noqa: BLE001 — optional dependency
            pass
    if not (base and token):
        try:
            from pathlib import Path

            import yaml

            path = Path.home() / ".config" / "qatlas" / "config.yaml"
            if path.is_file():
                raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
                if isinstance(raw, dict):
                    base = base or raw.get("server_url") or None
                    token = token or raw.get("token") or None
        except Exception:  # noqa: BLE001
            pass
    return base, token


def _server_post(
    base: str, token: Optional[str], path: str, payload: dict, timeout: float
):
    """POST to qatlasd, preferring the qatlas client's shared plugin layer
    (auth header + version negotiation + TLS handling). Falls back to a
    plain requests call when the qatlas package is absent."""
    try:
        from qatlas.client.plugins.base import CliContext
        from qatlas.client.pluginsupport import server_request

        request_ctx = CliContext(
            server_base_url=base, token=token or "", request_timeout=timeout
        )
        return server_request(request_ctx, "POST", path, json=payload, write=False)
    except ImportError:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return requests.post(
            f"{base.rstrip('/')}/{path.lstrip('/')}",
            json=payload,
            headers=headers,
            timeout=timeout,
        )


def _run_direct(payload: dict[str, Any]) -> dict[str, Any]:
    settings = get_settings()
    if not settings.postgres_dsn:
        config_path = get_config_path()
        hint = f" ({config_path})" if config_path else " (~/.qatlas/match.yaml not found)"
        raise SystemExit(
            f"error: --direct needs a registry DSN in the match config{hint}; "
            "use server mode instead"
        )
    from .db import PostgresMatchDB
    from .matcher import match_one
    from .models import MatchRequest, outcome_to_entry

    db = PostgresMatchDB(settings.postgres_dsn)
    request = MatchRequest(**payload)
    inputs = [s for s in (x.strip() for x in request.inputs) if s]
    queries = [(s, None) for s in inputs]
    for value, kind in (
        (request.qatlas_id, "qatlas_id"),
        (request.doi, "doi"),
        (request.arxiv_id, "arxiv"),
        (request.openalex_id, "openalex"),
        (request.url, "url"),
        (request.title, "title"),
    ):
        if value is not None and value.strip():
            queries.append((value.strip(), kind))
    results = [
        outcome_to_entry(match_one(db, raw, kind=kind, author=request.author, year=request.year))
        .model_dump()
        for raw, kind in queries
    ]
    return {"results": results}


def _format_paper(paper: dict) -> str:
    bits = []
    if paper.get("title"):
        title = paper["title"]
        if len(title) > 72:
            title = title[:69] + "…"
        bits.append(title)
    if paper.get("year"):
        bits.append(f"({paper['year']})")
    if paper.get("status"):
        bits.append(f"status={paper['status']}")
    if paper.get("has_md"):
        bits.append("md:yes")
    for key, label in (("doi", "doi"), ("arxiv_id", "arxiv"), ("openalex_id", "openalex")):
        if paper.get(key):
            bits.append(f"{label}:{paper[key]}")
    return "  " + " ".join(bits)


def _print_human(data: dict[str, Any]) -> None:
    results = data.get("results") or []
    for r in results:
        head = r.get("input", "")
        if r.get("matched") and not r.get("ambiguous"):
            print(f"matched: {head} -> {r.get('qatlas_id')} via {r.get('method')}")
            if r.get("paper"):
                print(_format_paper(r["paper"]))
        elif r.get("matched") and r.get("ambiguous"):
            cands = r.get("candidates") or []
            print(f"ambiguous: {head} -> {len(cands)} papers share this identity via {r.get('method')}")
            for c in cands:
                print(f"  - {c.get('paper_id')}  " + _format_paper(c).strip())
        else:
            detail = r.get("reason") or "no match"
            norm = r.get("normalized")
            if norm and norm != head:
                detail += f" (kind={r.get('kind')}, normalized={norm})"
            elif r.get("kind"):
                detail += f" (kind={r.get('kind')})"
            print(f"no match: {head} — {detail}")


def main(argv: list[str] | None = None, ctx: Optional[object] = None) -> int:
    prog = "qatlas match" if ctx is not None else "qatlas-match"
    parser = build_parser(prog)
    args = parser.parse_args(argv if argv is not None else sys.argv[1:])

    payload = _build_payload(args)
    if payload is None:
        parser.error("nothing to match: pass INPUTs and/or one of --doi/--arxiv/--openalex/--qatlas-id/--url/--title")

    if args.direct:
        try:
            data = _run_direct(payload)
        except SystemExit as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        except Exception as exc:  # noqa: BLE001
            print(f"error: direct match failed: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
    else:
        base, token = _resolve_server(args, ctx)
        if not (base and token):
            print(
                "error: no qatlasd server/token could be resolved. Run "
                "`qatlas auth login` first, or pass --server/--token (or use "
                "--direct on the deployment host).",
                file=sys.stderr,
            )
            return 2
        try:
            resp = _server_post(base, token, "/api/papers/match", payload, args.request_timeout)
            resp.raise_for_status()
            data = resp.json()
        except requests.RequestException as exc:
            print(f"error: server match failed: {exc}", file=sys.stderr)
            return 1
        except Exception as exc:  # noqa: BLE001
            print(f"error: server match failed: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        _print_human(data)

    results = data.get("results") or []
    return 0 if any(r.get("matched") for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
