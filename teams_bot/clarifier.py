"""Foundry-hosted clarifier agent invocation.

``run_clarifier`` is a pure-function wrapper around a Foundry agent run with
strict structured output (JSON schema). Inputs are the user's latest text plus
a ``prior`` dict carrying ``filters`` and ``asked`` (the slots already
queried). Output is a schema-validated dict of shape::

    {"filters": {...}, "action": "ask"|"search"|"present", "ask": {...} | None}

On any failure (missing env, transport error, malformed JSON, schema-validation
failure) the function returns a safe-fallback ``{"filters": {}, "action":
"search", "ask": None}`` so the bot proceeds to fan-out rather than dying.

Repository policy: do **not** use ``DefaultAzureCredential``. Auth is
selected at call time:

* If ``UAMI_CLIENT_ID`` is set (production / ACA), use
  ``ManagedIdentityCredential(client_id=...)``.
* Otherwise (local dev) chain ``AzureCliCredential`` then
  ``AzureDeveloperCliCredential`` so either ``az login`` or ``azd auth login``
  works.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import pathlib
from typing import Any

from teams_bot import telemetry

logger = logging.getLogger(__name__)


_SCHEMA_PATH = pathlib.Path(__file__).with_name("clarifier_schema.json")
_SAFE_FALLBACK: dict[str, Any] = {
    "filters": {},
    "action": "search",
    "ask": None,
}

# Cap the polling loop at 30 s; the clarifier is a small, fast agent and any
# longer means the bot should give up and fall through to fan-out.
_RUN_POLL_TIMEOUT_SEC = 30.0
_RUN_POLL_INTERVAL_SEC = 0.5

# WI-10: graceful-degradation counter. Increments on each Foundry transient
# failure (HTTP 5xx, timeout, network error); resets on any successful run.
# At >= 3 consecutive transient failures the clarifier returns a hard
# fallback so the UI can warn the user that clarification is unavailable.
_FOUNDRY_UNHEALTHY_THRESHOLD = 3
_consecutive_foundry_failures = 0


def _reset_failure_counter() -> None:
    global _consecutive_foundry_failures
    _consecutive_foundry_failures = 0


def _record_transient_failure() -> int:
    global _consecutive_foundry_failures
    _consecutive_foundry_failures += 1
    return _consecutive_foundry_failures


def _is_transient_error(exc: BaseException) -> bool:
    """Return True for HTTP 5xx, timeouts, and network errors.

    Identification is by ``status_code`` attribute (Azure SDK
    ``HttpResponseError``) plus a small allow-list of well-known transport
    exception class names so the check works without importing the
    underlying SDKs.
    """
    if isinstance(exc, asyncio.TimeoutError):
        return True
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(exc, "status", None)
    if isinstance(status, int) and 500 <= status < 600:
        return True
    transient_names = {
        "ServiceRequestError",
        "ServiceResponseError",
        "ConnectionError",
        "ClientConnectorError",
        "ClientOSError",
        "ServerDisconnectedError",
        "TimeoutError",
    }
    return type(exc).__name__ in transient_names


def _safe_fallback(reason: str, *, foundry_unhealthy: bool = False) -> dict:
    """Emit a clarifier-dropoff event and return the safe fallback decision."""
    telemetry.emit_event(
        telemetry.EVT_CLARIFIER_DROPOFF, {"reason": reason}
    )
    if foundry_unhealthy:
        return {
            "filters": {},
            "action": "search",
            "ask": None,
            "fallback": "foundry_unhealthy",
        }
    return dict(_SAFE_FALLBACK)


def _load_schema() -> dict[str, Any]:
    """Load the structured-output JSON schema from disk, lazily."""
    return json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))


def _build_credential() -> Any:
    """Build a credential per repo policy (no ``DefaultAzureCredential``)."""
    uami_client_id = os.environ.get("UAMI_CLIENT_ID")
    if uami_client_id:
        from azure.identity.aio import ManagedIdentityCredential

        return ManagedIdentityCredential(client_id=uami_client_id)

    from azure.identity.aio import (
        AzureCliCredential,
        AzureDeveloperCliCredential,
        ChainedTokenCredential,
    )

    return ChainedTokenCredential(
        AzureCliCredential(),
        AzureDeveloperCliCredential(),
    )


async def run_clarifier(*, user_text: str, prior: dict) -> dict:
    """Invoke the Foundry clarifier agent and return a schema-validated plan.

    Parameters
    ----------
    user_text:
        Latest user utterance.
    prior:
        ``{"filters": {...}, "asked": [slot, ...]}`` — slots already extracted
        and slots already queried in earlier turns. The clarifier honors
        ``asked`` (it must not re-ask a slot) per the system prompt.

    Returns
    -------
    dict
        Schema-validated plan, or ``_SAFE_FALLBACK`` on any error.
    """
    try:
        agent_id = os.environ["CLARIFIER_AGENT_ID"]
        endpoint = os.environ["FOUNDRY_PROJECT_ENDPOINT"]
    except KeyError as exc:
        logger.warning("clarifier env missing: %s; using safe fallback", exc)
        return _safe_fallback("missing_env")

    try:
        schema = _load_schema()
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("clarifier schema unreadable: %s; safe fallback", exc)
        return _safe_fallback("schema_unreadable")

    message_body = json.dumps(
        {
            "user_text": user_text,
            "filters": dict(prior.get("filters") or {}),
            "asked": list(prior.get("asked") or []),
        }
    )

    try:
        from azure.ai.projects.aio import AIProjectClient
    except ImportError as exc:
        logger.warning("azure.ai.projects not importable: %s; safe fallback", exc)
        return _safe_fallback("sdk_unavailable")

    try:
        import jsonschema
    except ImportError as exc:
        logger.warning("jsonschema not importable: %s; safe fallback", exc)
        return _safe_fallback("sdk_unavailable")

    credential = _build_credential()
    try:
        async with credential:  # type: ignore[union-attr]
            async with AIProjectClient(
                endpoint=endpoint, credential=credential
            ) as client:
                raw = await _run_agent(
                    client=client,
                    agent_id=agent_id,
                    schema=schema,
                    message_body=message_body,
                )
    except Exception as exc:  # noqa: BLE001 - all errors degrade to fallback
        logger.warning("clarifier run failed: %s; safe fallback", exc)
        if _is_transient_error(exc):
            n = _record_transient_failure()
            if n >= _FOUNDRY_UNHEALTHY_THRESHOLD:
                return _safe_fallback(
                    "foundry_unhealthy", foundry_unhealthy=True
                )
            return _safe_fallback("transient_error")
        return _safe_fallback("run_failed")

    if not raw:
        return _safe_fallback("empty_response")

    try:
        plan = json.loads(raw)
    except (json.JSONDecodeError, ValueError) as exc:
        logger.warning("clarifier returned non-JSON: %s; safe fallback", exc)
        return _safe_fallback("json_invalid")

    try:
        jsonschema.validate(instance=plan, schema=schema)
    except jsonschema.ValidationError as exc:
        logger.warning(
            "clarifier output failed schema validation: %s; safe fallback",
            exc.message,
        )
        return _safe_fallback("schema_validation")

    plan.setdefault("filters", {})
    plan.setdefault("ask", None)
    # Successful turn — reset the consecutive-failure counter so a single
    # successful call recovers from earlier transient blips.
    _reset_failure_counter()

    if plan.get("action") == "ask" and isinstance(plan.get("ask"), dict):
        slot = plan["ask"].get("slot")
        telemetry.emit_event(
            telemetry.EVT_CLARIFIER_ASKED,
            {
                "slot": str(slot) if slot is not None else "",
                "asked_count": len(prior.get("asked") or []),
            },
        )
    return plan


async def _run_agent(
    *,
    client: Any,
    agent_id: str,
    schema: dict,
    message_body: str,
) -> str | None:
    """Drive a single Foundry agent run end-to-end and return the raw text.

    Uses the ``client.agents.create_thread / create_message / create_run``
    polling pattern with a strict ``json_schema`` ``response_format``. Returns
    ``None`` if no assistant message is produced.
    """
    response_format = {
        "type": "json_schema",
        "json_schema": {
            "name": "AgentFinderClarifierResponse",
            "strict": True,
            "schema": schema,
        },
    }

    thread = await client.agents.create_thread()
    thread_id = _attr_or_key(thread, "id")

    await client.agents.create_message(
        thread_id=thread_id,
        role="user",
        content=message_body,
    )

    run = await client.agents.create_run(
        thread_id=thread_id,
        assistant_id=agent_id,
        response_format=response_format,
    )
    run_id = _attr_or_key(run, "id")

    deadline = asyncio.get_event_loop().time() + _RUN_POLL_TIMEOUT_SEC
    while True:
        status = _attr_or_key(run, "status")
        if status in ("completed", "failed", "cancelled", "expired"):
            break
        if asyncio.get_event_loop().time() > deadline:
            logger.warning("clarifier run %s timed out", run_id)
            return None
        await asyncio.sleep(_RUN_POLL_INTERVAL_SEC)
        run = await client.agents.get_run(thread_id=thread_id, run_id=run_id)

    if status != "completed":
        logger.warning("clarifier run %s ended in status=%s", run_id, status)
        return None

    messages = await client.agents.list_messages(thread_id=thread_id)
    items = _attr_or_key(messages, "data") or []
    for msg in items:
        role = _attr_or_key(msg, "role")
        if role != "assistant":
            continue
        content = _attr_or_key(msg, "content") or []
        for part in content:
            text = _attr_or_key(part, "text")
            if text is None:
                continue
            if isinstance(text, str):
                if text.strip():
                    return text
                continue
            value = _attr_or_key(text, "value")
            if isinstance(value, str) and value.strip():
                return value
    return None


def _attr_or_key(obj: Any, name: str) -> Any:
    """Return ``obj.<name>`` if present else ``obj[name]`` else ``None``."""
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)
