"""Service tests via FastAPI TestClient + FakeDB (no network, no DB)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from qatlas_match.config import Settings
from qatlas_match.service.app import create_app

from test_matcher import FakeDB, P1  # reuse the fake registry


@pytest.fixture()
def client():
    return TestClient(
        create_app(settings=Settings(service_token="secret"), db=FakeDB([P1]))
    )


@pytest.fixture()
def open_client():
    return TestClient(create_app(settings=Settings(), db=FakeDB([P1])))


def test_healthz(open_client):
    # FakeDB has no healthy() attr path issues: duck-typed via getattr.
    body = open_client.get("/healthz").json()
    assert body["version"]
    assert "db" in body


def test_match_requires_token(client):
    resp = client.post("/v1/match", json={"inputs": ["2401.12345"]})
    assert resp.status_code == 401


def test_match_with_token(client):
    resp = client.post(
        "/v1/match",
        json={"inputs": ["2401.12345", "https://arxiv.org/abs/2401.12345"]},
        headers={"Authorization": "Bearer secret"},
    )
    assert resp.status_code == 200
    results = resp.json()["results"]
    assert len(results) == 2
    assert all(r["matched"] for r in results)
    assert all(r["qatlas_id"] == P1.paper_id for r in results)
    assert results[0]["paper"]["has_md"] is True


def test_typed_fields(client):
    resp = client.post(
        "/v1/match",
        json={"title": "quantum error correction FOR beginners", "year": 2010},
        headers={"Authorization": "Bearer secret"},
    )
    assert resp.status_code == 200
    (r,) = resp.json()["results"]
    assert r["kind"] == "title" and r["matched"] and r["qatlas_id"] == P1.paper_id


def test_empty_request_400(client):
    resp = client.post("/v1/match", json={}, headers={"Authorization": "Bearer secret"})
    assert resp.status_code == 400


def test_no_match_entry_not_error(client):
    resp = client.post(
        "/v1/match",
        json={"inputs": ["10.9999/nope"]},
        headers={"Authorization": "Bearer secret"},
    )
    assert resp.status_code == 200
    (r,) = resp.json()["results"]
    assert r["matched"] is False and r["reason"]


def test_inputs_capped(client):
    resp = client.post(
        "/v1/match",
        json={"inputs": [f"10.1/x{i}" for i in range(51)]},
        headers={"Authorization": "Bearer secret"},
    )
    assert resp.status_code == 400


def test_missing_db_503(tmp_path):
    c = TestClient(create_app(settings=Settings(), db=None))
    resp = c.post("/v1/match", json={"inputs": ["2401.12345"]})
    assert resp.status_code == 503
