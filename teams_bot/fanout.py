"""Semaphored per-surface fan-out runner.

Caps concurrent in-flight requests per surface (see ``SURFACE_CAPS``) and
streams partial results to the UX layer via ``on_partial_cb``. Each surface
runner gets up to 3 attempts with 8 s per-call timeout, exponential back-off
on transient errors, and explicit ``Retry-After`` honoring on 429 responses.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
import uuid
from typing import Awaitable, Callable, Optional

from teams_bot import telemetry

logger = logging.getLogger(__name__)


# Per-surface concurrency caps. Tuned against latency budget in research doc;
# protects against per-tenant API throttles (Graph, ARM, Fabric, BAP).
SURFACE_CAPS: dict[str, int] = {
    "foundry":        8,
    "power_platform": 4,
    "fabric":         6,
    "teams":          2,
}


class RateLimited(Exception):
    """Raised when a surface returns 429; carries server-supplied back-off."""

    def __init__(self, retry_after: float) -> None:
        super().__init__(f"rate limited; retry_after={retry_after}s")
        self.retry_after = retry_after


PartialCb = Callable[..., Awaitable[None]]


async def _runner(
    name: str,
    list_fn: Callable[[], Awaitable[list]],
    sem: asyncio.Semaphore,
    on_partial: PartialCb,
) -> tuple[str, list, Optional[str]]:
    """Run ``list_fn`` under ``sem`` with up to 3 attempts and 8 s per-attempt timeout."""
    async with sem:
        last_err: Optional[str] = None
        last_exc: Optional[BaseException] = None
        for attempt in range(3):
            started = time.monotonic()
            try:
                items = await asyncio.wait_for(list_fn(), timeout=8.0)
                elapsed_ms = (time.monotonic() - started) * 1000.0
                telemetry.emit_event(
                    telemetry.EVT_SURFACE_LATENCY,
                    {"surface": name},
                    {"ms": elapsed_ms},
                )
                await on_partial(name, items, None, None)
                return name, items, None
            except RateLimited as e:
                last_err = f"rate_limited:{e.retry_after}"
                last_exc = e
                telemetry.emit_event(
                    telemetry.EVT_SURFACE_THROTTLED,
                    {"surface": name},
                    {"retry_after": float(e.retry_after)},
                )
                if attempt == 2:
                    break
                await asyncio.sleep(e.retry_after + random.uniform(0, 0.5))
            except (asyncio.TimeoutError, Exception) as e:  # noqa: BLE001
                last_err = str(e) or e.__class__.__name__
                last_exc = e
                if attempt == 2:
                    break
                await asyncio.sleep(2 ** attempt)
        # All attempts exhausted: assign a correlation_id, emit a structured
        # surface-error event, and propagate the id through the partial cb so
        # the UX layer can surface it (e.g. in the failed-surface payload).
        correlation_id = str(uuid.uuid4())
        error_class = type(last_exc).__name__ if last_exc is not None else "unknown"
        telemetry.emit_event(
            telemetry.EVT_SURFACE_ERROR,
            {
                "surface": name,
                "error_class": error_class,
                "correlation_id": correlation_id,
            },
        )
        await on_partial(name, [], last_err, correlation_id)
        return name, [], last_err


async def live_fanout(
    *,
    sso_token: str,
    filters: dict,
    only_surfaces: Optional[list[str]],
    on_partial_cb: Callable[[dict, list[str]], Awaitable[None]],
) -> tuple[list, list[str]]:
    """Fan out per-surface enumeration in parallel; stream partials; return merged result.

    The surface modules are imported lazily so this module remains importable
    while Phase 3 surface implementations are still being filled in.
    """
    # Lazy imports — surfaces may still be NotImplementedError stubs in Phase 2.
    from teams_bot import obo
    from teams_bot.surfaces import (
        list_copilot_studio_agents,
        list_fabric_agents,
        list_foundry_agents,
        list_teams_agents,
    )

    tokens = await obo.acquire_all(sso_token)
    sems = {k: asyncio.Semaphore(v) for k, v in SURFACE_CAPS.items()}
    progress: dict = {}
    failed: list[str] = []

    async def _emit(
        name: str,
        items: list,
        err: Optional[str],
        correlation_id: Optional[str] = None,
    ) -> None:
        entry: dict = {"count": len(items), "error": err, "items": items}
        if correlation_id is not None:
            entry["correlation_id"] = correlation_id
        progress[name] = entry
        if err:
            failed.append(name)
        await on_partial_cb(progress, failed)

    # DR-01: Copilot Studio takes the original SSO assertion as a third arg
    # because per-environment Dataverse OBO must be performed lazily inside
    # the surface (the ``{orgUrl}/.default`` scope is dynamic).
    list_fns: dict[str, Callable[[], Awaitable[list]]] = {
        "foundry":        lambda: list_foundry_agents(tokens["arm"], tokens["foundry"], filters),
        "power_platform": lambda: list_copilot_studio_agents(tokens["bap"], sso_token, filters),
        "fabric":         lambda: list_fabric_agents(tokens["fabric"], filters),
        "teams":          lambda: list_teams_agents(tokens["graph"], filters),
    }
    if only_surfaces:
        list_fns = {k: v for k, v in list_fns.items() if k in only_surfaces}

    await asyncio.gather(
        *[_runner(n, fn, sems[n], _emit) for n, fn in list_fns.items()]
    )
    merged = [it for surf in progress.values() for it in surf.get("items", [])]
    return merged, failed
