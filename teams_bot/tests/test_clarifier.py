"""Tests for teams_bot.clarifier.

Stubs ``azure.ai.projects.aio.AIProjectClient`` and ``azure.identity.aio``
credentials via ``sys.modules`` so the test does not require those packages
to be installed at the version the repo pins (Phase 4 mocking pattern,
mirrors test_foundry_surface.py).
"""
from __future__ import annotations

import json
import sys
import types
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest


# --- Stub azure.identity.aio + azure.ai.projects.aio before import ------------

def _install_azure_stubs() -> None:
    # azure.identity.aio
    identity_aio = types.ModuleType("azure.identity.aio")

    class _CredCtx:
        def __init__(self, *_a: Any, **_kw: Any) -> None:
            pass

        async def __aenter__(self) -> "_CredCtx":
            return self

        async def __aexit__(self, *_exc: Any) -> None:
            return None

    identity_aio.ManagedIdentityCredential = _CredCtx  # type: ignore[attr-defined]
    identity_aio.AzureCliCredential = _CredCtx  # type: ignore[attr-defined]
    identity_aio.AzureDeveloperCliCredential = _CredCtx  # type: ignore[attr-defined]

    class _ChainedTokenCredential(_CredCtx):
        def __init__(self, *creds: Any) -> None:
            super().__init__()
            self._creds = creds

    identity_aio.ChainedTokenCredential = _ChainedTokenCredential  # type: ignore[attr-defined]

    identity_mod = types.ModuleType("azure.identity")
    identity_mod.aio = identity_aio  # type: ignore[attr-defined]

    # azure.ai.projects.aio
    aio_mod = types.ModuleType("azure.ai.projects.aio")
    aio_mod.AIProjectClient = MagicMock()  # type: ignore[attr-defined]
    projects_mod = types.ModuleType("azure.ai.projects")
    projects_mod.aio = aio_mod  # type: ignore[attr-defined]
    ai_mod = types.ModuleType("azure.ai")
    ai_mod.projects = projects_mod  # type: ignore[attr-defined]

    azure_mod = sys.modules.get("azure") or types.ModuleType("azure")
    azure_mod.ai = ai_mod  # type: ignore[attr-defined]
    azure_mod.identity = identity_mod  # type: ignore[attr-defined]

    sys.modules["azure"] = azure_mod
    sys.modules["azure.ai"] = ai_mod
    sys.modules["azure.ai.projects"] = projects_mod
    sys.modules["azure.ai.projects.aio"] = aio_mod
    sys.modules["azure.identity"] = identity_mod
    sys.modules["azure.identity.aio"] = identity_aio


