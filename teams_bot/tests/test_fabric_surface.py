"""Tests for teams_bot.surfaces.fabric."""
from __future__ import annotations

import pytest

from teams_bot.fanout import RateLimited
from teams_bot.tests._aiohttp_mock import (
    FakeResponse,
    FakeSession,
    patch_aiohttp_client_session,
)


_WS_BODY = {
    "value": [{"id": "ws-1", "displayName": "Marketing"}],
    # No continuationUri → single page.
}

_DATA_AGENT_BODY = {
    "value": [
        {
            "id": "da-1",
            "displayName": "Pipeline Coach",
            "description": "answers data ops questions",
            "defaultIdentity": {"userPrincipalName": "ops@example.com"},
        }
    ],
}

_OPS_AGENT_BODY = {
    "value": [
        {
            "id": "op-1",
            "displayName": "Ops Agent",
            "description": "",
            "defaultIdentity": {"userPrincipalName": "ops2@example.com"},
        }
    ],
}


# --- Tests --------------------------------------------------------------------

async def test_happy_path_returns_both_agent_types(
    monkeypatch: pytest.MonkeyPatch
) -> None:
    from teams_bot.surfaces import fabric as mod

    sess = FakeSession([
        ("GET", "https://api.fabric.microsoft.com/v1/workspaces?", FakeResponse(200, _WS_BODY)),
        ("GET", "https://api.fabric.microsoft.com/v1/workspaces", FakeResponse(200, _WS_BODY)),
        ("GET", "https://api.fabric.microsoft.com/v1/workspaces/ws-1/items?type=DataAgent",
         FakeResponse(200, _DATA_AGENT_BODY)),
        ("GET", "https://api.fabric.microsoft.com/v1/workspaces/ws-1/items?type=OperationsAgent",
         FakeResponse(200, _OPS_AGENT_BODY)),
    ])
    patch_aiohttp_client_session(monkeypatch, mod, sess)

    rows = await mod.list_fabric_agents("fabric-tok", {})

    assert len(rows) == 2
    types_seen = {r["type"] for r in rows}
    assert types_seen == {"DataAgent", "OperationsAgent"}
    da = next(r for r in rows if r["type"] == "DataAgent")
    assert da["surface"] == "fabric"
    assert da["id"] == "da-1"
    assert da["name"] == "Pipeline Coach"
    assert da["workspace"] == "Marketing"
    assert da["owner"] == "ops@example.com"
    assert "ws-1" in da["deepLink"] and "da-1" in da["deepLink"]


async def test_429_raises_rate_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    from teams_bot.surfaces import fabric as mod

    sess = FakeSession([
        ("GET", "https://api.fabric.microsoft.com/v1/workspaces",
         FakeResponse(429, {}, headers={"Retry-After": "1.5"})),
    ])
    patch_aiohttp_client_session(monkeypatch, mod, sess)

    with pytest.raises(RateLimited) as ei:
        await mod.list_fabric_agents("fabric-tok", {})
    assert ei.value.retry_after == 1.5


async def test_no_workspaces_returns_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    from teams_bot.surfaces import fabric as mod

    sess = FakeSession([
        ("GET", "https://api.fabric.microsoft.com/v1/workspaces",
         FakeResponse(200, {"value": []})),
    ])
    patch_aiohttp_client_session(monkeypatch, mod, sess)

    rows = await mod.list_fabric_agents("fabric-tok", {})
    assert rows == []


async def test_non_fabric_surface_filter_returns_empty(
    monkeypatch: pytest.MonkeyPatch
) -> None:
    from teams_bot.surfaces import fabric as mod

    sess = FakeSession([])  # any call would raise
    patch_aiohttp_client_session(monkeypatch, mod, sess)

    rows = await mod.list_fabric_agents("fabric-tok", {"surface": "teams"})
    assert rows == []
    assert sess.requests == []
