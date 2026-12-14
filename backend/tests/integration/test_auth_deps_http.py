"""HTTP-level tests for temporary auth dependency behavior (header checks)."""
from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from codescope.api.deps import get_current_user_id
from codescope.config import get_settings


def _make_test_app() -> FastAPI:
    app = FastAPI()

    @app.get("/t")
    async def t(user_id=__import__("fastapi").Depends(get_current_user_id)):
        return {"ok": True, "user": str(user_id)}

    return app


@pytest.mark.parametrize("env", ["development", "test"])
def test_missing_x_user_id_returns_401_in_nonprod(monkeypatch, env):
    monkeypatch.setenv("ENVIRONMENT", env)
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://codescope:changeme@localhost:5432/codescope")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setenv("LOG_FORMAT", "console")
    get_settings.cache_clear()
    try:
        app = _make_test_app()
        client = TestClient(app)
        r = client.get("/t")
        assert r.status_code == 401
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize("env", ["development", "test"])
def test_malformed_x_user_id_returns_401_in_nonprod(monkeypatch, env):
    monkeypatch.setenv("ENVIRONMENT", env)
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://codescope:changeme@localhost:5432/codescope")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setenv("LOG_FORMAT", "console")
    get_settings.cache_clear()
    try:
        app = _make_test_app()
        client = TestClient(app)
        r = client.get("/t", headers={"X-User-Id": "not-a-uuid"})
        assert r.status_code == 401
    finally:
        get_settings.cache_clear()


def test_x_user_id_rejected_in_production(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DEBUG", "false")
    monkeypatch.setenv("DATABASE_ECHO", "false")
    monkeypatch.setenv("LOG_FORMAT", "json")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://codescope:strongpass@localhost:5432/codescope")
    monkeypatch.setenv("REDIS_URL", "redis://:strongpass@localhost:6379/0")
    monkeypatch.setenv("DASHBOARD_SESSION_SECRET", "test-prod-session-secret")
    get_settings.cache_clear()
    try:
        app = _make_test_app()
        client = TestClient(app)
        r = client.get("/t", headers={"X-User-Id": str(uuid.uuid4())})
        assert r.status_code == 401
        assert "authentication required" in r.text.lower()
    finally:
        get_settings.cache_clear()