_install_azure_stubs()


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Provide the env vars run_clarifier needs (overridden in test 3)."""
    monkeypatch.setenv("CLARIFIER_AGENT_ID", "agent-clarifier-1")
    monkeypatch.setenv("FOUNDRY_PROJECT_ENDPOINT", "https://example.foundry/")
    monkeypatch.delenv("UAMI_CLIENT_ID", raising=False)


# --- Helpers ------------------------------------------------------------------

class _FakeRun:
    def __init__(self, run_id: str, status: str = "completed") -> None:
        self.id = run_id
        self.status = status


class _FakeMessages:
    def __init__(self, text: str) -> None:
        self.data = [
            types.SimpleNamespace(
                role="assistant",
                content=[types.SimpleNamespace(text=types.SimpleNamespace(value=text))],
            )
        ]


class _FakeAgentsAPI:
    def __init__(self, run: _FakeRun, message_text: str) -> None:
        self._run = run
        self._messages = _FakeMessages(message_text)
        self.create_thread = AsyncMock(
            return_value=types.SimpleNamespace(id="thread-1")
        )
        self.create_message = AsyncMock(return_value=None)
        self.create_run = AsyncMock(return_value=run)
        self.get_run = AsyncMock(return_value=run)
        self.list_messages = AsyncMock(return_value=self._messages)


class _FakeClient:
    def __init__(self, agents_api: _FakeAgentsAPI) -> None:
        self.agents = agents_api

    async def __aenter__(self) -> "_FakeClient":
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        return None


def _install_client(client_factory: Any) -> None:
    sys.modules["azure.ai.projects.aio"].AIProjectClient = client_factory  # type: ignore[attr-defined]


# --- Tests --------------------------------------------------------------------

async def test_valid_schema_response_returned_as_is() -> None:
    from teams_bot import clarifier

    valid = {
        "filters": {"surface": "foundry", "capability": "hr"},
        "action": "ask",
        "ask": {
            "slot": "owner_or_team",
            "question": "Which team?",
            "choices": ["HR", "IT"],
        },
    }
    agents_api = _FakeAgentsAPI(_FakeRun("run-1"), json.dumps(valid))
    _install_client(lambda **_kw: _FakeClient(agents_api))

    out = await clarifier.run_clarifier(user_text="hr bot", prior={})

    assert out["filters"] == {"surface": "foundry", "capability": "hr"}
    assert out["action"] == "ask"
    assert out["ask"]["slot"] == "owner_or_team"
    agents_api.create_thread.assert_awaited_once()


async def test_malformed_json_returns_safe_fallback() -> None:
    from teams_bot import clarifier

    agents_api = _FakeAgentsAPI(_FakeRun("run-2"), "not json {{{")
    _install_client(lambda **_kw: _FakeClient(agents_api))

    out = await clarifier.run_clarifier(user_text="x", prior={})

    assert out == {"filters": {}, "action": "search", "ask": None}


async def test_missing_env_returns_safe_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from teams_bot import clarifier

    monkeypatch.delenv("CLARIFIER_AGENT_ID", raising=False)

    out = await clarifier.run_clarifier(user_text="anything", prior={})
    assert out == {"filters": {}, "action": "search", "ask": None}


async def test_prior_asked_is_passed_in_message_body() -> None:
    from teams_bot import clarifier

    valid = {"filters": {}, "action": "search", "ask": None}
    agents_api = _FakeAgentsAPI(_FakeRun("run-3"), json.dumps(valid))
    _install_client(lambda **_kw: _FakeClient(agents_api))

    prior = {"filters": {"surface": "foundry"}, "asked": ["surface"]}
    await clarifier.run_clarifier(user_text="hr bot", prior=prior)

    agents_api.create_message.assert_awaited_once()
    call_kwargs = agents_api.create_message.await_args.kwargs
    body_str = call_kwargs["content"]
    body = json.loads(body_str)
    assert body["user_text"] == "hr bot"
    assert body["filters"] == {"surface": "foundry"}
    assert body["asked"] == ["surface"]


async def test_run_failure_status_returns_safe_fallback() -> None:
    from teams_bot import clarifier

    agents_api = _FakeAgentsAPI(_FakeRun("run-4", status="failed"), "{}")
    _install_client(lambda **_kw: _FakeClient(agents_api))

    out = await clarifier.run_clarifier(user_text="x", prior={})
    assert out == {"filters": {}, "action": "search", "ask": None}


async def test_schema_invalid_response_returns_safe_fallback() -> None:
    from teams_bot import clarifier

    # action="bogus" violates the schema enum.
    invalid = {"filters": {}, "action": "bogus"}
    agents_api = _FakeAgentsAPI(_FakeRun("run-5"), json.dumps(invalid))
    _install_client(lambda **_kw: _FakeClient(agents_api))

    out = await clarifier.run_clarifier(user_text="x", prior={})
    assert out == {"filters": {}, "action": "search", "ask": None}


# --- WI-10: transient-failure counter & foundry_unhealthy fallback -----------


class ServiceRequestError(Exception):
    """Stand-in for azure.core.exceptions.ServiceRequestError (matched by name)."""


class _Http503(Exception):
    """HTTP 5xx error \u2014 ``_is_transient_error`` matches via ``status_code``."""

    status_code = 503


@pytest.fixture(autouse=True)
def _reset_counter() -> None:
    """Reset the module-level consecutive-failure counter between tests."""
    from teams_bot import clarifier

    clarifier._reset_failure_counter()
    yield
    clarifier._reset_failure_counter()


def _install_failing_client(exc: Exception) -> None:
    """Install an AIProjectClient factory whose ``__aenter__`` raises ``exc``."""

    class _Boom:
        async def __aenter__(self) -> "_Boom":
            raise exc

        async def __aexit__(self, *_a: Any) -> None:
            return None

    _install_client(lambda **_kw: _Boom())


async def test_three_consecutive_transient_failures_returns_foundry_unhealthy() -> None:
    from teams_bot import clarifier

    _install_failing_client(ServiceRequestError("network down"))

    out1 = await clarifier.run_clarifier(user_text="x", prior={})
    out2 = await clarifier.run_clarifier(user_text="x", prior={})
    out3 = await clarifier.run_clarifier(user_text="x", prior={})

    # First two: plain safe fallback.
    assert out1 == {"filters": {}, "action": "search", "ask": None}
    assert out2 == {"filters": {}, "action": "search", "ask": None}
    # Third: hard fallback signals foundry_unhealthy to the UX layer.
    assert out3["fallback"] == "foundry_unhealthy"
    assert out3["action"] == "search"


async def test_successful_call_between_failures_resets_counter() -> None:
    from teams_bot import clarifier

    # First two: transient failures.
    _install_failing_client(_Http503())
    await clarifier.run_clarifier(user_text="x", prior={})
    await clarifier.run_clarifier(user_text="x", prior={})

    # Third: a successful call resets the counter.
    valid = {"filters": {}, "action": "search", "ask": None}
    agents_api = _FakeAgentsAPI(_FakeRun("ok"), json.dumps(valid))
    _install_client(lambda **_kw: _FakeClient(agents_api))
    out_ok = await clarifier.run_clarifier(user_text="x", prior={})
    assert out_ok == {"filters": {}, "action": "search", "ask": None}
    assert "fallback" not in out_ok

    # Now two more transient failures \u2014 should NOT trigger foundry_unhealthy
    # because the counter was reset by the success above.
    _install_failing_client(_Http503())
    out_a = await clarifier.run_clarifier(user_text="x", prior={})
    out_b = await clarifier.run_clarifier(user_text="x", prior={})
    assert "fallback" not in out_a
    assert "fallback" not in out_b


async def test_non_transient_error_does_not_increment_counter() -> None:
    from teams_bot import clarifier

    # ValueError is not in the transient allow-list \u2014 each call is a plain
    # safe fallback, never escalates to foundry_unhealthy regardless of count.
    _install_failing_client(ValueError("bad data"))

    for _ in range(5):
        out = await clarifier.run_clarifier(user_text="x", prior={})
        assert "fallback" not in out
