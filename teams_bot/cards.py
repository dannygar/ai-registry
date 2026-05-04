"""Adaptive Card builders (question / progress / results / error).

All cards round-trip a signed ``_state`` field via :mod:`teams_bot.card_state`.
Each builder returns a plain ``dict`` shaped as a Bot Framework message
activity envelope::

    {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "content": <Adaptive Card 1.5 JSON>,
            }
        ],
    }

This shape is portable across the M365 Agents SDK ``Activity`` constructor and
keeps tests free of SDK imports (the activity SDK can wrap the dict at send
time). Every interactive ``Action.Execute`` includes an ``Action.Submit``
``fallback`` for clients that do not implement Adaptive Card 1.4+ actions, and
both carry the same ``_state`` HMAC payload so server-side handling is
identical regardless of which action verb ultimately fires.
"""
from __future__ import annotations

import logging
from typing import Any

from teams_bot import card_state

logger = logging.getLogger(__name__)


_ADAPTIVE_CARD_CONTENT_TYPE = "application/vnd.microsoft.card.adaptive"
_ADAPTIVE_CARD_VERSION = "1.5"


def _signed(state: dict) -> dict:
    """Return ``card_state.sign_state(state)`` once for embedding in actions.

    Centralised so tests can verify a single signed blob is reused across
    multiple action ``data`` payloads in one card.
    """
    return card_state.sign_state(state)


def _envelope(card: dict, *, message_id: str | None = None) -> dict:
    """Wrap an Adaptive Card JSON object in a message activity attachment."""
    attachment: dict[str, Any] = {
        "contentType": _ADAPTIVE_CARD_CONTENT_TYPE,
        "content": card,
    }
    if message_id is not None:
        attachment["id"] = message_id
    return {"type": "message", "attachments": [attachment]}


def _execute_with_fallback(
    *, title: str, verb: str, data: dict
) -> dict:
    """Build an ``Action.Execute`` plus an ``Action.Submit`` fallback.

    Both action types receive the same ``data`` payload (including the signed
    ``_state``) so the bot's invoke handler can route off ``data["verb"]``
    regardless of which path the Teams client took.
    """
    return {
        "type": "Action.Execute",
        "title": title,
        "verb": verb,
        "data": data,
        "fallback": {
            "type": "Action.Submit",
            "title": title,
            "data": data,
        },
    }


def _filters_factset(filters: dict) -> dict | None:
    """Render a non-empty filters dict as an Adaptive Card ``FactSet``."""
    if not filters:
        return None
    facts = [
        {"title": str(k), "value": str(v)}
        for k, v in filters.items()
        if v is not None
    ]
    if not facts:
        return None
    return {"type": "FactSet", "facts": facts}


def build_question_card(ask: dict, *, filters: dict, state: dict) -> dict:
    """Build the clarifying-question card.

    Parameters
    ----------
    ask:
        ``{"slot": str, "question": str, "choices": [{"title": str, "value": str}, ...]}``
        The clarifier's structured ``ask`` payload. Choices may be a list of
        plain strings; in that case ``title == value``.
    filters:
        Currently-known filter slots (rendered as a ``FactSet`` summary).
    state:
        Dialog state dict to HMAC-sign and round-trip back via every action.
    """
    signed = _signed(state)
    slot = ask["slot"]
    question = ask["question"]
    raw_choices = list(ask.get("choices") or [])

    choices: list[dict[str, str]] = []
    seen_values: set[str] = set()
    for choice in raw_choices:
        if isinstance(choice, str):
            title = value = choice
        else:
            title = str(choice.get("title", choice.get("value", "")))
            value = str(choice.get("value", choice.get("title", "")))
        if not value or value in seen_values:
            continue
        seen_values.add(value)
        choices.append({"title": title, "value": value})

    if "any" not in seen_values:
        choices.append({"title": "I don't know — show all", "value": "any"})

    body: list[dict[str, Any]] = []
    facts = _filters_factset(filters)
    if facts is not None:
        body.append(facts)
    body.append(
        {
            "type": "TextBlock",
            "text": question,
            "wrap": True,
            "weight": "Bolder",
        }
    )
    body.append(
        {
            "type": "Input.ChoiceSet",
            "id": slot,
            "style": "expanded",
            "isRequired": True,
            "choices": choices,
        }
    )

    actions = [
        _execute_with_fallback(
            title="Continue",
            verb="answerSlot",
            data={"verb": "answerSlot", "slot": slot, "_state": signed},
        ),
        _execute_with_fallback(
            title="Skip — search now",
            verb="searchNow",
            data={"verb": "searchNow", "_state": signed},
        ),
    ]

    card = {
        "type": "AdaptiveCard",
        "version": _ADAPTIVE_CARD_VERSION,
        "body": body,
        "actions": actions,
    }
    return _envelope(card)


