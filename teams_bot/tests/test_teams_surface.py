"""Tests for teams_bot.surfaces.teams."""
from __future__ import annotations

import pytest

from teams_bot.fanout import RateLimited
from teams_bot.tests._aiohttp_mock import (
    FakeResponse,
    FakeSession,
    patch_aiohttp_client_session,
)


_CATALOG_BODY = {
    "value": [
        {
            "id": "app-1",
            "displayName": "HR Companion",
            "appDefinitions": [
                {
                    "shortDescription": "answers HR questions",
                    "publisher": {"name": "Contoso HR"},
                    "declarativeCopilots": [{"id": "dc-1"}],
                    "bot": {"id": "bot-1"},
                }
            ],
        },
        {
            # Org-catalog app NOT installed by the user — should be filtered out.
            "id": "app-2",
            "displayName": "Tenant-only",
            "appDefinitions": [{"description": "x", "publisher": {"name": "p"}}],
        },
    ]
}

_INSTALLED_BODY = {
    "value": [
        {"teamsApp": {"id": "app-1"}, "teamsAppDefinition": {"id": "def-1"}},
    ]
}


# --- Tests --------------------------------------------------------------------

async def test_happy_path_emits_declarative_and_custom_engine(
    monkeypatch: pytest.MonkeyPatch
) -> None:
    from teams_bot.surfaces import teams as mod

    sess = FakeSession([
        ("GET", "https://graph.microsoft.com/v1.0/appCatalogs/teamsApps",
         FakeResponse(200, _CATALOG_BODY)),
        ("GET", "https://graph.microsoft.com/v1.0/me/teamwork/installedApps",
         FakeResponse(200, _INSTALLED_BODY)),
    ])
    patch_aiohttp_client_session(monkeypatch, mod, sess)

    rows = await mod.list_teams_agents("graph-tok", {})

    assert len(rows) == 2  # one declarative + one custom_engine
    kinds = {r["kind"] for r in rows}
    assert kinds == {"declarative", "custom_engine"}
    row = rows[0]
    assert row["surface"] == "teams"
    assert row["id"] == "app-1"
    assert row["name"] == "HR Companion"
    assert row["description"] == "answers HR questions"
    assert row["owner"] == "Contoso HR"
    assert "app-1" in row["deepLink"]


async def test_429_raises_rate_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    from teams_bot.surfaces import teams as mod

    sess = FakeSession([
        ("GET", "https://graph.microsoft.com/v1.0/appCatalogs/teamsApps",
         FakeResponse(429, {}, headers={"Retry-After": "4"})),
    ])
    patch_aiohttp_client_session(monkeypatch, mod, sess)

    with pytest.raises(RateLimited) as ei:
        await mod.list_teams_agents("graph-tok", {})
    assert ei.value.retry_after == 4.0


async def test_empty_catalog_returns_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    from teams_bot.surfaces import teams as mod

    sess = FakeSession([
        ("GET", "https://graph.microsoft.com/v1.0/appCatalogs/teamsApps",
         FakeResponse(200, {"value": []})),
    ])
    patch_aiohttp_client_session(monkeypatch, mod, sess)

    rows = await mod.list_teams_agents("graph-tok", {})
    assert rows == []


async def test_non_teams_surface_filter_returns_empty(
    monkeypatch: pytest.MonkeyPatch
) -> None:
    from teams_bot.surfaces import teams as mod

    sess = FakeSession([])
    patch_aiohttp_client_session(monkeypatch, mod, sess)

    rows = await mod.list_teams_agents("graph-tok", {"surface": "fabric"})
    assert rows == []
    assert sess.requests == []


async def test_v1_400_falls_back_to_beta(monkeypatch: pytest.MonkeyPatch) -> None:
    from teams_bot.surfaces import teams as mod

    sess = FakeSession([
        ("GET", "https://graph.microsoft.com/v1.0/appCatalogs/teamsApps",
         FakeResponse(400, {})),
        ("GET", "https://graph.microsoft.com/beta/appCatalogs/teamsApps",
         FakeResponse(200, _CATALOG_BODY)),
        ("GET", "https://graph.microsoft.com/v1.0/me/teamwork/installedApps",
         FakeResponse(200, _INSTALLED_BODY)),
    ])
    patch_aiohttp_client_session(monkeypatch, mod, sess)

    rows = await mod.list_teams_agents("graph-tok", {})
    assert len(rows) == 2
