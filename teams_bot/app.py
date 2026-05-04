"""Microsoft 365 Agents SDK ``AgentApplication`` wiring.

Phase 5.2 deliverable. All SDK imports are **lazy** (deferred to
:func:`build_app` and the ``_make_facade`` helpers) so this module is
importable without ``microsoft-agents-hosting-aiohttp`` installed — required
by the SDK-uncertainty strategy: tests import :mod:`teams_bot.turn` directly
without ever touching the SDK.

Routing:
* ``@AGENT_APP.activity("message")`` — text turn → :func:`turn.run_turn` with
  ``submit = activity.value or {}``.
* ``@AGENT_APP.activity("invoke")`` — generic decorator branched on
  ``activity.name`` (DD-06; do **not** use ``@AGENT_APP.adaptive_card_invoke``
  alias, which moves between SDK versions). Co-routes ``adaptiveCard/action``
  through ``run_turn`` and ``signin/tokenExchange`` / ``signin/verifyState``
  through :mod:`teams_bot.sso`.
"""
from __future__ import annotations

import logging
import os
from typing import Any

from teams_bot import sso, turn

logger = logging.getLogger(__name__)


def _get_oid(context: Any) -> str:
    """Extract the Entra ``aad_object_id`` from a TurnContext-like object.

    Teams activities carry ``activity.from.aad_object_id``. Falls back to
    ``activity.from.id`` for non-Teams channels (Agents Playground).
    """
    activity = getattr(context, "activity", None)
    if activity is None:
        return ""
    sender = getattr(activity, "from_property", None) or getattr(activity, "from", None)
    if sender is None:
        return ""
    oid = getattr(sender, "aad_object_id", None) or getattr(sender, "id", None)
    return str(oid or "")


def _make_facade(context: Any) -> turn.TurnContextFacade:
    """Adapt an SDK ``TurnContext`` to :class:`turn.TurnContextFacade`.

    Imports any SDK types lazily; falls back to dict-shaped activities so
    the facade does not require SDK class instantiation when sending.
    """

    class _Facade:
        def __init__(self, _ctx: Any) -> None:
            self._ctx = _ctx
            self._oid = _get_oid(_ctx)

        @property
        def sso_token(self) -> str | None:
            return sso.get_cached_assertion(self._oid)

        async def send_typing(self) -> None:
            # Wrap the SDK's typing helper if available; else send a typing
            # activity dict (the SDK accepts dict-shaped activities at the
            # adapter boundary).
            send_typing = getattr(self._ctx, "send_typing_activity", None)
            if callable(send_typing):
                await send_typing()
                return
            await self._ctx.send_activity({"type": "typing"})

        async def send_activity(self, activity: dict) -> Any:
            return await self._ctx.send_activity(activity)

        async def update_activity(self, ref: Any, activity: dict) -> None:
            # The SDK's ``update_activity`` takes the activity object with an
            # ``id`` set. Inject the id from the placeholder ref if present.
            if isinstance(activity, dict):
                ref_id = getattr(ref, "id", None)
                if ref_id and "id" not in activity:
                    activity = {**activity, "id": ref_id}
            await self._ctx.update_activity(activity)

    return _Facade(context)


def build_app() -> Any:
    """Build the M365 Agents SDK ``AgentApplication`` with handlers attached.

    All SDK imports happen here so module-import in tests stays SDK-free.
    Raises ``ImportError`` with a clear remediation message when the SDK is
    not installed.
    """
    try:
        from microsoft.agents.hosting.aiohttp import CloudAdapter
        from microsoft.agents.hosting.core import (  # type: ignore[import-not-found]
            AgentApplication,
            MemoryStorage,
            TurnState,
        )
    except ImportError as exc:
        raise ImportError(
            "Microsoft 365 Agents SDK is not installed. "
            "Run `pip install microsoft-agents-hosting-aiohttp` "
            "before calling build_app(). Underlying error: " + str(exc)
        ) from exc

    agent_app = AgentApplication[TurnState](
        storage=MemoryStorage(),
        adapter=CloudAdapter(),
    )
    connection_name = os.environ.get("AAD_CONNECTION_NAME", "graph")

    # PD-01 / WI-01: try to register the SDK ``UserAuthorization`` middleware
    # so the platform drives the OAuthCard + signin/* lifecycle. The SDK
    # surface is still pre-1.0 (see WI-01); if any of the import/attribute
    # access/constructor calls fails, fall back to the manual signin/* invoke
    # handlers from Phase 5 (which remain wired below as the default path).
    #
    # Auto-replay is intentionally NOT enabled: per DD-07 we keep the
    # require-resend SSO semantics so the bot never buffers original
    # activities (no-storage contract).
    use_user_auth_middleware = False
    try:
        from microsoft.agents.hosting.core import (  # type: ignore[import-not-found]
            UserAuthorization,
        )

        agent_app.user_authorization = UserAuthorization(  # type: ignore[attr-defined]
            connection_name=connection_name,
            auto_sign_in=False,
        )
        use_user_auth_middleware = True
        logger.info(
            "UserAuthorization middleware registered (auto-replay disabled, DD-07)"
        )
    except (ImportError, AttributeError, TypeError) as exc:
        logger.warning(
            "UserAuthorization middleware unavailable (%s); "
            "falling back to manual signin/* invoke handlers (Phase 5 path)",
            exc,
        )

    @agent_app.activity("message")  # type: ignore[misc]
    async def on_message(context: Any, state: Any) -> None:  # noqa: ARG001
        oid = _get_oid(context)
        if not sso.get_cached_assertion(oid):
            # No cached assertion — send OAuthCard and bail. Per DD-07
            # require-resend semantics, the user must re-send their question
            # after sign-in completes.
            await context.send_activity(
                sso.build_oauth_card_activity(connection_name)
            )
            return
        facade = _make_facade(context)
        submit = getattr(context.activity, "value", None) or {}
        user_text = getattr(context.activity, "text", "") or ""
        await turn.run_turn(facade, user_text=user_text, submit=submit)

    @agent_app.activity("invoke")  # type: ignore[misc]
    async def on_invoke(context: Any, state: Any) -> Any:  # noqa: ARG001
        name = getattr(context.activity, "name", "")
        value = getattr(context.activity, "value", None) or {}

        if name == "adaptiveCard/action":
            # Card actions arrive as invoke; payload is at activity.value.action.data.
            action = value.get("action") if isinstance(value, dict) else None
            data = action.get("data") if isinstance(action, dict) else None
            if not isinstance(data, dict):
                data = {}
            facade = _make_facade(context)
            await turn.run_turn(facade, user_text="", submit=data)
            return {
                "status_code": 200,
                "type": "application/vnd.microsoft.activity.message",
                "value": {},
            }

        # When the SDK ``UserAuthorization`` middleware is active it owns the
        # signin/* lifecycle; defer to it. Otherwise route to the Phase 5
        # manual handlers in :mod:`teams_bot.sso`.
        if not use_user_auth_middleware:
            if name == "signin/tokenExchange":
                ok = await sso.handle_signin_token_exchange(
                    value if isinstance(value, dict) else {},
                    _get_oid(context),
                )
                return {"status_code": 200 if ok else 412, "value": {}}

            if name == "signin/verifyState":
                ok = await sso.handle_signin_verify_state(
                    value if isinstance(value, dict) else {},
                    _get_oid(context),
                )
                return {"status_code": 200 if ok else 412, "value": {}}

        return {"status_code": 501, "value": {}}

    return agent_app
