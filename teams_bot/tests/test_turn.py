"""Unit tests for teams_bot.turn (SDK-free turn runner).

The Microsoft 365 Agents SDK is NOT imported here; ``run_turn`` operates on a
duck-typed facade so tests can drive it with plain mocks.
"""
from __future__ import annotations

from typing import Any

import pytest

from teams_bot import card_state, turn


@pytest.fixture(autouse=True)
def _hmac_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CARD_STATE_HMAC_KEY", "test-key-32-bytes-long-not-real-")


class _ActivityRef:
    """Tiny stand-in for the SDK activity-id-bearing return of send_activity."""

    def __init__(self, _id: str) -> None:
        self.id = _id


class _Facade:
    """Mock TurnContextFacade collecting every interaction in order.

    ``ops`` is a flat list of (kind, payload) tuples so tests can assert both
    the order (typing → placeholder → updates → final) and the content of
    every send/update.
    """

    def __init__(self, sso_token: str | None = "test-assertion") -> None:
        self._sso_token = sso_token
        self.ops: list[tuple[str, Any]] = []
        self._next_id = 0

    @property
    def sso_token(self) -> str | None:
        return self._sso_token

    async def send_typing(self) -> None:
        self.ops.append(("typing", None))

    async def send_activity(self, activity: dict) -> _ActivityRef:
        self._next_id += 1
        ref = _ActivityRef(f"msg-{self._next_id}")
        self.ops.append(("send", {"ref": ref, "activity": activity}))
        return ref

    async def update_activity(self, ref: _ActivityRef, activity: dict) -> None:
        self.ops.append(("update", {"ref": ref, "activity": activity}))


def _adaptive_card(activity: dict) -> dict:
    """Pull the AdaptiveCard JSON out of a message activity."""
    assert activity["type"] == "message"
    return activity["attachments"][0]["content"]


def _make_clarifier(decision: dict):
    async def _fn(*, user_text: str, prior: dict) -> dict:  # noqa: ARG001
        return decision
    return _fn


def _make_fanout(results: list, failed: list[str], partials: int = 1):
    async def _fn(
        *,
        sso_token: str | None,  # noqa: ARG001
        filters: dict,  # noqa: ARG001
        only_surfaces: list[str] | None,  # noqa: ARG001
        on_partial_cb,
    ) -> tuple[list, list[str]]:
        for i in range(partials):
            await on_partial_cb({"foundry": {"count": i + 1, "error": None}}, [])
        return results, failed
    return _fn


# --- 1. Fresh session: clarifier asks, question card sent ---------------------

@pytest.mark.asyncio
async def test_fresh_session_ask_branch_emits_question_card() -> None:
    facade = _Facade()
    decision = {
        "filters": {"surface": "foundry"},
        "action": "ask",
        "ask": {
            "slot": "capability",
            "question": "What does it do?",
            "choices": ["hr", "finance"],
        },
    }
    await turn.run_turn(
        facade,
        user_text="find me an agent",
        submit={},
        clarifier_fn=_make_clarifier(decision),
        fanout_fn=_make_fanout([], []),
    )

    kinds = [k for k, _ in facade.ops]
    assert kinds == ["typing", "send"]
    sent = facade.ops[1][1]["activity"]
    card = _adaptive_card(sent)
    # Question card has Input.ChoiceSet for the slot.
    inputs = [b for b in card["body"] if b.get("type") == "Input.ChoiceSet"]
    assert inputs and inputs[0]["id"] == "capability"


# --- 2. Two prior asks → search branch even when clarifier still says ask -----

@pytest.mark.asyncio
async def test_two_prior_asks_forces_search_branch() -> None:
    facade = _Facade()
    prior_state = {
        "filters": {"surface": "foundry"},
        "asked": ["surface", "capability"],
        "failedSurfaces": [],
        "session_id": "sess-1",
    }
    signed = card_state.sign_state(prior_state)
    decision = {
        "filters": {},
        "action": "ask",
        "ask": {"slot": "owner_or_team", "question": "?", "choices": ["x"]},
    }
    await turn.run_turn(
        facade,
        user_text="next",
        submit={"_state": signed},
        clarifier_fn=_make_clarifier(decision),
        fanout_fn=_make_fanout([{"surface": "foundry", "name": "A"}], []),
    )

    kinds = [k for k, _ in facade.ops]
    # typing → progress placeholder → at least 1 update → final results
    assert kinds[0] == "typing"
    assert kinds[1] == "send"
    assert "update" in kinds
    assert kinds[-1] == "send"


# --- 3. verb=searchNow forces search branch immediately -----------------------

@pytest.mark.asyncio
async def test_search_now_verb_skips_ask_branch() -> None:
    facade = _Facade()
    decision = {
        "filters": {},
        "action": "ask",
        "ask": {"slot": "surface", "question": "?", "choices": ["foundry"]},
    }
    captured: dict[str, Any] = {}

    async def fanout(
        *, sso_token, filters, only_surfaces, on_partial_cb,
    ) -> tuple[list, list[str]]:
        captured["only_surfaces"] = only_surfaces
        return [], []

    await turn.run_turn(
        facade,
        user_text="",
        submit={"verb": "searchNow"},
        clarifier_fn=_make_clarifier(decision),
        fanout_fn=fanout,
    )

    # No question card; placeholder + final results sent.
    kinds = [k for k, _ in facade.ops]
    assert kinds.count("send") == 2  # placeholder + final
    assert captured["only_surfaces"] is None


