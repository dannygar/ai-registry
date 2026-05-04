"""Unit tests for teams_bot.fanout (semaphored runner + retry/back-off)."""
from __future__ import annotations

import asyncio

import pytest

from teams_bot import fanout
from teams_bot.fanout import RateLimited, _runner, live_fanout


# ---------- _runner -----------------------------------------------------------

async def test_runner_success_emits_partial_once() -> None:
    sem = asyncio.Semaphore(1)
    seen: list[tuple] = []

    async def on_partial(name, items, err, correlation_id=None):
        seen.append((name, items, err, correlation_id))

    async def list_fn():
        return [{"id": "a"}, {"id": "b"}]

    name, items, err = await _runner("foundry", list_fn, sem, on_partial)

    assert name == "foundry"
    assert items == [{"id": "a"}, {"id": "b"}]
    assert err is None
    assert seen == [("foundry", [{"id": "a"}, {"id": "b"}], None, None)]


async def test_runner_retries_on_rate_limited_then_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []

    async def fake_sleep(s):
        sleeps.append(s)

    monkeypatch.setattr(fanout.asyncio, "sleep", fake_sleep)

    calls = {"n": 0}

    async def list_fn():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RateLimited(retry_after=0.5)
        return [{"id": "ok"}]

    sem = asyncio.Semaphore(1)
    seen: list = []

    async def on_partial(name, items, err, correlation_id=None):
        seen.append((name, items, err, correlation_id))

    name, items, err = await _runner("fabric", list_fn, sem, on_partial)

    assert items == [{"id": "ok"}]
    assert err is None
    assert calls["n"] == 2
    # Slept at least once with retry_after >= 0.5
    assert any(s >= 0.5 for s in sleeps)


async def test_runner_records_error_after_three_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    real_sleep = asyncio.sleep
    monkeypatch.setattr(fanout.asyncio, "sleep", lambda *_a, **_kw: real_sleep(0))

    async def list_fn():
        raise RuntimeError("boom")

    seen: list = []

    async def on_partial(name, items, err, correlation_id=None):
        seen.append((name, items, err, correlation_id))

    sem = asyncio.Semaphore(1)
    name, items, err = await _runner("teams", list_fn, sem, on_partial)

    assert items == []
    assert err is not None and "boom" in err
    assert len(seen) == 1
    assert seen[0][0] == "teams"
    assert seen[0][2] is not None
    # WI-06: failed runner emits a correlation_id alongside the error.
    assert seen[0][3] is not None and len(seen[0][3]) > 0


# ---------- live_fanout -------------------------------------------------------

@pytest.fixture
def _stub_obo(monkeypatch: pytest.MonkeyPatch):
    async def fake_acquire_all(_assertion):
        return {
            "arm": "tok-arm",
            "graph": "tok-graph",
            "foundry": "tok-foundry",
            "bap": "tok-bap",
            "fabric": "tok-fabric",
        }

    # Patch via attribute on the obo module that fanout imports lazily.
    from teams_bot import obo as obo_mod
    monkeypatch.setattr(obo_mod, "acquire_all", fake_acquire_all)


@pytest.fixture
def _stub_surfaces(monkeypatch: pytest.MonkeyPatch):
    """Replace each surfaces.list_* with an async fn returning a fixed list."""
    from teams_bot import surfaces as surf_mod

    async def fake_foundry(_arm, _foundry, _filters):
        return [{"surface": "foundry", "id": "f1"}]

    async def fake_studio(_bap, _sso, _filters):
        return [{"surface": "power_platform", "id": "p1"}]

    async def fake_fabric(_fabric, _filters):
        return [{"surface": "fabric", "id": "fab1"}]

    async def fake_teams(_graph, _filters):
        return [{"surface": "teams", "id": "t1"}]

    monkeypatch.setattr(surf_mod, "list_foundry_agents", fake_foundry)
    monkeypatch.setattr(surf_mod, "list_copilot_studio_agents", fake_studio)
    monkeypatch.setattr(surf_mod, "list_fabric_agents", fake_fabric)
    monkeypatch.setattr(surf_mod, "list_teams_agents", fake_teams)


async def test_live_fanout_only_surfaces_runs_subset(_stub_obo, _stub_surfaces) -> None:
    partials: list[dict] = []

    async def on_partial_cb(progress, failed):
        partials.append({k: v["count"] for k, v in progress.items()})

    merged, failed = await live_fanout(
        sso_token="assertion",
        filters={},
        only_surfaces=["fabric"],
        on_partial_cb=on_partial_cb,
    )

    assert failed == []
    assert merged == [{"surface": "fabric", "id": "fab1"}]
    # Only one progress emission, only fabric included.
    assert len(partials) == 1
    assert set(partials[0].keys()) == {"fabric"}


async def test_live_fanout_repeated_failure_records_failed_surface(
    monkeypatch: pytest.MonkeyPatch, _stub_obo
) -> None:
    real_sleep = asyncio.sleep
    monkeypatch.setattr(fanout.asyncio, "sleep", lambda *_a, **_kw: real_sleep(0))

    from teams_bot import surfaces as surf_mod

    async def always_boom(*_a, **_kw):
        raise RuntimeError("nope")

    async def ok_empty(*_a, **_kw):
        return []

    monkeypatch.setattr(surf_mod, "list_foundry_agents", always_boom)
    monkeypatch.setattr(surf_mod, "list_copilot_studio_agents", ok_empty)
    monkeypatch.setattr(surf_mod, "list_fabric_agents", ok_empty)
    monkeypatch.setattr(surf_mod, "list_teams_agents", ok_empty)

    partials: list = []

    async def on_partial_cb(progress, failed):
        partials.append((dict(progress), list(failed)))

    merged, failed = await live_fanout(
        sso_token="assertion",
        filters={},
        only_surfaces=None,
        on_partial_cb=on_partial_cb,
    )

    assert "foundry" in failed
    assert merged == []
    # on_partial_cb fired for each of the 4 surfaces.
    assert len(partials) == 4


async def test_live_fanout_partial_callback_fires_per_surface(_stub_obo, _stub_surfaces) -> None:
    seen_names: list[set[str]] = []

    async def on_partial_cb(progress, failed):
        seen_names.append(set(progress.keys()))

    merged, failed = await live_fanout(
        sso_token="assertion",
        filters={},
        only_surfaces=None,
        on_partial_cb=on_partial_cb,
    )

    assert failed == []
    assert len(merged) == 4
    # Final emission includes all four surfaces.
    assert seen_names[-1] == {"foundry", "power_platform", "fabric", "teams"}
    # One emission per completed surface.
    assert len(seen_names) == 4
