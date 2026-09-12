"""CLI tests: server mode (mocked HTTP) and direct mode (monkeypatched db)."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

import qatlas_match.cli as cli


class _FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests

            raise requests.HTTPError(f"status {self.status_code}")

    def json(self):
        return self._payload


MATCHED_PAYLOAD = {
    "results": [
        {
            "input": "2401.12345",
            "kind": "arxiv",
            "normalized": "2401.12345",
            "matched": True,
            "qatlas_id": "qa_01aaaaaaaaaaaaaaaaaaaaaaaa",
            "method": "arxiv_exact",
            "ambiguous": False,
            "paper": {
                "paper_id": "qa_01aaaaaaaaaaaaaaaaaaaaaaaa",
                "title": "Quantum Error Correction for Beginners",
                "year": 2010,
                "status": "ready",
                "has_md": True,
            },
            "candidates": [],
            "truncated": False,
            "reason": None,
        },
        {
            "input": "10.9999/nope",
            "kind": "doi",
            "normalized": "10.9999/nope",
            "matched": False,
            "qatlas_id": None,
            "method": None,
            "ambiguous": False,
            "paper": None,
            "candidates": [],
            "truncated": False,
            "reason": "no paper with this DOI",
        },
    ]
}


class TestServerMode:
    @pytest.fixture()
    def post_mock(self, monkeypatch):
        calls = []
        mock = MagicMock(side_effect=lambda *a, **kw: _FakeResponse(MATCHED_PAYLOAD))
        monkeypatch.setattr(cli, "_server_post", mock)
        monkeypatch.setattr(
            cli, "_resolve_server", lambda args, ctx=None: ("https://qatlas.example", "tok")
        )
        return calls

    def test_human_output_and_exit_codes(self, post_mock, capsys):
        code = cli.main(["2401.12345", "10.9999/nope"])
        out = capsys.readouterr().out
        assert code == 0  # at least one matched
        assert "matched: 2401.12345 -> qa_01aaaaaaaaaaaaaaaaaaaaaaaa via arxiv_exact" in out
        assert "no match: 10.9999/nope" in out
        assert "md:yes" in out

    def test_json_output(self, post_mock, capsys):
        code = cli.main(["2401.12345", "--json"])
        out = capsys.readouterr().out
        assert code == 0
        assert json.loads(out) == MATCHED_PAYLOAD

    def test_payload_shape(self, post_mock):
        cli.main(["--title", "Some Title Here", "--author", "Nielsen", "--year", "2010"])
        payload = cli._server_post.call_args.args[3]
        assert payload["title"] == "Some Title Here"
        assert payload["author"] == "Nielsen"
        assert payload["year"] == 2010

    def test_no_match_exit_1(self, monkeypatch, capsys):
        monkeypatch.setattr(
            cli,
            "_server_post",
            lambda *a, **kw: _FakeResponse({"results": [MATCHED_PAYLOAD["results"][1]]}),
        )
        monkeypatch.setattr(
            cli, "_resolve_server", lambda args, ctx=None: ("https://x", "t")
        )
        assert cli.main(["10.9999/nope"]) == 1

    def test_missing_server_config_exit_2(self, monkeypatch, capsys):
        monkeypatch.setattr(cli, "_resolve_server", lambda args, ctx=None: (None, None))
        assert cli.main(["2401.12345"]) == 2
        assert "auth login" in capsys.readouterr().err

    def test_usage_error_exit_2(self, capsys):
        with pytest.raises(SystemExit) as exc:
            cli.main([])
        assert exc.value.code == 2


class TestDirectMode:
    def test_direct_uses_local_matcher(self, monkeypatch, capsys):
        from test_matcher import FakeDB, P1

        captured = {}

        class FakeDBHandle(FakeDB):
            def __init__(self, dsn):
                captured["dsn"] = dsn
                super().__init__([P1])

        monkeypatch.setattr(
            cli,
            "get_settings",
            lambda: type("S", (), {"postgres_dsn": "postgresql://u:p@h:5432/d"})(),
        )
        # _run_direct imports PostgresMatchDB from qatlas_match.db at call
        # time, so swapping the module attribute reroutes it to the fake.
        import qatlas_match.db as db_mod

        monkeypatch.setattr(db_mod, "PostgresMatchDB", FakeDBHandle)
        code = cli.main(["2401.12345", "--direct"])
        out = capsys.readouterr().out
        assert code == 0
        assert captured["dsn"].startswith("postgresql://u:p@h")
        assert "qa_01aaaaaaaaaaaaaaaaaaaaaaaa" in out

    def test_direct_without_dsn_exit_2(self, monkeypatch, capsys):
        monkeypatch.setattr(cli, "get_settings", lambda: type("S", (), {"postgres_dsn": ""})())
        assert cli.main(["2401.12345", "--direct"]) == 2


class TestHelp:
    def test_help_documents_rules(self, capsys):
        with pytest.raises(SystemExit) as exc:
            cli.main(["--help"])
        assert exc.value.code == 0
        text = capsys.readouterr().out
        assert "EVERY word must match" in text
        assert "Exit codes" in text

    def test_plugin_prog(self):
        class Ctx:
            server_base_url = "https://x"
            token = "t"

        parser = cli.build_parser("qatlas match")
        assert parser.prog == "qatlas match"
