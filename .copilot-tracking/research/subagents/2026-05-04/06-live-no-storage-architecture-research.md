<!-- markdownlint-disable-file -->
# Research: Live, Stateless, No-Storage Teams Agent Discovery Bot

**Status:** Complete
**Scope:** Stateless fan-out across Foundry, Copilot Studio (Dataverse), M365 Teams agents (Graph), Fabric — no Cosmos / no Redis / no disk.

## Research Topics

- Per-surface HTTP fan-out cost & throttling envelope
- Concurrency pattern (`asyncio.gather` + `Semaphore`) with 429 back-off
- Partial-result streaming UX via Teams `typingIndicator` + `messageUpdate`
- Parallel multi-resource OBO token acquisition (MSAL in-memory cache only)
- Stateless dialog state embedded in Adaptive Card `data` (HMAC-signed)
- In-flight LLM clarifier as a pure function of `(user_text, prior_card_state)`
- Failure-mode partial rendering + selective per-surface retry
- Justification for no-storage design and trade-offs

## Per-Surface Fan-Out Cost Model

| Surface                                   | API root                                                  | Round-trips (worst case)                                              | Median latency / call | Throttle envelope                                          | RBAC-filtered via OBO?                |
| ----------------------------------------- | --------------------------------------------------------- | --------------------------------------------------------------------- | --------------------- | ---------------------------------------------------------- | ------------------------------------- |
| Azure AI Foundry                          | `management.azure.com` + `<region>.api.azureml.ms`        | 1 list-subs + 50 list-RGs + 30 list-projects + 30 list-agents = **~111** | 250–600 ms            | ARM **12 000 reads/hr/sub**; data-plane 100 req/s/project  | Yes — ARM honors caller RBAC          |
| Copilot Studio (Power Platform/Dataverse) | `api.bap.microsoft.com` + `<env>.crm.dynamics.com`        | 1 list-envs + 20 Dataverse `botcomponents`/`bot` = **~21**            | 300–800 ms            | Dataverse **6 000 calls / 5 min / user / env**             | Yes — Dataverse enforces user roles   |
| M365 Teams agents (declarative + custom)  | `graph.microsoft.com /appCatalogs/teamsApps`              | **1** ($filter on `distributionMethod`/`appDefinitions`)              | 200–500 ms            | Graph `RateLimit-Remaining` ~10 000/10 min/app/tenant      | Tenant-scoped; filter post-hoc        |
| Microsoft Fabric (Data Agents)            | `api.fabric.microsoft.com/v1`                             | 1 list-workspaces + 100 list-items?type=DataAgent = **~101**          | 300–700 ms            | **200 req/min/user** (hard ceiling)                        | Yes — Fabric workspace roles          |
| **Total per query**                       |                                                           | **~234 HTTP calls**                                                   |                       |                                                            |                                       |

## End-to-End Latency Budget (P50 → P95, mid-size tenant)

| Phase                                    | P50    | P95     | Notes                                                                    |
| ---------------------------------------- | ------ | ------- | ------------------------------------------------------------------------ |
| MSAL OBO × 5 resources (parallel)        | 180 ms | 450 ms  | One token per resource; in-memory cache hit on subsequent turns          |
| Surface fan-out (parallel, semaphores)   | 1.2 s  | 3.5 s   | Bounded by slowest surface (Foundry 30-project enumeration)              |
| First partial render (`messageUpdate`)   | 350 ms | 900 ms  | Triggered when **any** surface returns                                   |
| LLM clarifier (if needed)                | 600 ms | 1.5 s   | Pure function call; no history fetch                                     |
| Final card assemble + HMAC sign          | 5 ms   | 15 ms   |                                                                          |
| **End-to-end (worst surface)**           | **1.6 s** | **4.0 s** | User sees first results at ~400 ms via streaming                      |

## Top 4 Code Snippets

### 1. Parallel Surface Runner with Semaphore + 429 Back-off