# --- 4. verb=retrySurface only queries the named surface ----------------------

@pytest.mark.asyncio
async def test_retry_surface_constrains_only_surfaces_to_named_surface() -> None:
    facade = _Facade()
    captured: dict[str, Any] = {}

    async def fanout(
        *, sso_token, filters, only_surfaces, on_partial_cb,
    ) -> tuple[list, list[str]]:
        captured["only_surfaces"] = only_surfaces
        return [], []

    decision = {"filters": {}, "action": "search", "ask": None}
    await turn.run_turn(
        facade,
        user_text="",
        submit={"verb": "retrySurface", "surface": "fabric"},
        clarifier_fn=_make_clarifier(decision),
        fanout_fn=fanout,
    )

    assert captured["only_surfaces"] == ["fabric"]


# --- 5. Tampered _state silently resets — never raises to user ----------------

@pytest.mark.asyncio
async def test_tampered_state_starts_fresh_silently() -> None:
    import base64

    facade = _Facade()
    signed = card_state.sign_state({"asked": ["x"], "filters": {"surface": "foundry"}})
    # Flip one bit in the body so HMAC verification fails.
    body = bytearray(base64.urlsafe_b64decode(signed["s"]))
    body[0] ^= 0x01
    tampered = {"s": base64.urlsafe_b64encode(bytes(body)).decode(), "h": signed["h"]}

    decision = {
        "filters": {},
        "action": "ask",
        "ask": {"slot": "surface", "question": "?", "choices": ["foundry"]},
    }
    # Should NOT raise; should treat session as fresh and ask the slot
    # (because asked=[] in the fresh session).
    await turn.run_turn(
        facade,
        user_text="hello",
        submit={"_state": tampered},
        clarifier_fn=_make_clarifier(decision),
        fanout_fn=_make_fanout([], []),
    )
    kinds = [k for k, _ in facade.ops]
    assert kinds == ["typing", "send"]
    sent_card = _adaptive_card(facade.ops[1][1]["activity"])
    assert any(b.get("type") == "Input.ChoiceSet" for b in sent_card["body"])


# --- 6. live_fanout raises → error card sent --------------------------------

@pytest.mark.asyncio
async def test_fanout_exception_emits_error_card() -> None:
    facade = _Facade()

    async def fanout(**_kwargs) -> tuple[list, list[str]]:
        raise RuntimeError("backend exploded")

    decision = {"filters": {}, "action": "search", "ask": None}
    await turn.run_turn(
        facade,
        user_text="search",
        submit={},
        clarifier_fn=_make_clarifier(decision),
        fanout_fn=fanout,
    )

    # Last activity sent must be the error card with a "Reference:" line.
    sends = [op for op in facade.ops if op[0] == "send"]
    final = _adaptive_card(sends[-1][1]["activity"])
    text_blocks = [b for b in final["body"] if b.get("type") == "TextBlock"]
    assert any("Reference:" in (b.get("text") or "") for b in text_blocks)


# --- 7. typing precedes placeholder; update_activity called during stream ----

@pytest.mark.asyncio
async def test_typing_precedes_placeholder_and_streaming_updates() -> None:
    facade = _Facade()
    decision = {"filters": {}, "action": "search", "ask": None}
    await turn.run_turn(
        facade,
        user_text="search",
        submit={},
        clarifier_fn=_make_clarifier(decision),
        fanout_fn=_make_fanout([], [], partials=2),
    )

    # First op is typing.
    assert facade.ops[0][0] == "typing"
    # Second op is the placeholder send.
    assert facade.ops[1][0] == "send"
    placeholder_ref = facade.ops[1][1]["ref"]
    # At least one update_activity targeting the placeholder ref.
    updates = [op for op in facade.ops if op[0] == "update"]
    assert len(updates) >= 1
    assert updates[0][1]["ref"] is placeholder_ref


# --- 8. answerSlot merges into prior.filters and asked -----------------------

@pytest.mark.asyncio
async def test_answer_slot_merges_into_prior_filters_and_asked() -> None:
    facade = _Facade()
    prior = {
        "filters": {},
        "asked": [],
        "failedSurfaces": [],
        "session_id": "s1",
    }
    signed = card_state.sign_state(prior)

    captured: dict[str, Any] = {}

    async def clarifier(*, user_text: str, prior: dict) -> dict:  # noqa: ARG001
        captured["prior_at_clarifier"] = {
            "filters": dict(prior.get("filters") or {}),
            "asked": list(prior.get("asked") or []),
        }
        return {"filters": {}, "action": "search", "ask": None}

    await turn.run_turn(
        facade,
        user_text="",
        submit={
            "verb": "answerSlot",
            "slot": "surface",
            "surface": "foundry",
            "_state": signed,
        },
        clarifier_fn=clarifier,
        fanout_fn=_make_fanout([], []),
    )

    assert captured["prior_at_clarifier"]["filters"] == {"surface": "foundry"}
    assert captured["prior_at_clarifier"]["asked"] == ["surface"]
