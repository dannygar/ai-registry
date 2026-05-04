"""Tests for teams_bot.surfaces.foundry.

Mocks ARG via FakeSession and ``azure.ai.projects.aio.AIProjectClient`` via
``sys.modules`` so the test does not require azure-ai-projects to be
installed.
"""
from __future__ import annotations

import sys
import types
from typing import Any
from unittest.mock import MagicMock

import pytest

from teams_bot.fanout import RateLimited
from teams_bot.tests._aiohttp_mock import (
    FakeResponse,
    FakeSession,
    patch_aiohttp_client_session,
)


# --- Stub azure.ai.projects.aio + azure.core.credentials before import ---------
def _install_azure_stubs() -> tuple[MagicMock, list]:
    """Install MagicMock substitutes for azure SDKs; return (client_factory, agents)."""
    agents: list[Any] = []

    class _FakeAgentsAPI:
        def list_agents(self):
            async def _gen():
                for a in agents:
                    yield a
            return _gen()

    class _FakeClient:
        def __init__(self, *_a: Any, **_kw: Any) -> None:
            self.agents = _FakeAgentsAPI()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc: Any) -> None:
            return None

    aio_mod = types.ModuleType("azure.ai.projects.aio")
    aio_mod.AIProjectClient = _FakeClient  # type: ignore[attr-defined]
    projects_mod = types.ModuleType("azure.ai.projects")
    projects_mod.aio = aio_mod  # type: ignore[attr-defined]
    ai_mod = types.ModuleType("azure.ai")
    ai_mod.projects = projects_mod  # type: ignore[attr-defined]
    azure_mod = types.ModuleType("azure")
    azure_mod.ai = ai_mod  # type: ignore[attr-defined]

    # azure.core.credentials.AccessToken (StaticTokenCredential.get_token uses it).
    creds_mod = types.ModuleType("azure.core.credentials")

    class _FakeAccessToken:
        def __init__(self, token: str, expires_on: int) -> None:
            self.token = token
            self.expires_on = expires_on

    creds_mod.AccessToken = _FakeAccessToken  # type: ignore[attr-defined]
    core_mod = types.ModuleType("azure.core")
    core_mod.credentials = creds_mod  # type: ignore[attr-defined]
    azure_mod.core = core_mod  # type: ignore[attr-defined]

    sys.modules.setdefault("azure", azure_mod)
    sys.modules["azure.ai"] = ai_mod
    sys.modules["azure.ai.projects"] = projects_mod
    sys.modules["azure.ai.projects.aio"] = aio_mod
    sys.modules["azure.core"] = core_mod
    sys.modules["azure.core.credentials"] = creds_mod

    return _FakeClient, agents


_install_azure_stubs()  # populated agents list is rebuilt per test


@pytest.fixture
def fake_agents(monkeypatch: pytest.MonkeyPatch):
    """Provide a list of fake agents that the stubbed client will yield."""
    agents: list[Any] = []

    class _FakeAgentsAPI:
        def list_agents(self):
            async def _gen():
                for a in agents:
                    yield a
            return _gen()

    class _FakeClient:
        def __init__(self, *_a: Any, **_kw: Any) -> None:
            self.agents = _FakeAgentsAPI()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc: Any) -> None:
            return None

    sys.modules["azure.ai.projects.aio"].AIProjectClient = _FakeClient  # type: ignore[attr-defined]
    return agents


_ARG_BODY = {
    "data": [
        {
            "id": "/subscriptions/s1/.../projA",
            "name": "projA",
            "location": "eastus",
            "properties": {"endpoints": {"Azure AI Project API": "https://projA.api/"}},
        }
    ]
}


def _make_agent(**kw: Any) -> Any:
    a = types.SimpleNamespace()
    for k, v in kw.items():
        setattr(a, k, v)
    return a


# --- Tests --------------------------------------------------------------------

async def test_happy_path_returns_normalized_row(
    monkeypatch: pytest.MonkeyPatch, fake_agents
) -> None:
    from teams_bot.surfaces import foundry as mod

    fake_agents.append(_make_agent(
        id="ag-1", name="HR Bot", description="onboarding helper",
        metadata={"owner": "alice@example.com"}, model="gpt-4o-mini",
    ))
    sess = FakeSession([
        ("POST", "https://management.azure.com/", FakeResponse(200, _ARG_BODY)),
    ])
    patch_aiohttp_client_session(monkeypatch, mod, sess)

    rows = await mod.list_foundry_agents("arm-tok", "foundry-tok", {})

    assert len(rows) == 1
    row = rows[0]
    assert row["surface"] == "foundry"
    assert row["id"] == "ag-1"
    assert row["name"] == "HR Bot"
    assert row["description"] == "onboarding helper"
    assert row["owner"] == "alice@example.com"
    assert row["model"] == "gpt-4o-mini"
    assert row["project"] == "projA"
    assert "ag-1" in row["deepLink"] and "projA" in row["deepLink"]


async def test_429_raises_rate_limited(
    monkeypatch: pytest.MonkeyPatch, fake_agents
) -> None:
    from teams_bot.surfaces import foundry as mod

    sess = FakeSession([
        ("POST", "https://management.azure.com/",
         FakeResponse(429, {}, headers={"Retry-After": "2.5"})),
    ])
    patch_aiohttp_client_session(monkeypatch, mod, sess)

    with pytest.raises(RateLimited) as ei:
        await mod.list_foundry_agents("arm-tok", "foundry-tok", {})
    assert ei.value.retry_after == 2.5


async def test_no_projects_returns_empty(
    monkeypatch: pytest.MonkeyPatch, fake_agents
) -> None:
    from teams_bot.surfaces import foundry as mod

    sess = FakeSession([
        ("POST", "https://management.azure.com/", FakeResponse(200, {"data": []})),
    ])
    patch_aiohttp_client_session(monkeypatch, mod, sess)

    rows = await mod.list_foundry_agents("arm-tok", "foundry-tok", {})
    assert rows == []


async def test_surface_filter_short_circuits(
    monkeypatch: pytest.MonkeyPatch, fake_agents
) -> None:
    from teams_bot.surfaces import foundry as mod

    # Should NOT make any HTTP call when surface filter excludes foundry.
    sess = FakeSession([])  # empty routes — any call would raise
    patch_aiohttp_client_session(monkeypatch, mod, sess)

    rows = await mod.list_foundry_agents("arm-tok", "foundry-tok", {"surface": "fabric"})
    assert rows == []
    assert sess.requests == []
