"""Teams SSO consent + token-exchange helpers.

Phase 5.1 deliverable. Exposes the helpers ``app.py`` wires into the M365
Agents SDK ``UserAuthorization`` middleware (or, when the middleware is not
available, into hand-rolled ``signin/tokenExchange`` and ``signin/verifyState``
invoke handlers).

**Require-resend semantics (DD-07).** When no cached assertion exists for the
calling user, ``app.py`` sends an OAuthCard built by
:func:`build_oauth_card_activity`. After a successful
``signin/tokenExchange``, the middleware acknowledges with HTTP 200; the bot
does **not** replay the original activity. The OAuthCard prompt explicitly
asks the user to re-send their question.

Cache is in-memory only (no persistence). Process restart clears all
assertions, which is consistent with the no-storage contract.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Any

import jwt

logger = logging.getLogger(__name__)


# Default TTL is 50 minutes — Teams SSO tokens are valid for 60, this leaves
# 10 minutes of headroom so the assertion does not expire mid-OBO acquisition.
_DEFAULT_TTL_SEC = 50 * 60


class SsoTokenCache:
    """In-memory token cache keyed by ``aad_object_id``.

    No persistence. Methods are sync because the underlying ``dict`` operations
    are O(1) and there is no I/O.
    """

    def __init__(self) -> None:
        self._entries: dict[str, tuple[str, float]] = {}

    def get(self, oid: str) -> str | None:
        """Return cached assertion or ``None`` when missing/expired."""
        if not oid:
            return None
        entry = self._entries.get(oid)
        if entry is None:
            return None
        token, expires_at = entry
        if expires_at <= time.time():
            self._entries.pop(oid, None)
            return None
        return token

    def put(self, oid: str, token: str, expires_at: float) -> None:
        """Cache ``token`` for ``oid`` until ``expires_at`` (epoch seconds)."""
        if not oid or not token:
            return
        self._entries[oid] = (token, expires_at)

    def clear_expired(self) -> int:
        """Drop expired entries; return count removed (useful for tests)."""
        now = time.time()
        expired = [k for k, (_, exp) in self._entries.items() if exp <= now]
        for k in expired:
            self._entries.pop(k, None)
        return len(expired)

    def clear(self) -> None:
        """Drop all entries (used by tests; never called in production)."""
        self._entries.clear()


# Module-level singleton consumed by app.py + the invoke handlers below.
_token_cache = SsoTokenCache()


def _expected_audiences() -> list[str]:
    """Return the two audience forms accepted on a Teams SSO assertion.

    Per ``troubleshooting-authentication`` skill, both raw client id and the
    ``api://`` URI form are valid Entra audience claims.
    """
    bot_app_id = os.environ.get("BOT_APP_ID", "")
    if not bot_app_id:
        return []
    return [bot_app_id, f"api://{bot_app_id}"]


def _decode_assertion(token: str) -> dict[str, Any] | None:
    """Decode + audience-validate ``token`` without verifying signature.

    Signature verification is performed upstream by the M365 Agents SDK
    ``UserAuthorization`` middleware (which validates against the Entra JWKS).
    This second-line decode enforces the audience claim — defense in depth
    against a misconfigured connection or a swapped Entra app.

    Returns the decoded claims dict on success; ``None`` on any failure.
    """
    audiences = _expected_audiences()
    if not audiences:
        logger.warning("BOT_APP_ID not set; cannot validate SSO assertion audience")
        return None
    try:
        # ``audience`` may be a list — PyJWT accepts the assertion if its
        # ``aud`` claim matches any element. ``verify_aud=True`` is the
        # default but spelt out for clarity.
        claims = jwt.decode(
            token,
            options={
                "verify_signature": False,
                "verify_aud": True,
                "verify_exp": False,
            },
            audience=audiences,
            algorithms=["RS256", "HS256"],
        )
    except jwt.InvalidTokenError as exc:
        logger.warning("SSO assertion failed audience validation: %s", exc)
        return None
    if not isinstance(claims, dict):
        return None
    return claims


def _expiry_from_claims(claims: dict[str, Any]) -> float:
    """Return cache expiry time (epoch seconds) for a decoded assertion."""
    exp = claims.get("exp")
    if isinstance(exp, (int, float)):
        # Teams SSO tokens carry an ``exp`` — use it but cap at the default
        # TTL so a misconfigured token cannot pin a stale assertion forever.
        return min(float(exp), time.time() + _DEFAULT_TTL_SEC)
    return time.time() + _DEFAULT_TTL_SEC


async def handle_signin_token_exchange(activity_value: dict, oid: str) -> bool:
    """Handle a ``signin/tokenExchange`` invoke; return True on success.

    On success the assertion is cached against ``oid``. The caller is
    responsible for sending the SDK invoke response (200 on True, 412 on
    False per the documented Teams SSO fall-back contract).
    """
    if not isinstance(activity_value, dict):
        return False
    token = activity_value.get("token")
    if not isinstance(token, str) or not token:
        logger.debug("signin/tokenExchange missing token")
        return False
    claims = _decode_assertion(token)
    if claims is None:
        return False
    _token_cache.put(oid, token, _expiry_from_claims(claims))
    return True


async def handle_signin_verify_state(activity_value: dict, oid: str) -> bool:
    """Handle a ``signin/verifyState`` invoke (magic-code fallback).

    Wire-shape mirrors :func:`handle_signin_token_exchange`. Some clients put
    the assertion under ``"state"`` (the magic code itself is exchanged
    upstream by the Bot Service), others under ``"token"``; accept either.
    """
    if not isinstance(activity_value, dict):
        return False
    token = activity_value.get("token") or activity_value.get("state")
    if not isinstance(token, str) or not token:
        logger.debug("signin/verifyState missing token/state")
        return False
    claims = _decode_assertion(token)
    if claims is None:
        return False
    _token_cache.put(oid, token, _expiry_from_claims(claims))
    return True


def get_cached_assertion(oid: str) -> str | None:
    """Return the cached SSO assertion for ``oid`` (or ``None``)."""
    return _token_cache.get(oid)


def build_oauth_card_activity(connection_name: str) -> dict:
    """Return an activity dict carrying an OAuthCard.

    Wire shape is the Bot Framework OAuthCard contract. We hand-build a dict
    rather than instantiating an SDK ``Activity`` so this module has no SDK
    dependency at import time (DD-07 + the SDK-uncertainty strategy from
    Phase 5).
    """
    bot_app_id = os.environ.get("BOT_APP_ID", "")
    return {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.oauth",
                "content": {
                    "text": (
                        "Sign in to search your tenant for AI agents. "
                        "After signing in, please re-send your question."
                    ),
                    "connectionName": connection_name,
                    "buttons": [
                        {
                            "type": "signin",
                            "title": "Sign in",
                            "value": None,
                        }
                    ],
                    # Required for silent SSO. ``id`` is overwritten by the
                    # platform; the ``uri`` must match the bot's exposed
                    # ``access_as_user`` scope.
                    "tokenExchangeResource": {
                        "id": bot_app_id,
                        "uri": (
                            f"api://{bot_app_id}/access_as_user"
                            if bot_app_id
                            else "api://access_as_user"
                        ),
                    },
                },
            }
        ],
    }
