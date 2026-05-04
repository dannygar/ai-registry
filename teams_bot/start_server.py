"""aiohttp container entrypoint for the Teams agent-discovery bot.

Phase 5.3 deliverable. Builds the aiohttp ``web.Application`` factory with:

* JWT audience-validation middleware (``/api/messages``).
* Startup hook fetching ``CARD_STATE_HMAC_KEY`` and ``OBO_CERT_PFX_B64`` from
  Key Vault — using ``ChainedTokenCredential`` in dev (per repo
  ``troubleshooting-authentication`` skill) and
  ``ManagedIdentityCredential(client_id=UAMI_CLIENT_ID)`` in prod. Explicitly
  **not** ``DefaultAzureCredential``.
* ``POST /api/messages`` mounted via the SDK's ``CloudAdapter`` against the
  ``AgentApplication`` returned by :func:`teams_bot.app.build_app`.
* ``GET /healthz`` (always 200 — liveness) and ``GET /readyz`` (200 only after
  the startup hook completes).

Dev fallback: if ``CARD_STATE_HMAC_KEY`` is already set in the environment,
the Key Vault fetch is skipped entirely. This keeps local pytest and Agents
Playground runs friction-free.
"""
from __future__ import annotations

import logging
import os
import secrets
from typing import Any

from aiohttp import web

from teams_bot.auth_middleware import jwt_authorization_middleware

logger = logging.getLogger(__name__)


_READY_FLAG_KEY = "_teams_bot_ready"


def _is_development() -> bool:
    """Return True iff the explicit ``ENVIRONMENT`` env signals dev."""
    return os.environ.get("ENVIRONMENT", "").lower() == "development"


def _build_credential() -> Any:
    """Build a credential per repo policy (NOT ``DefaultAzureCredential``).

    Imported lazily so the module is importable in tests that monkeypatch
    the env. The skill mandates ``ChainedTokenCredential`` in dev and
    ``ManagedIdentityCredential(client_id=UAMI_CLIENT_ID)`` in prod.
    """
    if _is_development():
        from azure.identity import (
            AzureCliCredential,
            AzureDeveloperCliCredential,
            ChainedTokenCredential,
        )

        return ChainedTokenCredential(
            AzureCliCredential(),
            AzureDeveloperCliCredential(),
        )

    from azure.identity import ManagedIdentityCredential

    uami_client_id = os.environ.get("UAMI_CLIENT_ID")
    if not uami_client_id:
        raise RuntimeError(
            "UAMI_CLIENT_ID is required when ENVIRONMENT != 'development'"
        )
    return ManagedIdentityCredential(client_id=uami_client_id)


def _load_secrets_from_keyvault() -> None:
    """Fetch ``CARD_STATE_HMAC_KEY`` and ``OBO_CERT_PFX_B64`` from Key Vault.

    Sets both as environment variables for downstream modules. No-op when
    both are already set (dev fallback) or when ``KEY_VAULT_URL`` is missing.
    """
    have_hmac = bool(os.environ.get("CARD_STATE_HMAC_KEY"))
    have_pfx = bool(
        os.environ.get("OBO_CERT_PFX_B64") or os.environ.get("OBO_CERT_PFX_PATH")
    )
    if have_hmac and have_pfx:
        logger.info("Key Vault bootstrap skipped: secrets already present in env")
        return

    vault_url = os.environ.get("KEY_VAULT_URL")
    if not vault_url:
        if _is_development():
            # Dev convenience: synth a random HMAC key so card state still
            # signs/verifies. NEVER do this in production — it would break
            # cross-replica card state and rotate on every restart.
            if not have_hmac:
                generated = secrets.token_urlsafe(32)
                os.environ["CARD_STATE_HMAC_KEY"] = generated
                logger.warning(
                    "ENVIRONMENT=development and no Key Vault — generated "
                    "ephemeral CARD_STATE_HMAC_KEY for this process only"
                )
            return
        raise RuntimeError(
            "KEY_VAULT_URL not set and not in development; cannot bootstrap secrets"
        )

    from azure.keyvault.secrets import SecretClient

    credential = _build_credential()
    client = SecretClient(vault_url=vault_url, credential=credential)

    if not have_hmac:
        secret_name = os.environ.get("HMAC_SECRET_NAME", "CARD-STATE-HMAC-KEY")
        os.environ["CARD_STATE_HMAC_KEY"] = client.get_secret(secret_name).value or ""
        logger.info("Loaded CARD_STATE_HMAC_KEY from Key Vault secret %s", secret_name)

    if not have_pfx:
        cert_secret_name = os.environ.get("OBO_CERT_SECRET_NAME", "OBO-SIGNING-CERT")
        os.environ["OBO_CERT_PFX_B64"] = (
            client.get_secret(cert_secret_name).value or ""
        )
        logger.info(
            "Loaded OBO_CERT_PFX_B64 from Key Vault secret %s", cert_secret_name
        )


async def _on_startup(app: web.Application) -> None:
    """aiohttp startup hook — load secrets and pre-warm the OBO cert."""
    _load_secrets_from_keyvault()
    # Pre-warm the OBO certificate so the first turn is not slowed by PFX
    # parsing. Skip silently if the cert is not configured (dev mode without
    # Key Vault — OBO calls will fail later but the bot still serves health).
    if os.environ.get("OBO_CERT_PFX_B64") or os.environ.get("OBO_CERT_PFX_PATH"):
        try:
            from teams_bot import obo

            obo._load_cert()  # noqa: SLF001 — module-internal cache primer
        except Exception:  # noqa: BLE001
            logger.exception("OBO certificate pre-warm failed (continuing)")
    app[_READY_FLAG_KEY] = True


async def _healthz(_request: web.Request) -> web.Response:
    """Always-200 liveness probe."""
    return web.json_response({"status": "ok"})


async def _readyz(request: web.Request) -> web.Response:
    """Readiness probe — 200 only after startup hook succeeded."""
    if request.app.get(_READY_FLAG_KEY):
        return web.json_response({"status": "ready"})
    return web.json_response({"status": "starting"}, status=503)


def _make_messages_handler() -> Any:
    """Build the ``POST /api/messages`` handler against the SDK adapter.

    Lazy-imports the SDK so the module is importable without it.
    """

    async def _handler(request: web.Request) -> web.StreamResponse:
        from teams_bot.app import build_app

        agent_app = request.app.setdefault("_agent_app", build_app())
        adapter = agent_app.adapter
        # The CloudAdapter exposes a ``process`` (or ``process_request``)
        # coroutine that consumes the aiohttp request and returns a Response.
        process = getattr(adapter, "process", None) or getattr(
            adapter, "process_request", None
        )
        if process is None:
            raise RuntimeError(
                "CloudAdapter has no process/process_request method "
                "(SDK API drift; see WI-01)"
            )
        return await process(request, agent_app)

    return _handler


def app_factory() -> web.Application:
    """Construct the aiohttp app with middleware, routes, and startup hook."""
    app = web.Application(middlewares=[jwt_authorization_middleware])
    app[_READY_FLAG_KEY] = False
    app.on_startup.append(_on_startup)
    app.router.add_get("/healthz", _healthz)
    app.router.add_get("/readyz", _readyz)
    app.router.add_post("/api/messages", _make_messages_handler())
    return app


def main() -> None:
    """Container entrypoint."""
    logging.basicConfig(level=logging.INFO)
    port = int(os.environ.get("PORT", "3978"))
    web.run_app(app_factory(), host="0.0.0.0", port=port)


if __name__ == "__main__":
    main()
