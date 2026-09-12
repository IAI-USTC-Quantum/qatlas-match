"""Offline-only test suite: no network, no real Postgres.

The autouse fixture fails any test that slips a real HTTP request
through ``requests`` (mirrors qatlas-search's conftest). FastAPI calls
go through TestClient's ASGI transport and are unaffected.
"""

from __future__ import annotations

import pytest
import requests.sessions


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def _fail(*args, **kwargs):
        pytest.fail("unexpected network request in offline test")

    monkeypatch.setattr(requests.sessions.Session, "request", _fail)
