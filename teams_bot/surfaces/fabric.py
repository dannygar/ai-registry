"""Fabric surface: ``/v1/workspaces`` → ``DataAgent`` + ``OperationsAgent``; Phase 3.3.

Per the research example: walk all workspaces the caller has Viewer+ on,
then for each workspace iterate ``items?type=DataAgent`` and
``items?type=OperationsAgent``. Fabric's REST is RBAC-filtered server-side
so we only see what the user is entitled to. Pagination follows
``continuationUri``.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

import aiohttp

from teams_bot.fanout import RateLimited

logger = logging.getLogger(__name__)


_BASE = "https://api.fabric.microsoft.com/v1"
_AGENT_TYPES = ("DataAgent", "OperationsAgent")


async def _get_paginated(
    session: aiohttp.ClientSession, url: str
) -> list[dict]:
    """``GET`` ``url`` and follow ``continuationUri`` until the server stops."""
    rows: list[dict] = []
    next_url: Optional[str] = url
    while next_url:
        async with session.get(next_url, timeout=10) as r:
            if r.status == 429:
                raise RateLimited(retry_after=float(r.headers.get("Retry-After", 1.0)))
            r.raise_for_status()
            body = await r.json()
        rows.extend(body.get("value") or [])
        next_url = body.get("continuationUri")
    return rows


def _matches_filters(row: dict, filters: dict) -> bool:
    cap = (filters or {}).get("capability")
    if not cap:
        return True
    needle = str(cap).lower()
    haystack = f"{row.get('name', '')} {row.get('description', '')}".lower()
    return needle in haystack


async def list_fabric_agents(fabric_token: str, filters: dict) -> list[dict]:
    """Enumerate Fabric DataAgent and OperationsAgent items per-workspace."""
    surface_filter = (filters or {}).get("surface")
    if surface_filter not in (None, "fabric", "any"):
        return []

    headers = {
        "Authorization": f"Bearer {fabric_token}",
        "Accept": "application/json",
    }
    out: list[dict] = []

    async with aiohttp.ClientSession(headers=headers) as session:
        workspaces = await _get_paginated(session, f"{_BASE}/workspaces")
        if not workspaces:
            return []

        async def _items_in(ws: dict) -> list[dict]:
            wsid = ws["id"]
            wsname = ws.get("displayName") or ws.get("name") or ""
            local: list[dict] = []
            for t in _AGENT_TYPES:
                url = f"{_BASE}/workspaces/{wsid}/items?type={t}&include=DefaultIdentity"
                items = await _get_paginated(session, url)
                for it in items:
                    item_id = it["id"]
                    default_identity = it.get("defaultIdentity") or {}
                    local.append({
                        "surface": "fabric",
                        "id": item_id,
                        "name": it.get("displayName", "") or "",
                        "description": it.get("description") or "",
                        "type": t,
                        "owner": default_identity.get("userPrincipalName") or "—",
                        "workspace": wsname,
                        "deepLink": (
                            f"https://app.fabric.microsoft.com/groups/{wsid}/"
                            f"dataagents/{item_id}"
                        ),
                    })
            return local

        results = await asyncio.gather(
            *[_items_in(w) for w in workspaces], return_exceptions=True
        )

    for r in results:
        if isinstance(r, RateLimited):
            raise r
        if isinstance(r, Exception):
            logger.info("fabric: workspace task failed: %s", r)
            continue
        out.extend(r)

    return [row for row in out if _matches_filters(row, filters or {})]
