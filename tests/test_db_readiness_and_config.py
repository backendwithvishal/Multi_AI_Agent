"""Regression tests for database readiness, status degradation, fallback control, and URL encoding."""

import pytest
from fastapi import Response
from httpx import ASGITransport, AsyncClient

from app import app
from tripmate.cache.redis_cache import hybrid_cache
from tripmate.config.settings import Settings, settings
from tripmate.database import initialize_checkpointer


@pytest.mark.asyncio
async def test_v1_readiness_returns_503_when_db_is_down(monkeypatch):
    """Readiness must fail with 503 not_ready whenever the database is not connected."""
    monkeypatch.setattr(
        "tripmate.api.v1.routes.health.check_db_health",
        lambda: {
            "status": "unhealthy",
            "connected": False,
            "error": "connection refused",
        },
    )

    async def healthy_ping():
        return True

    monkeypatch.setattr(hybrid_cache, "ping", healthy_ping)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/api/v1/readiness")
        assert resp.status_code == 503
        data = resp.json()
        assert data["status"] == "not_ready"
        assert data["database"]["connected"] is False


@pytest.mark.asyncio
async def test_v1_readiness_returns_503_when_db_disabled_even_in_dev(monkeypatch):
    """Readiness must never report ready while DB is disabled/disconnected, even in development."""
    monkeypatch.setattr(settings, "APP_ENV", "development")
    monkeypatch.setattr(
        "tripmate.api.v1.routes.health.check_db_health",
        lambda: {
            "status": "disabled",
            "connected": False,
            "error": "Database connection settings are missing.",
        },
    )

    async def healthy_ping():
        return True

    monkeypatch.setattr(hybrid_cache, "ping", healthy_ping)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/api/v1/readiness")
        assert resp.status_code == 503
        assert resp.json()["status"] == "not_ready"


@pytest.mark.asyncio
async def test_v1_readiness_returns_503_when_redis_is_down(monkeypatch):
    """Readiness must return 503 not_ready when Redis is disconnected."""
    monkeypatch.setattr(
        "tripmate.api.v1.routes.health.check_db_health",
        lambda: {"status": "healthy", "connected": True, "message": "ok"},
    )

    async def failed_ping():
        return False

    monkeypatch.setattr(hybrid_cache, "ping", failed_ping)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/api/v1/readiness")
        assert resp.status_code == 503
        data = resp.json()
        assert data["status"] == "not_ready"
        assert data["cache_connected"] is False


@pytest.mark.asyncio
async def test_v1_status_reports_degraded_when_db_disconnected(monkeypatch):
    """GET /api/v1/status must report DEGRADED when the database is disabled or down."""
    monkeypatch.setattr(
        "tripmate.api.v1.routes.status.check_db_health",
        lambda: {
            "status": "disabled",
            "connected": False,
            "error": "Database is not connected.",
        },
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/api/v1/status")
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["status"] == "DEGRADED"
        assert data["database"]["connected"] is False


def test_memory_fallback_requires_explicit_flag(monkeypatch):
    """MemorySaver fallback is forbidden unless ALLOW_MEMORY_FALLBACK=true."""
    monkeypatch.setenv("RUN_LIVE_DB_TESTS", "1")
    monkeypatch.setattr(settings, "APP_ENV", "development")
    monkeypatch.setattr(settings, "ENV", "dev")
    monkeypatch.setattr(settings, "POSTGRES_HOST", "postgres")
    monkeypatch.setattr(settings, "POSTGRES_PORT", 5432)
    monkeypatch.setattr(settings, "POSTGRES_USER", "my_user")
    monkeypatch.setattr(settings, "POSTGRES_PASSWORD", "super_secret_pw")
    monkeypatch.setattr(settings, "POSTGRES_DB", "my_db")
    monkeypatch.setattr(
        settings,
        "DATABASE_URL",
        "postgresql://my_user:super_secret_pw@localhost:9999/my_db",
    )
    monkeypatch.setattr(settings, "ALLOW_MEMORY_FALLBACK", False)

    with pytest.raises(RuntimeError) as exc_info:
        initialize_checkpointer()

    err = str(exc_info.value)
    assert "host=" in err
    assert "port=" in err
    assert "user='my_user'" in err
    assert "database='my_db'" in err
    assert "super_secret_pw" not in err

    monkeypatch.setattr(settings, "ALLOW_MEMORY_FALLBACK", True)
    saver = initialize_checkpointer()
    assert saver is not None


def test_settings_percent_encodes_special_chars_in_password():
    """Passwords with @ : / # % ? space must be percent-encoded when building DATABASE_URL."""
    s = Settings(
        APP_ENV="development",
        POSTGRES_HOST="postgres",
        POSTGRES_PORT=5432,
        POSTGRES_USER="neondb_owner",
        POSTGRES_PASSWORD="p@ss:/#%? word",
        POSTGRES_DB="Trip_Agent_db",
        DATABASE_URL=None,
    )
    url = s.build_database_url()
    assert url is not None
    assert "p%40ss%3A%2F%23%25%3F+word" in url
    assert url.endswith("@postgres:5432/Trip_Agent_db")
