"""Unit tests for teams_bot.card_state."""
from __future__ import annotations

import base64
import json
import time

import pytest

from teams_bot import card_state
from teams_bot.card_state import (
    MAX_AGE_SEC,
    SecurityError,
    sign_state,
    verify_state,
)


@pytest.fixture(autouse=True)
def _hmac_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CARD_STATE_HMAC_KEY", "test-key-32-bytes-long-not-real-")


def test_round_trip_preserves_state() -> None:
    state = {"step": "ask_capability", "filters": {"surface": "foundry"}}
    payload = sign_state(state)
    out = verify_state(payload)
    assert out["step"] == "ask_capability"
    assert out["filters"] == {"surface": "foundry"}
    assert isinstance(out["ts"], int)


def test_tamper_in_body_raises_security_error() -> None:
    payload = sign_state({"step": "x"})
    body = bytearray(base64.urlsafe_b64decode(payload["s"]))
    body[0] ^= 0x01
    payload["s"] = base64.urlsafe_b64encode(bytes(body)).decode()
    with pytest.raises(SecurityError):
        verify_state(payload)


def test_tamper_in_signature_raises_security_error() -> None:
    payload = sign_state({"step": "x"})
    sig = bytearray(base64.urlsafe_b64decode(payload["h"]))
    sig[0] ^= 0x01
    payload["h"] = base64.urlsafe_b64encode(bytes(sig)).decode()
    with pytest.raises(SecurityError):
        verify_state(payload)


def test_expired_payload_raises_security_error(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = sign_state({"step": "x"})
    # Advance the clock past MAX_AGE_SEC.
    real_time = time.time
    monkeypatch.setattr(
        card_state.time, "time", lambda: real_time() + MAX_AGE_SEC + 1
    )
    with pytest.raises(SecurityError):
        verify_state(payload)


def test_disallowed_filter_keys_raises_security_error() -> None:
    # Hand-build a payload with a disallowed filter key (sign_state would
    # accept it because it does not pre-validate; the boundary is verify_state).
    body = json.dumps(
        {"ts": int(time.time()), "filters": {"evil": "x"}},
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    import hashlib
    import hmac
    sig = hmac.new(b"test-key-32-bytes-long-not-real-", body, hashlib.sha256).digest()
    payload = {
        "s": base64.urlsafe_b64encode(body).decode(),
        "h": base64.urlsafe_b64encode(sig).decode(),
    }
    with pytest.raises(SecurityError):
        verify_state(payload)


def test_missing_fields_raises_security_error() -> None:
    with pytest.raises(SecurityError):
        verify_state({})


def test_bad_base64_raises_security_error() -> None:
    with pytest.raises(SecurityError):
        verify_state({"s": "!!!not-base64!!!", "h": "!!!"})
