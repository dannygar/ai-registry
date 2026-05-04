"""aiohttp JWT validation middleware for ``/api/messages``.

Phase 5.3 deliverable. Validates the inbound bearer token's audience claim
against both ``<clientId>`` and ``api://<clientId>`` per the
``troubleshooting-authentication`` skill. Whitelists ``/healthz`` and
``/readyz`` so the Container App probe path does not require a token.

In production the Bot Service signs incoming requests with a token whose
audience is the bot's Microsoft App Id; in dev (Agents Playground) the
emulator may use the same channel auth or skip it via ``AUTH_DISABLED=1``.
"""
from __future__ import annotations

import logging
import os
from typing import Awaitable, Callable

import jwt
from aiohttp import web

logger = logging.getLogger(__name__)


_UNAUTHENTICATED_PATHS = frozenset({"/healthz", "/readyz"})

Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


def _expected_audiences() -> list[str]:
    """Return ``[<clientId>, api://<clientId>]`` from ``BOT_APP_ID``."""
    bot_app_id = os.environ.get("BOT_APP_ID", "")
    if not bot_app_id:
        return []
    return [bot_app_id, f"api://{bot_app_id}"]


def _decode_bearer(authorization_header: str) -> dict | None:
    """Decode + audience-validate the bearer token; return claims or None.

    Signature verification is intentionally skipped here — the M365 Agents
    SDK adapter performs full JWKS validation when it processes the message.
    This middleware enforces the audience claim as defense in depth and
    rejects obvious malformed/missing tokens with 401 before they hit the
    SDK.
    """
    if not authorization_header.startswith("Bearer "):
        return None
    token = authorization_header[len("Bearer ") :].strip()
    if not token:
        return None
    audiences = _expected_audiences()
    if not audiences:
        logger.warning("BOT_APP_ID not set; rejecting all requests")
        return None
    try:
        return jwt.decode(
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
        logger.info("bearer audience validation failed: %s", exc)
        return None


@web.middleware
async def jwt_authorization_middleware(
    request: web.Request, handler: Handler
) -> web.StreamResponse:
    """aiohttp middleware enforcing audience-validated bearer tokens."""
    if request.path in _UNAUTHENTICATED_PATHS:
        return await handler(request)

    if os.environ.get("AUTH_DISABLED", "").lower() in ("1", "true", "yes"):
        return await handler(request)

    auth = request.headers.get("Authorization", "")
    claims = _decode_bearer(auth)
    if claims is None:
        return web.json_response(
            {"error": "unauthorized"}, status=401
        )
    request["jwt_claims"] = claims
    return await handler(request)
