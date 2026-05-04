"""Tests for teams_bot.surfaces.copilot_studio.

Mocks BAP environments via FakeSession and ``obo._get_cca`` via monkeypatch
so the lazy Dataverse OBO can be exercised without a real cert / MSAL call.
"""
from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from teams_bot.fanout import RateLimited
from teams_bot.tests._aiohttp_mock import (
    FakeResponse,
    FakeSession,
    patch_aiohttp_client_session,
)


_ENV_BODY = {
    "value": [
        {
            "id": "/providers/.../envs/E1",
            "name": "E1",
            "properties": {
                "linkedEnvironmentMetadata": {
                    "instanceApiUrl": "https://org-e1.crm.dynamics.com/"
                }
            },
        }
    ]
}

_BOT_BODY = {
    "value": [
        {
            "botid": "b-1",
            "name": "HR Onboarding",
            "description": "onboards new hires",
            "_ownerid_value": "owner-guid",
        }
    ]
}


@pytest.fixture
def stub_obo(monkeypatch: pytest.MonkeyPatch):
    """Patch obo._get_cca so the surface gets a Dataverse token without MSAL."""
    from teams_bot import obo as obo_mod

    fake_cca = MagicMock()
    fake_cca.acquire_token_on_behalf_of.return_value = {"access_token": "dv-tok"}
    monkeypatch.setattr(obo_mod, "_get_cca", lambda: fake_cca)
    return fake_cca


# --- Tests --------------------------------------------------------------------

async def test_happy_path_returns_normalized_row(
    monkeypatch: pytest.MonkeyPatch, stub_obo
) -> None:
    from teams_bot.surfaces import copilot_studio as mod

    sess = FakeSession([
        ("GET", "https://api.bap.microsoft.com/", FakeResponse(200, _ENV_BODY)),
        ("GET", "https://org-e1.crm.dynamics.com/api/data/v9.2/bots",
         FakeResponse(200, _BOT_BODY)),
    ])
    patch_aiohttp_client_session(monkeypatch, mod, sess)

    rows = await mod.list_copilot_studio_agents("bap-tok", "sso-assert", {})

    assert len(rows) == 1
    row = rows[0]
    assert row["surface"] == "power_platform"
    assert row["id"] == "b-1"
    assert row["name"] == "HR Onboarding"
    assert row["environment"] == "E1"
    assert "E1" in row["deepLink"] and "b-1" in row["deepLink"]


async def test_429_on_envs_raises_rate_limited(
    monkeypatch: pytest.MonkeyPatch, stub_obo
) -> None:
    from teams_bot.surfaces import copilot_studio as mod

    sess = FakeSession([
        ("GET", "https://api.bap.microsoft.com/",
         FakeResponse(429, {}, headers={"Retry-After": "3"})),
    ])
    patch_aiohttp_client_session(monkeypatch, mod, sess)

    with pytest.raises(RateLimited) as ei:
        await mod.list_copilot_studio_agents("bap-tok", "sso-assert", {})
    assert ei.value.retry_after == 3.0


async def test_empty_envs_returns_empty(
    monkeypatch: pytest.MonkeyPatch, stub_obo
) -> None:
    from teams_bot.surfaces import copilot_studio as mod

    sess = FakeSession([
        ("GET", "https://api.bap.microsoft.com/", FakeResponse(200, {"value": []})),
    ])
    patch_aiohttp_client_session(monkeypatch, mod, sess)

    rows = await mod.list_copilot_studio_agents("bap-tok", "sso-assert", {})
    assert rows == []


async def test_surface_filter_short_circuits(
    monkeypatch: pytest.MonkeyPatch, stub_obo
) -> None:
    from teams_bot.surfaces import copilot_studio as mod

    sess = FakeSession([])  # any call would raise
    patch_aiohttp_client_session(monkeypatch, mod, sess)

    rows = await mod.list_copilot_studio_agents(
        "bap-tok", "sso-assert", {"surface": "fabric"}
    )
    assert rows == []
    assert sess.requests == []


async def test_dataverse_obo_denied_skips_env(
    monkeypatch: pytest.MonkeyPatch
) -> None:
    """When MSAL returns no access_token for an env, the surface skips it cleanly."""
    from teams_bot import obo as obo_mod
    from teams_bot.surfaces import copilot_studio as mod

    fake_cca = MagicMock()
    fake_cca.acquire_token_on_behalf_of.return_value = {
        "error": "invalid_grant",
        "error_description": "user lacks PP role",
    }
    monkeypatch.setattr(obo_mod, "_get_cca", lambda: fake_cca)

    sess = FakeSession([
        ("GET", "https://api.bap.microsoft.com/", FakeResponse(200, _ENV_BODY)),
    ])
    patch_aiohttp_client_session(monkeypatch, mod, sess)

    rows = await mod.list_copilot_studio_agents("bap-tok", "sso-assert", {})
    assert rows == []  # env skipped, no exception
