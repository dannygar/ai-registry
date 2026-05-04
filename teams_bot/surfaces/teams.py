"""Teams surface: Graph ``appCatalogs/teamsApps`` ∩ ``/me/teamwork/installedApps``; Phase 3.4.

Two Graph calls, then an in-memory intersection on ``teamsApp.id``:

1. Org-catalog Teams apps with ``distributionMethod eq 'organization'``,
   expanding ``appDefinitions`` → ``bot`` and ``declarativeCopilots``.
   Falls back to ``/beta/`` when ``v1.0`` rejects the ``declarativeCopilots``
   ``$expand`` (research note).
2. The current user's installed apps. We only emit rows for apps that
   appear in BOTH sets — apps installed only at tenant scope are excluded.

For each surviving app, emit one row per declarative copilot and one row
per custom-engine bot in its first app definition.
"""
from __future__ import annotations

import logging
from typing import Optional

import aiohttp

from teams_bot.fanout import RateLimited

logger = logging.getLogger(__name__)


_GRAPH_V1 = "https://graph.microsoft.com/v1.0"
_GRAPH_BETA = "https://graph.microsoft.com/beta"

_CATALOG_QS = (
    "?$filter=distributionMethod eq 'organization'"
    "&$expand=appDefinitions($expand=bot,declarativeCopilots)"
)
_INSTALLED_PATH = "/me/teamwork/installedApps?$expand=teamsApp,teamsAppDefinition"


async def _get_json(
    session: aiohttp.ClientSession, url: str
) -> tuple[int, dict]:
    async with session.get(url, timeout=10) as r:
        if r.status == 429:
            raise RateLimited(retry_after=float(r.headers.get("Retry-After", 1.0)))
        body: dict = {}
        try:
            body = await r.json()
        except (aiohttp.ContentTypeError, ValueError):
            body = {}
        return r.status, body


async def _fetch_catalog(session: aiohttp.ClientSession) -> list[dict]:
    """Fetch org-catalog apps; fall back to beta when v1.0 rejects expand."""
    url = f"{_GRAPH_V1}/appCatalogs/teamsApps{_CATALOG_QS}"
    status, body = await _get_json(session, url)
    if status == 400:
        logger.info("teams: v1.0 rejected declarativeCopilots expand; falling back to beta")
        url = f"{_GRAPH_BETA}/appCatalogs/teamsApps{_CATALOG_QS}"
        status, body = await _get_json(session, url)
    if status >= 400:
        raise RuntimeError(f"appCatalogs/teamsApps returned {status}")
    return list(body.get("value") or [])


async def _fetch_installed(session: aiohttp.ClientSession) -> set[str]:
    url = f"{_GRAPH_V1}{_INSTALLED_PATH}"
    status, body = await _get_json(session, url)
    if status >= 400:
        raise RuntimeError(f"installedApps returned {status}")
    ids: set[str] = set()
    for inst in body.get("value") or []:
        teams_app = inst.get("teamsApp") or {}
        app_id = teams_app.get("id")
        if app_id:
            ids.add(app_id)
    return ids


def _first_definition(app: dict) -> dict:
    defs = app.get("appDefinitions") or []
    return defs[0] if defs else {}


def _normalize(app: dict, app_def: dict, kind: str) -> dict:
    publisher = app_def.get("publisher") or {}
    return {
        "surface": "teams",
        "id": app.get("id", ""),
        "name": app.get("displayName", "") or "",
        "description": (
            app_def.get("shortDescription")
            or app_def.get("description", "")
            or ""
        ),
        "owner": publisher.get("name", "—") if isinstance(publisher, dict) else "—",
        "kind": kind,
        "deepLink": f"https://teams.microsoft.com/_#/apps/{app.get('id', '')}",
    }


def _matches_filters(row: dict, filters: dict) -> bool:
    cap = (filters or {}).get("capability")
    if not cap:
        return True
    needle = str(cap).lower()
    haystack = f"{row.get('name', '')} {row.get('description', '')}".lower()
    return needle in haystack


async def list_teams_agents(graph_token: str, filters: dict) -> list[dict]:
    """Enumerate Teams declarative + custom-engine agents installed for caller."""
    surface_filter = (filters or {}).get("surface")
    if surface_filter not in (None, "teams", "any"):
        return []

    headers = {
        "Authorization": f"Bearer {graph_token}",
        "Accept": "application/json",
    }
    async with aiohttp.ClientSession(headers=headers) as session:
        catalog = await _fetch_catalog(session)
        if not catalog:
            return []
        installed_ids = await _fetch_installed(session)

    rows: list[dict] = []
    for app in catalog:
        if app.get("id") not in installed_ids:
            continue
        app_def = _first_definition(app)
        declarative = app_def.get("declarativeCopilots") or []
        bot: Optional[dict] = app_def.get("bot")
        for _ in declarative:
            rows.append(_normalize(app, app_def, "declarative"))
        if bot:
            rows.append(_normalize(app, app_def, "custom_engine"))

    return [row for row in rows if _matches_filters(row, filters or {})]
