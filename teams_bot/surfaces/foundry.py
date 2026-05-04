"""Foundry surface: ARG projects → ``AgentsClient.list_agents``; Phase 3.1.

Walks Azure Resource Graph for Foundry-style projects (CognitiveServices
``accounts/projects`` and ML ``workspaces``), then per project enumerates
agents through :class:`azure.ai.projects.aio.AIProjectClient`. Per-project
errors are isolated so one bad project cannot sink the whole surface.
"""
from __future__ import annotations

import asyncio
import datetime as _dt
import logging
from typing import Any

import aiohttp

from teams_bot.fanout import RateLimited

logger = logging.getLogger(__name__)


_ARG_URL = (
    "https://management.azure.com/providers/Microsoft.ResourceGraph/"
    "resources?api-version=2022-10-01"
)
_ARG_QUERY = (
    "Resources | where type =~ 'microsoft.cognitiveservices/accounts/projects' "
    "or type =~ 'microsoft.machinelearningservices/workspaces' "
    "| project id, name, location, properties"
)


class StaticTokenCredential:
    """``AsyncTokenCredential`` that hands back a pre-acquired OBO token.

    The Foundry SDK insists on a credential object even when the caller has
    already done OBO upstream. Expiry is set far in the future; the fan-out
    runner's per-call 8 s timeout bounds any practical staleness.
    """

    def __init__(self, token: str) -> None:
        self._token = token

    async def get_token(self, *_scopes: str, **_kwargs: Any) -> Any:
        # Lazy import keeps the surface importable without azure-core at test time.
        from azure.core.credentials import AccessToken  # type: ignore

        expires_on = int(
            (_dt.datetime.now(tz=_dt.timezone.utc) + _dt.timedelta(hours=24)).timestamp()
        )
        return AccessToken(self._token, expires_on)

    async def close(self) -> None:
        return None

    async def __aenter__(self) -> "StaticTokenCredential":
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        return None


def _project_endpoint(project: dict) -> str:
    """Best-effort derive the Azure AI Project API endpoint for a project row."""
    props = project.get("properties") or {}
    endpoints = props.get("endpoints") or {}
    for k in ("Azure AI Project API", "AzureAIProjectAPI", "azureAIProjectAPI"):
        if k in endpoints and endpoints[k]:
            return endpoints[k]
    name = project.get("name") or ""
    return f"https://{name}.services.ai.azure.com/api/projects/{name}"


async def _arg_projects(session: aiohttp.ClientSession, arm_token: str) -> list[dict]:
    """Query ARG for Foundry-shaped projects/workspaces visible to the caller."""
    headers = {
        "Authorization": f"Bearer {arm_token}",
        "Content-Type": "application/json",
    }
    payload = {"query": _ARG_QUERY}
    async with session.post(_ARG_URL, json=payload, headers=headers, timeout=10) as r:
        if r.status == 429:
            raise RateLimited(retry_after=float(r.headers.get("Retry-After", 1.0)))
        r.raise_for_status()
        body = await r.json()
    return list(body.get("data") or [])


async def _list_one_project(project: dict, foundry_token: str) -> list[dict]:
    """List agents in a single project; isolate per-project failures."""
    # Lazy import so tests can stub azure.ai.projects.aio via sys.modules.
    from azure.ai.projects.aio import AIProjectClient  # type: ignore

    endpoint = _project_endpoint(project)
    rows: list[dict] = []
    cred = StaticTokenCredential(foundry_token)
    try:
        async with AIProjectClient(endpoint=endpoint, credential=cred) as client:
            async for agent in client.agents.list_agents():
                metadata = getattr(agent, "metadata", None) or {}
                rows.append({
                    "surface": "foundry",
                    "id": getattr(agent, "id", ""),
                    "name": getattr(agent, "name", "") or "",
                    "description": getattr(agent, "description", "") or "",
                    "owner": metadata.get("owner", "—") if isinstance(metadata, dict) else "—",
                    "model": getattr(agent, "model", "") or "",
                    "project": project.get("name", ""),
                    "deepLink": (
                        f"https://ai.azure.com/foundryAgents/{getattr(agent, 'id', '')}"
                        f"?wsid={project.get('id', '')}"
                    ),
                })
    except RateLimited:
        raise
    except Exception as e:  # noqa: BLE001 — per-project isolation
        logger.info("foundry: project %s skipped: %s", project.get("name"), e)
        return []
    return rows


def _matches_filters(row: dict, filters: dict) -> bool:
    cap = (filters or {}).get("capability")
    if not cap:
        return True
    needle = str(cap).lower()
    haystack = f"{row.get('name', '')} {row.get('description', '')}".lower()
    return needle in haystack


async def list_foundry_agents(
    arm_token: str, foundry_token: str, filters: dict
) -> list[dict]:
    """Enumerate Foundry agents across all projects the caller can read."""
    surface_filter = (filters or {}).get("surface")
    if surface_filter not in (None, "foundry", "any"):
        return []

    async with aiohttp.ClientSession() as session:
        projects = await _arg_projects(session, arm_token)

    if not projects:
        return []

    tasks = [_list_one_project(p, foundry_token) for p in projects]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    out: list[dict] = []
    for r in results:
        if isinstance(r, RateLimited):
            raise r
        if isinstance(r, Exception):
            logger.info("foundry: per-project task failed: %s", r)
            continue
        out.extend(r)

    return [row for row in out if _matches_filters(row, filters or {})]
