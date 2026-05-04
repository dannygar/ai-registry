"""HMAC-signed Adaptive Card dialog state with TTL and filter-key allow-list.

State is round-tripped inside the card payload (``_state`` field) so the bot
holds no server-side dialog state. ``sign_state`` produces ``{"s": ..., "h": ...}``
and ``verify_state`` validates the signature, freshness window, and the
filter-key allow-list before returning the inner state dict.

DR-02 (silent failure): every verification failure (tamper, expiry, bad keys,
missing fields, malformed base64/JSON) raises a generic ``SecurityError`` with
no details echoed to the caller — never create a verification oracle.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import os
import time

from teams_bot import telemetry

logger = logging.getLogger(__name__)


class SecurityError(Exception):
    """Raised on any verify failure (tamper, expiry, disallowed key).

    The caller MUST NOT echo the message back to the user — DR-02 forbids
    creating a verification oracle. Treat all failure modes identically.
    """


# Whitelist of filter keys allowed inside signed card state. Any unknown key
# in a verified payload causes ``verify_state`` to raise ``SecurityError``.
ALLOWED_FILTER_KEYS: set[str] = {
    "surface",
    "capability",
    "owner_or_team",
    "data_domain",
    "language",
}

# Maximum age (seconds) of a signed state payload. 15 minutes per research doc.
MAX_AGE_SEC: int = 900


def _signing_key() -> bytes:
    """Read the HMAC signing key from the environment at call time.

    Reading lazily (instead of at import) keeps modules importable in tests
    that patch the env via ``monkeypatch.setenv`` and avoids a hard failure
    when ``card_state`` is imported before the Key Vault bootstrap completes.
    """
    return os.environ["CARD_STATE_HMAC_KEY"].encode()


def _serialize(state: dict) -> bytes:
    """Deterministic JSON serialization for stable HMAC inputs."""
    return json.dumps(state, sort_keys=True, separators=(",", ":")).encode()


def sign_state(state: dict) -> dict:
    """Return ``{"s": <b64 body>, "h": <b64 hmac>}`` with current ``ts`` stamped in."""
    state = dict(state)
    state["ts"] = int(time.time())
    body = _serialize(state)
    sig = hmac.new(_signing_key(), body, hashlib.sha256).digest()
    return {
        "s": base64.urlsafe_b64encode(body).decode(),
        "h": base64.urlsafe_b64encode(sig).decode(),
    }


def verify_state(payload: dict) -> dict:
    """Validate signature, freshness, and filter-key allow-list.

    Raises ``SecurityError`` (with no leaked detail) on any failure.
    """
    try:
        body_b64 = payload["s"]
        sig_b64 = payload["h"]
    except (KeyError, TypeError) as exc:
        logger.debug("verify_state: missing s/h: %s", exc)
        telemetry.emit_event(
            telemetry.EVT_VERIFY_STATE_FAILED, {"reason": "format"}
        )
        raise SecurityError("invalid card state") from None

    try:
        body = base64.urlsafe_b64decode(body_b64)
        sig = base64.urlsafe_b64decode(sig_b64)
    except (binascii.Error, ValueError, TypeError) as exc:
        logger.debug("verify_state: bad base64: %s", exc)
        telemetry.emit_event(
            telemetry.EVT_VERIFY_STATE_FAILED, {"reason": "format"}
        )
        raise SecurityError("invalid card state") from None

    expected = hmac.new(_signing_key(), body, hashlib.sha256).digest()
    if not hmac.compare_digest(sig, expected):
        logger.debug("verify_state: hmac mismatch")
        telemetry.emit_event(
            telemetry.EVT_VERIFY_STATE_FAILED, {"reason": "signature"}
        )
        raise SecurityError("invalid card state")

    try:
        state = json.loads(body)
    except (json.JSONDecodeError, ValueError) as exc:
        logger.debug("verify_state: bad json: %s", exc)
        telemetry.emit_event(
            telemetry.EVT_VERIFY_STATE_FAILED, {"reason": "format"}
        )
        raise SecurityError("invalid card state") from None

    if not isinstance(state, dict):
        logger.debug("verify_state: state not dict")
        telemetry.emit_event(
            telemetry.EVT_VERIFY_STATE_FAILED, {"reason": "format"}
        )
        raise SecurityError("invalid card state")

    ts = state.get("ts", 0)
    if not isinstance(ts, (int, float)) or time.time() - ts > MAX_AGE_SEC:
        logger.debug("verify_state: expired or bad ts")
        telemetry.emit_event(
            telemetry.EVT_VERIFY_STATE_FAILED, {"reason": "expired"}
        )
        raise SecurityError("invalid card state")

    filters = state.get("filters") or {}
    if not isinstance(filters, dict):
        logger.debug("verify_state: filters not dict")
        telemetry.emit_event(
            telemetry.EVT_VERIFY_STATE_FAILED, {"reason": "format"}
        )
        raise SecurityError("invalid card state")

    if set(filters.keys()) - ALLOWED_FILTER_KEYS:
        logger.debug("verify_state: disallowed filter keys")
        telemetry.emit_event(
            telemetry.EVT_VERIFY_STATE_FAILED, {"reason": "disallowed_key"}
        )
        raise SecurityError("invalid card state")

    return state
