"""Unit tests for teams_bot.sso (in-memory cache + JWT audience validation).

The Microsoft 365 Agents SDK is intentionally NOT imported here; the helpers
exposed by :mod:`teams_bot.sso` are pure-Python and have no SDK dependency.

Note (PD-01 / WI-01): as of Phase 8 the primary signin lifecycle is driven by
the SDK's ``UserAuthorization`` middleware (registered in :func:`app.build_app`
when available). The manual ``signin/tokenExchange`` and ``signin/verifyState``
handlers exercised by the tests below are now the **fallback path** \u2014 still
wired into ``app.py`` for environments where the SDK middleware is missing or
the API surface has shifted.
"""
from __future__ import annotations

import time

import jwt
import pytest

from teams_bot import sso


_BOT_APP_ID = "11111111-2222-3333-4444-555555555555"


@pytest.fixture(autouse=True)
def _bot_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOT_APP_ID", _BOT_APP_ID)
    # Reset the module-level singleton between tests so cached entries don't
    # leak across cases.
    sso._token_cache.clear()


def _forge(audience: str, *, exp_offset: int = 600, secret: str = "test") -> str:
    """Forge a HS256 JWT with the requested audience claim."""
    return jwt.encode(
        {
            "aud": audience,
            "exp": int(time.time()) + exp_offset,
            "oid": "user-oid-1",
        },
        secret,
        algorithm="HS256",
    )


# --- Cache --------------------------------------------------------------------

def test_cache_get_returns_none_when_missing() -> None:
    cache = sso.SsoTokenCache()
    assert cache.get("oid-1") is None


def test_cache_put_then_get_round_trip() -> None:
    cache = sso.SsoTokenCache()
    cache.put("oid-1", "token-abc", time.time() + 60)
    assert cache.get("oid-1") == "token-abc"


def test_cache_expires_entries_on_get() -> None:
    cache = sso.SsoTokenCache()
    # Already expired.
    cache.put("oid-1", "token-abc", time.time() - 1)
    assert cache.get("oid-1") is None
    # And the entry is dropped from the underlying dict.
    assert "oid-1" not in cache._entries


def test_cache_clear_expired_drops_only_expired() -> None:
    cache = sso.SsoTokenCache()
    cache.put("alive", "t1", time.time() + 60)
    cache.put("dead", "t2", time.time() - 1)
    removed = cache.clear_expired()
    assert removed == 1
    assert cache.get("alive") == "t1"
    assert cache.get("dead") is None


def test_cache_ignores_empty_oid_or_token() -> None:
    cache = sso.SsoTokenCache()
    cache.put("", "token", time.time() + 60)
    cache.put("oid", "", time.time() + 60)
    assert cache.get("") is None
    assert cache.get("oid") is None


# --- JWT audience validation --------------------------------------------------

@pytest.mark.asyncio
async def test_signin_token_exchange_accepts_raw_client_id_audience() -> None:
    token = _forge(_BOT_APP_ID)
    ok = await sso.handle_signin_token_exchange({"token": token}, "oid-1")
    assert ok is True
    assert sso.get_cached_assertion("oid-1") == token


@pytest.mark.asyncio
async def test_signin_token_exchange_accepts_api_uri_audience() -> None:
    token = _forge(f"api://{_BOT_APP_ID}")
    ok = await sso.handle_signin_token_exchange({"token": token}, "oid-1")
    assert ok is True
    assert sso.get_cached_assertion("oid-1") == token


@pytest.mark.asyncio
async def test_signin_token_exchange_rejects_wrong_audience() -> None:
    token = _forge("api://some-other-app")
    ok = await sso.handle_signin_token_exchange({"token": token}, "oid-1")
    assert ok is False
    assert sso.get_cached_assertion("oid-1") is None


@pytest.mark.asyncio
async def test_signin_token_exchange_rejects_missing_token() -> None:
    ok = await sso.handle_signin_token_exchange({}, "oid-1")
    assert ok is False
    ok = await sso.handle_signin_token_exchange({"token": ""}, "oid-1")
    assert ok is False


@pytest.mark.asyncio
async def test_signin_token_exchange_rejects_malformed_jwt() -> None:
    ok = await sso.handle_signin_token_exchange({"token": "not.a.jwt"}, "oid-1")
    assert ok is False


@pytest.mark.asyncio
async def test_signin_verify_state_accepts_state_field() -> None:
    token = _forge(_BOT_APP_ID)
    ok = await sso.handle_signin_verify_state({"state": token}, "oid-1")
    assert ok is True
    assert sso.get_cached_assertion("oid-1") == token


@pytest.mark.asyncio
async def test_signin_token_exchange_caps_ttl_at_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Forge a token with a far-future exp; the cache should cap at the
    # module's default 50-minute TTL window.
    far_future = int(time.time()) + 10 * 24 * 3600
    token = jwt.encode(
        {"aud": _BOT_APP_ID, "exp": far_future, "oid": "user-oid-1"},
        "test",
        algorithm="HS256",
    )
    ok = await sso.handle_signin_token_exchange({"token": token}, "oid-1")
    assert ok is True
    _stored_token, expires_at = sso._token_cache._entries["oid-1"]
    assert expires_at <= time.time() + sso._DEFAULT_TTL_SEC + 1


# --- OAuthCard activity -------------------------------------------------------

def test_build_oauth_card_activity_carries_resend_prompt() -> None:
    activity = sso.build_oauth_card_activity("AzureAD-v2")
    assert activity["type"] == "message"
    assert len(activity["attachments"]) == 1
    attachment = activity["attachments"][0]
    assert attachment["contentType"] == "application/vnd.microsoft.card.oauth"
    content = attachment["content"]
    assert content["connectionName"] == "AzureAD-v2"
    assert "re-send your question" in content["text"]
    # Sign-in button must be present so Teams renders the consent flow.
    assert any(b["type"] == "signin" for b in content["buttons"])
    # Token-exchange resource URI must point at the bot's exposed scope.
    assert content["tokenExchangeResource"]["uri"] == (
        f"api://{_BOT_APP_ID}/access_as_user"
    )
