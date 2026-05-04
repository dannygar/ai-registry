"""SDK-free turn runner for the Teams agent-discovery bot.

Phase 5.2 deliverable. The turn logic lives here — separated from
:mod:`teams_bot.app` — so unit tests can exercise the full flow without the
``microsoft-agents-hosting-aiohttp`` SDK installed (the SDK API surface is
still pre-1.0 and shifts between versions; see ``WI-01`` in the research log).

``run_turn`` is invoked by ``app.py`` for both the ``message`` activity path
(``submit = activity.value or {}``) and the ``invoke`` activity path
(``submit = activity.value.action.data``).

Architecture references: :doc:`research/2026-05-04/teams-agent-discovery-bot-research`
``app.py`` Complete Examples section — this module mirrors ``_run_turn``
verbatim with the facade abstraction added.
"""
from __future__ import annotations

import logging
import uuid
from typing import Any, Awaitable, Callable, Optional, Protocol

from teams_bot import card_state, cards
from teams_bot.card_state import SecurityError

logger = logging.getLogger(__name__)


MAX_QUESTIONS = 2


class ActivityRef(Protocol):
    """Minimal shape returned by ``send_activity`` for streaming updates."""

    @property
    def id(self) -> str: ...


class TurnContextFacade(Protocol):
    """Adapter shape that ``run_turn`` consumes.

    Production wraps the SDK's ``TurnContext`` with this shape; tests pass a
    plain mock implementing the same methods. Defining this as
    :class:`typing.Protocol` keeps the contract documentation-only at
    runtime — duck typing carries the load.
    """

    @property
    def sso_token(self) -> str | None: ...

    async def send_typing(self) -> None: ...

    async def send_activity(self, activity: dict) -> ActivityRef: ...

    async def update_activity(self, ref: ActivityRef, activity: dict) -> None: ...


# Type aliases for the dependency-injected callables (kept public so app.py
# and tests can reuse them).
ClarifierFn = Callable[..., Awaitable[dict]]
FanoutFn = Callable[..., Awaitable[tuple[list, list[str]]]]


def _initial_prior() -> dict[str, Any]:
    """Build a fresh ``prior`` dict with a new session id."""
    return {
        "filters": {},
        "asked": [],
        "failedSurfaces": [],
        "session_id": str(uuid.uuid4()),
    }


def _recover_prior(submit: dict) -> dict[str, Any]:
    """HMAC-verify the ``_state`` payload from a card submit, or start fresh.

    Tampered / expired / malformed payloads silently fall back to a new
    session — no oracle is leaked (DR-02).
    """
    signed = submit.get("_state") if isinstance(submit, dict) else None
    if not isinstance(signed, dict):
        return _initial_prior()
    try:
        prior = card_state.verify_state(signed)
    except SecurityError:
        return _initial_prior()
    # Normalize legacy / partial payloads.
    prior.setdefault("filters", {})
    prior.setdefault("asked", [])
    prior.setdefault("failedSurfaces", [])
    prior.setdefault("session_id", str(uuid.uuid4()))
    if not isinstance(prior["filters"], dict):
        prior["filters"] = {}
    if not isinstance(prior["asked"], list):
        prior["asked"] = []
    if not isinstance(prior["failedSurfaces"], list):
        prior["failedSurfaces"] = []
    return prior


def _merge_answer_slot(prior: dict, submit: dict) -> None:
    """Apply a ``verb=answerSlot`` submission to ``prior`` in-place."""
    slot = submit.get("slot")
    if not slot:
        return
    value = submit.get(slot, "any")
    prior["filters"][slot] = value
    if slot not in prior["asked"]:
        prior["asked"].append(slot)


