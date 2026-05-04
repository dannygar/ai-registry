"""Unit tests for teams_bot.obo (parallel multi-resource OBO)."""
from __future__ import annotations

import asyncio
from unittest.mock import MagicMock

import pytest

from teams_bot import obo
from teams_bot.obo import OboError, RESOURCES, acquire_all


@pytest.fixture(autouse=True)
def _reset_module_state(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub _get_cca/_load_cert and reset cached singletons between tests."""
    monkeypatch.setattr(obo, "_CERT_MATERIAL", None)
    monkeypatch.setattr(obo, "_CCA", None)
    monkeypatch.setattr(obo, "_load_cert", lambda: ("deadbeef", "-----PEM-----"))


def _ok(scopes: list[str]) -> dict:
    return {"access_token": f"tok-for-{scopes[0]}"}


async def test_acquire_all_returns_token_per_resource(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_cca = MagicMock()
    fake_cca.acquire_token_on_behalf_of.side_effect = lambda _u, scopes: _ok(scopes)
    monkeypatch.setattr(obo, "_get_cca", lambda: fake_cca)

    tokens = await acquire_all("user-assertion")

    assert set(tokens.keys()) == set(RESOURCES.keys())
    assert tokens["arm"] == "tok-for-https://management.azure.com/.default"
    # All 5 OBO calls were issued.
    assert fake_cca.acquire_token_on_behalf_of.call_count == 5


async def test_acquire_all_runs_in_parallel(monkeypatch: pytest.MonkeyPatch) -> None:
    """All acquisitions are dispatched concurrently rather than serialised."""
    in_flight = 0
    peak = 0
    lock = asyncio.Lock()

    async def fake_run_in_executor(_executor, func):
        nonlocal in_flight, peak
        async with lock:
            in_flight += 1
            peak = max(peak, in_flight)
        # Yield to other coros so they all reach this point before any return.
        await asyncio.sleep(0.01)
        result = func()
        async with lock:
            in_flight -= 1
        return result

    fake_cca = MagicMock()
    fake_cca.acquire_token_on_behalf_of.side_effect = lambda _u, scopes: _ok(scopes)
    monkeypatch.setattr(obo, "_get_cca", lambda: fake_cca)

    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "run_in_executor", fake_run_in_executor, raising=False)

    await acquire_all("user-assertion")

    assert peak == len(RESOURCES), f"expected {len(RESOURCES)} parallel calls, peak={peak}"


async def test_acquire_all_raises_oboerror_on_msal_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def side_effect(_user_assertion, scopes):
        if "graph" in scopes[0]:
            return {"error": "interaction_required", "error_description": "consent missing"}
        return _ok(scopes)

    fake_cca = MagicMock()
    fake_cca.acquire_token_on_behalf_of.side_effect = side_effect
    monkeypatch.setattr(obo, "_get_cca", lambda: fake_cca)

    with pytest.raises(OboError) as exc_info:
        await acquire_all("user-assertion")

    msg = str(exc_info.value)
    assert msg.startswith("graph:")
    assert "consent missing" in msg