_SURFACE_LABELS = {
    "foundry": "Azure AI Foundry",
    "power_platform": "Microsoft Copilot Studio",
    "fabric": "Microsoft Fabric",
    "teams": "Microsoft Teams",
}


def build_progress_card(
    progress: dict,
    *,
    state: dict,
    message_id: str | None = None,
    header_note: str | None = None,
) -> dict:
    """Build the streaming-placeholder progress card.

    ``progress`` maps surface name → ``{"count": int, "error": str | None}``.
    Surfaces missing from the dict render as "searching…".

    ``header_note`` (WI-10): optional text rendered above the search header.
    Used to surface the clarifier ``foundry_unhealthy`` fallback message
    ("Clarifier unavailable; running broad search.") so the user understands
    why no clarifying question was asked.
    """
    signed = _signed(state)
    body: list[dict[str, Any]] = []
    if header_note:
        body.append(
            {
                "type": "TextBlock",
                "text": header_note,
                "wrap": True,
                "isSubtle": True,
            }
        )
    body.append(
        {
            "type": "TextBlock",
            "text": "Searching your tenant…",
            "weight": "Bolder",
            "wrap": True,
        }
    )

    for key, label in _SURFACE_LABELS.items():
        entry = progress.get(key)
        if entry is None:
            status_text = "searching…"
        elif entry.get("error"):
            status_text = f"⚠ {entry['error']}"
        else:
            count = entry.get("count", 0)
            status_text = f"{count} ✓"

        body.append(
            {
                "type": "ColumnSet",
                "columns": [
                    {
                        "type": "Column",
                        "width": "stretch",
                        "items": [
                            {"type": "TextBlock", "text": label, "wrap": True},
                        ],
                    },
                    {
                        "type": "Column",
                        "width": "auto",
                        "items": [
                            {
                                "type": "TextBlock",
                                "text": status_text,
                                "wrap": True,
                                "isSubtle": entry is None,
                            },
                        ],
                    },
                ],
            }
        )

    # A signed Cancel placeholder action so the streaming card carries the
    # state forward (no-op handler at the moment; wired in Phase 5).
    actions = [
        _execute_with_fallback(
            title="Cancel",
            verb="cancelSearch",
            data={"verb": "cancelSearch", "_state": signed},
        ),
    ]

    card = {
        "type": "AdaptiveCard",
        "version": _ADAPTIVE_CARD_VERSION,
        "body": body,
        "actions": actions,
    }
    return _envelope(card, message_id=message_id)


def _truncate(text: str, length: int = 120) -> str:
    if not text:
        return ""
    if len(text) <= length:
        return text
    return text[: length - 1].rstrip() + "…"