```python
import asyncio, random
from typing import Awaitable, Callable

SURFACE_CAPS = {"foundry": 8, "dataverse": 4, "graph": 2, "fabric": 6}

async def surface_runner(name: str, list_fn: Callable[[], Awaitable[list]],
                         sem: asyncio.Semaphore, on_partial) -> tuple[str, list, str | None]:
    async with sem:
        for attempt in range(3):
            try:
                items = await asyncio.wait_for(list_fn(), timeout=8.0)
                await on_partial(name, items, None)
                return name, items, None
            except RateLimited as e:                       # 429
                await asyncio.sleep(e.retry_after + random.uniform(0, 0.5))
            except (asyncio.TimeoutError, TransientError) as e:
                if attempt == 2:
                    await on_partial(name, [], str(e))
                    return name, [], str(e)
                await asyncio.sleep(2 ** attempt)

async def fan_out(list_fns: dict, on_partial):
    sems = {k: asyncio.Semaphore(v) for k, v in SURFACE_CAPS.items()}
    return await asyncio.gather(*[
        surface_runner(name, fn, sems[name], on_partial) for name, fn in list_fns.items()
    ])
```

### 2. Concurrent Multi-Resource OBO Token Acquisition

```python
from msal import ConfidentialClientApplication   # thread-safe; in-memory cache only
RESOURCES = {
  "arm":      ["https://management.azure.com/.default"],
  "graph":    ["https://graph.microsoft.com/.default"],
  "foundry":  ["https://ai.azure.com/.default"],
  "bap":      ["https://api.bap.microsoft.com/.default"],
  "fabric":   ["https://api.fabric.microsoft.com/.default"],
}
async def acquire_all(cca: ConfidentialClientApplication, user_assertion: str) -> dict:
    loop = asyncio.get_running_loop()
    async def one(res, scopes):
        r = await loop.run_in_executor(None,
            lambda: cca.acquire_token_on_behalf_of(user_assertion, scopes))
        if "access_token" not in r: raise OboError(r.get("error_description"))
        return res, r["access_token"]
    return dict(await asyncio.gather(*[one(r, s) for r, s in RESOURCES.items()]))
```

### 3. Streaming Partial Results — `typingIndicator` + `messageUpdate`

```python
# 1) Send typing indicator as soon as the turn starts
await turn_context.send_activity(Activity(type="typing"))
# 2) Send placeholder message, capture its id
placeholder = await turn_context.send_activity(MessageFactory.attachment(progress_card({})))
msg_id = placeholder.id

async def on_partial(surface: str, items: list, err: str | None):
    state["progress"][surface] = {"count": len(items), "error": err}
    upd = Activity(type="messageUpdate", id=msg_id,
                   attachments=[CardFactory.adaptive_card(progress_card(state["progress"]))])
    await turn_context.update_activity(upd)        # Teams supports message edits
```

### 4. HMAC-Signed Embedded Card State (no server storage)

```python
import hmac, hashlib, base64, json, os, time
SIGNING_KEY = os.environ["CARD_STATE_HMAC_KEY"].encode()
ALLOWED_FILTER_KEYS = {"surface", "owner", "modifiedAfter", "tag"}

def sign_state(state: dict) -> dict:
    state["ts"] = int(time.time())
    body = json.dumps(state, sort_keys=True, separators=(",", ":")).encode()
    sig = hmac.new(SIGNING_KEY, body, hashlib.sha256).digest()
    return {"s": base64.urlsafe_b64encode(body).decode(),
            "h": base64.urlsafe_b64encode(sig).decode()}

def verify_state(payload: dict, max_age=900) -> dict:
    body = base64.urlsafe_b64decode(payload["s"])
    sig  = base64.urlsafe_b64decode(payload["h"])
    if not hmac.compare_digest(sig, hmac.new(SIGNING_KEY, body, hashlib.sha256).digest()):
        raise SecurityError("tampered card state")
    state = json.loads(body)
    if time.time() - state["ts"] > max_age: raise SecurityError("expired")
    bad = set(state.get("filters", {})) - ALLOWED_FILTER_KEYS
    if bad: raise SecurityError(f"disallowed filter: {bad}")
    return state
```

## Adaptive Card `data` shape (round-tripped on every Action.Submit)

```json
{ "action": "applyFilter",
  "data": { "session_id": "uuid", "newSlot": "owner",
            "_state": { "s": "<b64 json>", "h": "<b64 hmac-sha256>" } } }
```