async def run_turn(
    ctx: TurnContextFacade,
    *,
    user_text: str,
    submit: dict,
    clarifier_fn: Optional[ClarifierFn] = None,
    fanout_fn: Optional[FanoutFn] = None,
) -> None:
    """Run a single bot turn end-to-end.

    Parameters
    ----------
    ctx:
        Production wrapper around the SDK ``TurnContext``; tests pass a mock.
        Must expose ``sso_token``, ``send_typing``, ``send_activity``, and
        ``update_activity``.
    user_text:
        ``activity.text`` for ``message`` activities; empty string for
        ``invoke`` (Adaptive Card) activities.
    submit:
        For ``message`` activities: ``activity.value or {}``. For ``invoke``
        activities: ``activity.value.action.data``.
    clarifier_fn / fanout_fn:
        Dependency-injected for tests. Default to the production
        :func:`teams_bot.clarifier.run_clarifier` and
        :func:`teams_bot.fanout.live_fanout`.
    """
    if clarifier_fn is None:
        from teams_bot.clarifier import run_clarifier as clarifier_fn  # type: ignore[assignment]
    if fanout_fn is None:
        from teams_bot.fanout import live_fanout as fanout_fn  # type: ignore[assignment]

    submit = submit if isinstance(submit, dict) else {}

    # Send typing immediately so the user sees activity even on the long
    # search branch (research doc latency budget — first paint < 1 s P50).
    try:
        await ctx.send_typing()
    except Exception:  # noqa: BLE001 — typing is best-effort
        logger.debug("send_typing failed (non-fatal)", exc_info=True)

    prior = _recover_prior(submit)

    if submit.get("verb") == "answerSlot":
        _merge_answer_slot(prior, submit)

    force_search = submit.get("verb") in ("searchNow", "retrySurface")

    # Clarifier failures degrade to safe fallback inside ``run_clarifier`` —
    # no try/except needed here (the function never raises).
    decision = await clarifier_fn(user_text=user_text, prior=prior)

    for k, v in (decision.get("filters") or {}).items():
        prior["filters"].setdefault(k, v)

    ask = decision.get("ask") or {}
    ask_slot = ask.get("slot") if isinstance(ask, dict) else None
    can_ask = (
        not force_search
        and decision.get("action") == "ask"
        and isinstance(ask, dict)
        and ask_slot
        and len(prior["asked"]) < MAX_QUESTIONS
        and ask_slot not in prior["asked"]
    )

    if can_ask:
        await ctx.send_activity(
            cards.build_question_card(ask, filters=prior["filters"], state=prior)
        )
        return

    # Search branch: placeholder + streaming partials + final results card.
    fallback_marker = decision.get("fallback")
    header_note: str | None = None
    if fallback_marker == "foundry_unhealthy":
        header_note = "Clarifier unavailable; running broad search."
    try:
        placeholder = await ctx.send_activity(
            cards.build_progress_card(
                {}, state=prior, header_note=header_note
            )
        )

        async def on_partial(progress: dict, failed: list[str]) -> None:
            prior["failedSurfaces"] = list(failed)
            try:
                await ctx.update_activity(
                    placeholder,
                    cards.build_progress_card(
                        progress,
                        state=prior,
                        message_id=getattr(placeholder, "id", None),
                        header_note=header_note,
                    ),
                )
            except Exception:  # noqa: BLE001 — partial updates are best-effort
                logger.debug("update_activity partial failed", exc_info=True)

        only_surfaces: list[str] | None = None
        if submit.get("verb") == "retrySurface":
            surface = submit.get("surface")
            if isinstance(surface, str) and surface:
                only_surfaces = [surface]

        results, failed = await fanout_fn(
            sso_token=ctx.sso_token,
            filters=prior["filters"],
            only_surfaces=only_surfaces,
            on_partial_cb=on_partial,
        )
        prior["failedSurfaces"] = list(failed)
        await ctx.send_activity(
            cards.build_results_card(results, prior["filters"], failed, state=prior)
        )
    except Exception:  # noqa: BLE001 — last-resort safety net
        correlation_id = str(uuid.uuid4())
        logger.exception(
            "run_turn search branch failed; correlation_id=%s session_id=%s",
            correlation_id,
            prior.get("session_id"),
        )
        try:
            await ctx.send_activity(
                cards.build_error_card(correlation_id, state=prior)
            )
        except Exception:  # noqa: BLE001
            logger.exception("error card send also failed")