def build_results_card(
    results: list[dict],
    filters: dict,
    failed_surfaces: list[str],
    *,
    state: dict,
) -> dict:
    """Build the final results card grouped by surface.

    ``results`` is a flat list of normalized rows from the surface adapters
    (each has ``surface``, ``name``, ``description``, ``owner``, ``deepLink``).
    ``failed_surfaces`` lists surfaces that errored; each gets a "Retry just X"
    ``Action.Execute`` with ``verb="retrySurface"``.
    """
    signed = _signed(state)
    total = len(results)
    body: list[dict[str, Any]] = []

    if total == 0:
        body.append(
            {
                "type": "TextBlock",
                "text": "No agents matched. Try a different filter.",
                "wrap": True,
                "weight": "Bolder",
            }
        )
        actions = [
            _execute_with_fallback(
                title="Start over",
                verb="searchNow",
                data={"verb": "searchNow", "_state": signed},
            ),
        ]
        card = {
            "type": "AdaptiveCard",
            "version": _ADAPTIVE_CARD_VERSION,
            "body": body,
            "actions": actions,
        }
        return _envelope(card)

    body.append(
        {
            "type": "TextBlock",
            "text": f"{total} agents found",
            "weight": "Bolder",
            "size": "Medium",
            "wrap": True,
        }
    )
    facts = _filters_factset(filters)
    if facts is not None:
        body.append(facts)

    grouped: dict[str, list[dict]] = {}
    for row in results:
        grouped.setdefault(row.get("surface", "unknown"), []).append(row)

    for surface_key, rows in grouped.items():
        label = _SURFACE_LABELS.get(surface_key, surface_key)
        body.append(
            {
                "type": "TextBlock",
                "text": label,
                "weight": "Bolder",
                "wrap": True,
                "spacing": "Medium",
            }
        )
        for row in rows[:10]:
            name = str(row.get("name", "(unnamed)"))
            deep_link = row.get("deepLink")
            description = _truncate(str(row.get("description") or ""))
            owner = str(row.get("owner") or "")

            if deep_link:
                name_text = f"[{name}]({deep_link})"
            else:
                name_text = name
            body.append(
                {
                    "type": "TextBlock",
                    "text": name_text,
                    "wrap": True,
                    "weight": "Bolder",
                }
            )
            if description:
                body.append(
                    {
                        "type": "TextBlock",
                        "text": description,
                        "wrap": True,
                        "isSubtle": True,
                        "spacing": "None",
                    }
                )
            if owner:
                body.append(
                    {
                        "type": "TextBlock",
                        "text": f"Owner: {owner}",
                        "wrap": True,
                        "isSubtle": True,
                        "size": "Small",
                        "spacing": "None",
                    }
                )

    actions: list[dict[str, Any]] = []
    for surface_key in failed_surfaces:
        label = _SURFACE_LABELS.get(surface_key, surface_key)
        actions.append(
            _execute_with_fallback(
                title=f"Retry just {label}",
                verb="retrySurface",
                data={
                    "verb": "retrySurface",
                    "surface": surface_key,
                    "_state": signed,
                },
            )
        )

    card: dict[str, Any] = {
        "type": "AdaptiveCard",
        "version": _ADAPTIVE_CARD_VERSION,
        "body": body,
    }
    if actions:
        card["actions"] = actions
    return _envelope(card)


def build_error_card(correlation_id: str, *, state: dict) -> dict:
    """Build the terminal-failure card with a correlation id reference."""
    signed = _signed(state)
    card = {
        "type": "AdaptiveCard",
        "version": _ADAPTIVE_CARD_VERSION,
        "body": [
            {
                "type": "TextBlock",
                "text": (
                    "Something went wrong searching your tenant. "
                    "Please try again."
                ),
                "wrap": True,
                "weight": "Bolder",
            },
            {
                "type": "TextBlock",
                "text": f"Reference: {correlation_id}",
                "wrap": True,
                "weight": "Lighter",
                "isSubtle": True,
                "size": "Small",
            },
        ],
        "actions": [
            _execute_with_fallback(
                title="Try again",
                verb="searchNow",
                data={"verb": "searchNow", "_state": signed},
            ),
        ],
    }
    return _envelope(card)
