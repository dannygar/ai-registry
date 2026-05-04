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
        return dict(_SAFE_FALLBACK)

    try:
        schema = _load_schema()
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("clarifier schema unreadable: %s; safe fallback", exc)
        return dict(_SAFE_FALLBACK)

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
        return dict(_SAFE_FALLBACK)

    try:
        import jsonschema
    except ImportError as exc:
        logger.warning("jsonschema not importable: %s; safe fallback", exc)
        return dict(_SAFE_FALLBACK)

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
        return dict(_SAFE_FALLBACK)

    if not raw:
        return dict(_SAFE_FALLBACK)

    try:
        plan = json.loads(raw)
    except (json.JSONDecodeError, ValueError) as exc:
        logger.warning("clarifier returned non-JSON: %s; safe fallback", exc)
        return dict(_SAFE_FALLBACK)

    try:
        jsonschema.validate(instance=plan, schema=schema)
    except jsonschema.ValidationError as exc:
        logger.warning(
            "clarifier output failed schema validation: %s; safe fallback",
            exc.message,
        )
        return dict(_SAFE_FALLBACK)

    plan.setdefault("filters", {})
    plan.setdefault("ask", None)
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
