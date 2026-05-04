"""Smoke tests for teams_bot.start_server (aiohttp app factory).

Skipped gracefully when ``microsoft-agents-hosting-aiohttp`` is not installed
in the environment — the test asserts ``/healthz`` returns 200 and an unsigned
``POST /api/messages`` is rejected with 401.
"""
from __future__ import annotations

import pytest

# Skip the whole module if the SDK is not available — start_server's
# /api/messages handler imports the SDK lazily, so the test would crash on
# the POST step otherwise.
pytest.importorskip("microsoft.agents.hosting.aiohttp")

from aiohttp import web  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("CARD_STATE_HMAC_KEY", "test-key-32-bytes-long-not-real-")
    monkeypatch.setenv("BOT_APP_ID", "11111111-2222-3333-4444-555555555555")
    monkeypatch.delenv("KEY_VAULT_URL", raising=False)
    monkeypatch.delenv("AUTH_DISABLED", raising=False)


@pytest.mark.asyncio
async def test_healthz_returns_200_without_auth() -> None:
    from teams_bot.start_server import app_factory

    app: web.Application = app_factory()
    async with TestClient(TestServer(app)) as client:
        resp = await client.get("/healthz")
        assert resp.status == 200
        body = await resp.json()
        assert body == {"status": "ok"}


@pytest.mark.asyncio
async def test_messages_endpoint_rejects_unauthenticated_request() -> None:
    from teams_bot.start_server import app_factory

    app: web.Application = app_factory()
    async with TestClient(TestServer(app)) as client:
        resp = await client.post("/api/messages", json={})
        assert resp.status == 401


@pytest.mark.asyncio
async def test_readyz_returns_200_after_startup_hook() -> None:
    from teams_bot.start_server import app_factory

    app: web.Application = app_factory()
    async with TestClient(TestServer(app)) as client:
        # TestServer triggers on_startup before yielding the client, so the
        # ready flag should be True by the time we hit /readyz.
        resp = await client.get("/readyz")
        assert resp.status == 200
