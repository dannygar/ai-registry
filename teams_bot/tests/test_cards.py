"""Unit tests for teams_bot.cards Adaptive Card builders."""
from __future__ import annotations

import pytest

from teams_bot import card_state
from teams_bot.cards import (
    build_error_card,
    build_progress_card,
    build_question_card,
    build_results_card,
)


@pytest.fixture(autouse=True)
def _hmac_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CARD_STATE_HMAC_KEY", "test-key-32-bytes-long-not-real-")


def _adaptive_card(envelope: dict) -> dict:
    """Pull the AdaptiveCard JSON content out of the activity envelope."""
    assert envelope["type"] == "message"
    assert len(envelope["attachments"]) == 1
    attachment = envelope["attachments"][0]
    assert (
        attachment["contentType"]
        == "application/vnd.microsoft.card.adaptive"
    )
    content = attachment["content"]
    assert content["type"] == "AdaptiveCard"
    assert content["version"] == "1.5"
    return content


def _assert_action_pair(action: dict, expected_verb: str) -> dict:
    """Every Action.Execute must carry an Action.Submit fallback with same data."""
    assert action["type"] == "Action.Execute"
    assert action["verb"] == expected_verb
    fallback = action.get("fallback")
    assert fallback is not None, "Action.Execute requires Action.Submit fallback"
    assert fallback["type"] == "Action.Submit"
    assert fallback["data"] == action["data"]
    return action["data"]


# --- build_question_card ------------------------------------------------------

def test_question_card_round_trips_state_via_actions() -> None:
    state = {"step": "ask_surface", "filters": {"surface": "foundry"}, "asked": []}
    ask = {
        "slot": "surface",
        "question": "Which platform?",
        "choices": [
            {"title": "Foundry", "value": "foundry"},
            {"title": "Fabric", "value": "fabric"},
        ],
    }

    envelope = build_question_card(ask, filters={"capability": "hr"}, state=state)
    card = _adaptive_card(envelope)

    actions = card["actions"]
    assert len(actions) == 2
    answer_data = _assert_action_pair(actions[0], "answerSlot")
    skip_data = _assert_action_pair(actions[1], "searchNow")
    assert answer_data["slot"] == "surface"
    assert "_state" in answer_data and "_state" in skip_data

    # Round-trip the signed state and confirm we recover the original payload.
    out = card_state.verify_state(answer_data["_state"])
    assert out["step"] == "ask_surface"
    assert out["filters"] == {"surface": "foundry"}
    assert out["asked"] == []
    assert isinstance(out["ts"], int)


def test_question_card_appends_show_all_choice() -> None:
    ask = {
        "slot": "surface",
        "question": "Which platform?",
        "choices": [{"title": "Foundry", "value": "foundry"}],
    }
    card = _adaptive_card(build_question_card(ask, filters={}, state={"x": 1}))

    choiceset = next(b for b in card["body"] if b.get("type") == "Input.ChoiceSet")
    values = [c["value"] for c in choiceset["choices"]]
    assert values == ["foundry", "any"]


def test_question_card_renders_filters_factset_when_present() -> None:
    ask = {"slot": "capability", "question": "What does it do?", "choices": ["hr"]}
    card = _adaptive_card(
        build_question_card(ask, filters={"surface": "foundry"}, state={"x": 1})
    )
    facts = [b for b in card["body"] if b.get("type") == "FactSet"]
    assert len(facts) == 1
    assert facts[0]["facts"][0] == {"title": "surface", "value": "foundry"}


def test_question_card_omits_factset_when_filters_empty() -> None:
    ask = {"slot": "capability", "question": "What does it do?", "choices": ["hr"]}
    card = _adaptive_card(build_question_card(ask, filters={}, state={"x": 1}))
    assert not any(b.get("type") == "FactSet" for b in card["body"])


def test_question_card_choiceset_marks_required_and_expanded() -> None:
    ask = {"slot": "surface", "question": "Q", "choices": ["foundry"]}
    card = _adaptive_card(build_question_card(ask, filters={}, state={"x": 1}))
    choiceset = next(b for b in card["body"] if b.get("type") == "Input.ChoiceSet")
    assert choiceset["id"] == "surface"
    assert choiceset["style"] == "expanded"
    assert choiceset["isRequired"] is True


# --- build_progress_card ------------------------------------------------------

def test_progress_card_renders_count_and_searching_for_each_surface() -> None:
    state = {"step": "search"}
    progress = {"foundry": {"count": 12, "error": None}}
    envelope = build_progress_card(progress, state=state)
    card = _adaptive_card(envelope)

    # Pull all TextBlock text values for inspection.
    texts: list[str] = []
    for item in card["body"]:
        if item.get("type") == "ColumnSet":
            for col in item["columns"]:
                for block in col.get("items", []):
                    if block.get("type") == "TextBlock":
                        texts.append(block["text"])
        elif item.get("type") == "TextBlock":
            texts.append(item["text"])

    assert "Searching your tenant…" in texts
    assert "12 ✓" in texts
    # Three other surfaces still searching.
    assert texts.count("searching…") == 3


