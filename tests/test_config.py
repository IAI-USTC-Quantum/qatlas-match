"""Config loading tests (offline, tmp files)."""

from __future__ import annotations

from pathlib import Path

from qatlas_match.config import Settings, get_config_path, get_settings


def test_defaults_when_no_file(tmp_path: Path):
    s = get_settings([tmp_path / "missing.yaml"])
    assert s == Settings()
    assert get_config_path([tmp_path / "missing.yaml"]) is None


def test_reads_match_section(tmp_path: Path):
    path = tmp_path / "match.yaml"
    path.write_text(
        """
unrelated: true
match:
  service_token: abc
  service_port: 8601
  postgres_dsn: postgresql://qatlas:x@postgres:5432/qatlas
""",
        encoding="utf-8",
    )
    s = get_settings([path])
    assert s.service_token == "abc"
    assert s.service_port == 8601
    assert s.postgres_dsn.startswith("postgresql://qatlas:")
    assert get_config_path([path]) == path


def test_nested_postgres_dsn(tmp_path: Path):
    path = tmp_path / "match.yaml"
    path.write_text(
        "match:\n  postgres:\n    dsn: postgresql://u:p@h:5432/d\n",
        encoding="utf-8",
    )
    s = get_settings([path])
    assert s.postgres_dsn == "postgresql://u:p@h:5432/d"


def test_first_existing_path_wins(tmp_path: Path):
    a = tmp_path / "a.yaml"
    b = tmp_path / "b.yaml"
    a.write_text("match:\n  service_port: 1111\n", encoding="utf-8")
    b.write_text("match:\n  service_port: 2222\n", encoding="utf-8")
    assert get_settings([a, b]).service_port == 1111


def test_broken_yaml_falls_back_to_defaults(tmp_path: Path):
    path = tmp_path / "bad.yaml"
    path.write_text("match: [unclosed\n  :", encoding="utf-8")
    assert get_settings([path]) == Settings()


def test_unknown_keys_ignored_and_empty_strings_none(tmp_path: Path):
    path = tmp_path / "m.yaml"
    path.write_text(
        "match:\n  mystery: 1\n  service_token: ''\n", encoding="utf-8"
    )
    s = get_settings([path])
    assert s.service_token is None