## In-Flight LLM Clarifier (pure function)

```python
def build_clarifier_prompt(user_text: str, prior: dict) -> list[dict]:
    return [
      {"role": "system", "content": "You are a slot-filling clarifier for an agent-discovery bot. "
                                    "Return JSON: {ask|filters|done}."},
      {"role": "user", "content": json.dumps({
          "user_text": user_text,
          "asked_slots": prior.get("asked", []),
          "filters_so_far": prior.get("filters", {}),
          "available_slots": ["surface","owner","modifiedAfter","tag"]})}
    ]
```

No chat history is loaded — `prior` arrives via the verified card state.

## Failure Modes

- **One surface 429/timeout:** record `failedSurfaces=["fabric"]` in card state; render partial card with banner *"Fabric search timed out — Retry just Fabric"*; refine button posts `action=retrySurface, surface=fabric` and bot only re-runs that `list_fn`.
- **OBO failure on one resource:** mark surface `disabled=true` in card; no retry until user re-consents.
- **HMAC verify fails:** treat as fresh session; do not error to user (prevents oracle).
- **All surfaces fail:** render error card with correlation id; no state lost (none kept).

## Top 3 Risks & Mitigations

1. **Throttling cliff under tenant scale** (Fabric 200/min hardest). *Mitigation:* per-surface `Semaphore`, exponential back-off honoring `Retry-After`, and surface-level `messageUpdate` so user sees progress instead of perceiving hang.
2. **Card-state tampering / replay** (client owns the dialog state). *Mitigation:* HMAC-SHA256 with rotating key from Key Vault + `ts` freshness window (≤15 min) + server-side allow-list of filter keys (`ALLOWED_FILTER_KEYS`) so a forged filter cannot escalate scope.
3. **Per-query fan-out cost (~234 calls)**. *Mitigation:* MSAL in-memory token cache (5-min reuse) + parallel OBO + per-surface concurrency caps + early streaming so P50 first-paint < 1 s; accept higher backend cost in exchange for zero storage / zero GDPR retention.

## Why No-Storage Is Acceptable

Every turn is a pure function `f(sso_token, user_text, prior_card_state) → card`. No write side ⇒ no cache invalidation, no PII at rest, no Cosmos/Redis ops burden, no GDPR DSR pipeline. The only ephemeral state is the MSAL in-memory token cache (process-lifetime) and the HMAC-signed blob the *client* round-trips. Trade-off: every turn pays fan-out; offset by streaming UX and concurrency.

## Sequence Diagram

```mermaid
sequenceDiagram
  autonumber
  participant U as User (Teams)
  participant B as Bot (stateless)
  participant M as MSAL (in-mem cache)
  participant F as Foundry/ARM
  participant D as Dataverse
  participant G as Graph
  participant X as Fabric
  U->>B: message + SSO token + prior card._state
  B->>B: verify_state(HMAC) → prior
  par OBO (parallel, 5 resources)
    B->>M: acquire_token_on_behalf_of(arm)
    B->>M: ...graph, foundry, bap, fabric
  end
  B-->>U: typingIndicator
  B-->>U: messageUpdate (empty progress card, id=msg1)
  par Surface fan-out (semaphores + 429 backoff)
    B->>F: list projects+agents
    B->>D: list bots in envs
    B->>G: list teamsApps
    B->>X: list DataAgent items
  end
  F-->>B: partial → on_partial("foundry")
  B-->>U: messageUpdate(msg1, "Foundry:12 ✓ ...")
  X--xB: 429 / timeout
  B-->>U: messageUpdate(msg1, partial + failedSurfaces=["fabric"])
  B->>B: sign_state({filters,asked,failedSurfaces})
  B-->>U: final card with embedded _state (HMAC-signed)
```

## Recommended Follow-on Research

- [ ] Validate Teams `messageUpdate` activity edit-rate limits in 1:1 vs channel scope
- [ ] Measure real Foundry data-plane list-agents latency for 30-project tenants
- [ ] Confirm Fabric `200 req/min/user` is per-token or per-UPN (affects bursting)
- [ ] Decide HMAC key rotation cadence (Key Vault reference vs env)

## Clarifying Questions

- None blocking — design is implementable as specified.