def test_progress_card_round_trips_state_via_cancel_action() -> None:
    progress: dict = {}
    state = {"step": "search", "filters": {"surface": "any"}}
    card = _adaptive_card(build_progress_card(progress, state=state))
    actions = card["actions"]
    assert len(actions) == 1
    data = _assert_action_pair(actions[0], "cancelSearch")
    out = card_state.verify_state(data["_state"])
    assert out["filters"] == {"surface": "any"}


def test_progress_card_sets_attachment_id_when_message_id_provided() -> None:
    envelope = build_progress_card({}, state={"x": 1}, message_id="msg-123")
    assert envelope["attachments"][0]["id"] == "msg-123"


def test_progress_card_omits_attachment_id_when_no_message_id() -> None:
    envelope = build_progress_card({}, state={"x": 1})
    assert "id" not in envelope["attachments"][0]


def test_progress_card_renders_error_for_failed_surface() -> None:
    progress = {"fabric": {"count": 0, "error": "rate_limited"}}
    card = _adaptive_card(build_progress_card(progress, state={"x": 1}))
    texts: list[str] = []
    for item in card["body"]:
        if item.get("type") == "ColumnSet":
            for col in item["columns"]:
                for block in col.get("items", []):
                    if block.get("type") == "TextBlock":
                        texts.append(block["text"])
    assert any("rate_limited" in t for t in texts)


# --- build_results_card -------------------------------------------------------

def test_results_card_includes_retry_action_per_failed_surface() -> None:
    results = [
        {
            "surface": "foundry",
            "id": "ag-1",
            "name": "HR Bot",
            "description": "onboarding helper",
            "owner": "alice@example.com",
            "deepLink": "https://example/ag-1",
        }
    ]
    state = {"step": "results"}
    envelope = build_results_card(
        results, filters={}, failed_surfaces=["fabric"], state=state
    )
    card = _adaptive_card(envelope)

    actions = card.get("actions") or []
    retry_actions = [a for a in actions if a.get("verb") == "retrySurface"]
    assert len(retry_actions) == 1
    data = _assert_action_pair(retry_actions[0], "retrySurface")
    assert data["surface"] == "fabric"
    out = card_state.verify_state(data["_state"])
    assert out["step"] == "results"


def test_results_card_groups_by_surface_and_caps_at_ten() -> None:
    results = [
        {
            "surface": "foundry",
            "name": f"Bot {i}",
            "description": "x",
            "owner": "o",
            "deepLink": f"https://example/{i}",
        }
        for i in range(15)
    ]
    card = _adaptive_card(
        build_results_card(results, filters={}, failed_surfaces=[], state={"x": 1})
    )
    name_blocks = [
        b for b in card["body"]
        if b.get("type") == "TextBlock"
        and b.get("text", "").startswith("[Bot")
    ]
    assert len(name_blocks) == 10


def test_results_card_renders_total_and_filters() -> None:
    results = [
        {
            "surface": "foundry",
            "name": "Bot",
            "description": "",
            "owner": "",
            "deepLink": "",
        }
    ]
    card = _adaptive_card(
        build_results_card(
            results, filters={"surface": "foundry"}, failed_surfaces=[], state={"x": 1}
        )
    )
    headers = [b for b in card["body"] if b.get("type") == "TextBlock"]
    assert any("1 agents found" in b["text"] for b in headers)
    assert any(b.get("type") == "FactSet" for b in card["body"])


def test_results_card_empty_shows_start_over() -> None:
    envelope = build_results_card(
        [], filters={"surface": "any"}, failed_surfaces=[], state={"x": 1}
    )
    card = _adaptive_card(envelope)
    actions = card["actions"]
    assert len(actions) == 1
    data = _assert_action_pair(actions[0], "searchNow")
    assert "_state" in data
    assert any(
        "No agents matched" in b["text"]
        for b in card["body"]
        if b.get("type") == "TextBlock"
    )


def test_results_card_truncates_long_descriptions() -> None:
    results = [
        {
            "surface": "foundry",
            "name": "Bot",
            "description": "x" * 500,
            "owner": "",
            "deepLink": "",
        }
    ]
    card = _adaptive_card(
        build_results_card(results, filters={}, failed_surfaces=[], state={"x": 1})
    )
    desc_blocks = [
        b for b in card["body"]
        if b.get("type") == "TextBlock" and b.get("isSubtle") is True
    ]
    assert any(b["text"].endswith("…") and len(b["text"]) <= 120 for b in desc_blocks)


# --- build_error_card ---------------------------------------------------------

def test_error_card_includes_correlation_id_and_signed_action() -> None:
    state = {"step": "error", "filters": {}}
    envelope = build_error_card("op-abc-123", state=state)
    card = _adaptive_card(envelope)

    texts = [b["text"] for b in card["body"] if b.get("type") == "TextBlock"]
    assert any("Reference: op-abc-123" in t for t in texts)
    assert any("Something went wrong" in t for t in texts)

    actions = card["actions"]
    assert len(actions) == 1
    data = _assert_action_pair(actions[0], "searchNow")
    out = card_state.verify_state(data["_state"])
    assert out["step"] == "error"
