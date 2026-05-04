"""Copilot Studio surface: BAP envs → Dataverse ``/bots``; Phase 3.2.

Two-leg enumeration:

1. List Power Platform environments via the **user-scoped** BAP endpoint
   (DD-04 — never the ``/scopes/admin/environments`` admin path).
2. For each env, do a *lazy* per-org Dataverse OBO (DR-01) and ``GET /bots``.

Per-environment Dataverse OBO is performed inline (not in
:func:`teams_bot.obo.acquire_all`) because the resource scope
``{orgUrl}/.default`` is dynamic and only known after BAP returns the env's
``instanceApiUrl``. Environments where the user lacks the Power Platform
role are skipped (logged, not raised) so a single denied env does not sink
the surface.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

import aiohttp

from teams_bot.fanout import RateLimited

logger = logging.getLogger(__name__)


# DD-04: USER-SCOPED endpoint, NOT /scopes/admin/environments.
_BAP_ENVS_URL = (
    "https://api.bap.microsoft.com/providers/Microsoft.BusinessAppPlatform/"
    "environments?api-version=2020-10-01"
)


async def _list_envs(session: aiohttp.ClientSession, bap_token: str) -> list[dict]:
    headers = {"Authorization": f"Bearer {bap_token}", "Accept": "application/json"}
    async with session.get(_BAP_ENVS_URL, headers=headers, timeout=10) as r:
        if r.status == 429:
            raise RateLimited(retry_after=float(r.headers.get("Retry-After", 1.0)))
        r.raise_for_status()
        body = await r.json()
    return list(body.get("value") or [])


def _instance_api_url(env: dict) -> Optional[str]:
    props = env.get("properties") or {}
    linked = props.get("linkedEnvironmentMetadata") or {}
    url = linked.get("instanceApiUrl")
    if not url:
        return None
    return url.rstrip("/")


async def _dataverse_obo(org_url: str, sso_assertion: str) -> Optional[str]:
    """Acquire a Dataverse OBO token for ``org_url`` lazily (DR-01).

    Runs the blocking MSAL call in the default executor. Returns ``None``
    when the user lacks the Power Platform role for this environment so the
    caller can skip without failing the whole surface.
    """
    from teams_bot import obo as obo_mod

    loop = asyncio.get_running_loop()
    cca = obo_mod._get_cca()  # noqa: SLF001 — intentional internal access
    scopes = [f"{org_url}/.default"]
    result = await loop.run_in_executor(
        None,
        lambda: cca.acquire_token_on_behalf_of(sso_assertion, scopes),
    )
    if "access_token" not in result:
        logger.info(
            "copilot_studio: skipping env %s, no Dataverse token: %s",
            org_url,
            result.get("error_description") or result.get("error"),
        )
        return None
    return result["access_token"]


async def _list_bots(
    session: aiohttp.ClientSession, org_url: str, token: str, env: dict
) -> list[dict]:
    """List Copilot Studio bots in one Dataverse environment."""
    url = (
        f"{org_url}/api/data/v9.2/bots"
        "?$select=botid,name,description,createdon,_ownerid_value"
    )
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    async with session.get(url, headers=headers, timeout=10) as r:
        if r.status == 429:
            raise RateLimited(retry_after=float(r.headers.get("Retry-After", 1.0)))
        r.raise_for_status()
        body = await r.json()

    env_name = env.get("name") or env.get("id", "")
    out: list[dict] = []
    for bot in body.get("value") or []:
        bot_id = bot.get("botid", "")
        out.append({
            "surface": "power_platform",
            "id": bot_id,
            "name": bot.get("name", "") or "",
            "description": bot.get("description") or "",
            "owner": bot.get("_ownerid_value") or "",
            "environment": env_name,
            "deepLink": (
                f"https://copilotstudio.microsoft.com/environments/"
                f"{env_name}/bots/{bot_id}/overview"
            ),
        })
    return out


def _matches_filters(row: dict, filters: dict) -> bool:
    cap = (filters or {}).get("capability")
    if not cap:
        return True
    needle = str(cap).lower()
    haystack = f"{row.get('name', '')} {row.get('description', '')}".lower()
    return needle in haystack


async def list_copilot_studio_agents(
    bap_token: str, sso_assertion: str, filters: dict
) -> list[dict]:
    """Enumerate Copilot Studio agents via Power Platform BAP + Dataverse.

    The ``sso_assertion`` is the original Teams SSO token — required because
    Dataverse OBO must be performed lazily per environment (DR-01). The
    fan-out dispatch passes it through alongside ``bap_token``.
    """
    surface_filter = (filters or {}).get("surface")
    if surface_filter not in (None, "power_platform", "any"):
        return []

    async with aiohttp.ClientSession() as session:
        envs = await _list_envs(session, bap_token)
        if not envs:
            return []

        async def _one(env: dict) -> list[dict]:
            org_url = _instance_api_url(env)
            if not org_url:
                return []
            dv_token = await _dataverse_obo(org_url, sso_assertion)
            if dv_token is None:
                return []
            try:
                return await _list_bots(session, org_url, dv_token, env)
            except RateLimited:
                raise
            except Exception as e:  # noqa: BLE001 — per-env isolation
                logger.info("copilot_studio: env %s failed: %s", env.get("name"), e)
                return []

        results = await asyncio.gather(*[_one(e) for e in envs], return_exceptions=True)

    out: list[dict] = []
    for r in results:
        if isinstance(r, RateLimited):
            raise r
        if isinstance(r, Exception):
            logger.info("copilot_studio: env task failed: %s", r)
            continue
        out.extend(r)

    return [row for row in out if _matches_filters(row, filters or {})]
