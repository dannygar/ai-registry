<!-- markdownlint-disable-file -->
# Task Research: Microsoft Teams Bot for Tenant-Wide AI Agent Discovery

A Microsoft Teams-based UI bot service that, on every user query, **lives-enumerates** the AI agents built and deployed inside the same Microsoft Entra tenant across **Azure AI Foundry, Microsoft Copilot Studio (Power Platform), Microsoft Fabric, and Microsoft Teams** (declarative + custom-engine agents). The bot accepts free-form natural language input and walks the user through guided clarifying questions to progressively narrow the search. **No server-side storage** is used: dialog state is round-tripped to the client inside HMAC-signed Adaptive Card payloads, and agent inventory is fetched on demand using parallel OBO + per-surface concurrency control with streaming partial results.

## Task Implementation Requests

* Build a Microsoft Teams bot that runs inside a Microsoft 365 / Entra tenant and uses Teams SSO.
* On every query, **live-enumerate** AI agents the calling user is entitled to see across:
  * **Foundry** — Azure AI Foundry / Foundry Agent Service agents (and Microsoft Agent Framework `agent.yaml` deployments, which materialize as Foundry agents).
  * **Power Platform** — Microsoft Copilot Studio agents (Dataverse `bots` per environment).
  * **Fabric** — `DataAgent` and `OperationsAgent` items per workspace.
  * **Teams** — declarative agents and custom-engine agents from the org Teams app catalog.
* Accept free-form input and use **guided clarifying questions** (≤ 2 hard cap) to narrow the search.
* Use **no persistent storage** — no Cosmos, no Redis, no disk. Dialog state lives in the Adaptive Card payload (HMAC-signed); MSAL token cache is in-memory only.
* Return a ranked, filterable list with deep links so users can open each discovered agent.

## Scope and Success Criteria

* Scope:
  * In scope: Teams bot UX, live tenant-wide agent enumeration across the four surfaces, guided-questioning flow, Teams SSO + per-surface OBO, streaming partial results, deployment to Azure Container Apps.
  * Out of scope: Building the AI agents themselves; cross-tenant discovery; non-Microsoft agent registries (Bedrock, Vertex, etc.); persistence of inventory or chat history; admin-tenant-wide enumeration paths that require Fabric/Power Platform Admin role.
* Assumptions:
  * Tenant uses Microsoft Entra ID and at least one of: Azure AI Foundry, Copilot Studio, Fabric, Microsoft 365 Copilot/Teams.
  * The bot's Entra app gets admin consent for delegated scopes only — no application-permission tokens are needed because the bot never enumerates outside the calling user's view.
  * Bot is deployed to Azure Container Apps consistent with this repository's conventions (Python + Bicep + user-assigned managed identity for Key Vault access).
* Success Criteria:
  * User can `@mention` the bot or DM it in Teams and ask "find me an agent that does X".
  * Bot asks at most 2 (hard cap 3) targeted clarifying questions before returning a result set.
  * First partial result is rendered in **< 1 s P50** via `messageUpdate`; full result set in **< 4 s P95**.
  * Result set covers Foundry + Copilot Studio + Fabric + Teams agents; each row carries name, description, owner (when available), surface, and a deep link.
  * Authorization is enforced by the upstream APIs themselves via OBO — the bot never sees data the user can't.
  * Zero persistent state; no GDPR/data-retention surface beyond what the upstream services already hold.
  * Solution follows the repo's Bicep + Container Apps + Entra ID patterns.

## Outline

1. Architecture pivot: live, stateless, no-storage fan-out (no inventory cache, no bot-state Cosmos).
2. Bot framework: Microsoft 365 Agents Toolkit + Agents SDK Python.
3. The four agent surfaces and their delegated listing APIs (Foundry, Power Platform, Fabric, Teams).
4. Stateless dialog state via HMAC-signed Adaptive Card payloads.
5. Parallel multi-resource OBO + semaphored surface fan-out + streaming partial results.
6. Guided clarifying-question UX with `Action.Execute` (and `Action.Submit` fallback).
7. Failure modes and selective per-surface retry.
8. Deployment topology on Azure Container Apps.
9. Considered alternatives and why they were rejected.

## Potential Next Research

* Pin latest stable `microsoft-agents-hosting-aiohttp` version on PyPI before scaffolding; confirm against installed SDK:
  - the Adaptive Card invoke decorator name (`@AGENT_APP.adaptive_card_invoke` vs. generic `@AGENT_APP.activity("invoke")` filtering on `name == "adaptiveCard/action"`),
  - the import path of `AdaptiveCardInvokeResponse` (`microsoft_agents.activity` vs. `microsoft_agents.hosting.core`),
  - the accessor for the Bot Framework `UserTokenClient` from the adapter (`adapter.user_token_client(context)` vs. `get_user_token_client(context)`),
  - the correct invoke response wire-`type` for `Action.Execute` returning an empty ack (`application/vnd.microsoft.activity.message` vs. `application/vnd.microsoft.card.adaptive`).
* Validate Teams `messageUpdate` activity **edit-rate limits** (1:1 vs. channel scope) — drives the streaming-update cadence.
* Measure real Foundry data-plane `list_agents` latency at 30-project scale to confirm the 8-concurrency Foundry semaphore cap.
* Confirm Fabric `200 req/min/user` is per-token or per-UPN (affects bursting on refine clicks).
* Verify availability of Graph `appDefinitions/declarativeCopilots` filter on `v1.0` (currently `beta`).
* Confirm exact Fabric Data Agent invocation URL (`/aiskills/{id}/...` vs. `/dataagents/{id}/...`) for deep-link generation.
* Decide HMAC signing-key rotation cadence — Key Vault reference vs. environment variable; consider dual-key overlap window for zero-downtime rotation.
* Decide single-tenant vs. multi-tenant Entra app for the Bot Service registration.
* Choose confidential-client credential type for OBO: certificate (UAMI-fronted Key Vault — current default) vs. federated `client_assertion_func`. Repo posture forbids long-lived secrets.
* **SSO continuation:** decide whether to add a silent-resume path so the user's first unauthenticated query is auto-replayed after sign-in (vs. the current "sign in, then re-send" UX). Two options to evaluate: in-process pending-query map keyed by `(channelId, userId)` (single-replica only), or a signed `resume_state` round-tripped through the OAuthCard `state` parameter (works across replicas).
* **Foundry data-plane-only users:** decide whether to add a fallback discovery path for users with `Azure AI User` but no ARM `Reader` on the host account (e.g., Graph `roleAssignmentScheduleInstances` walk, or a curated bootstrap list of known Foundry endpoints). The current ARG-anchored path will silently skip them.
* Validate the user-scoped BAP environments endpoint (`/providers/Microsoft.BusinessAppPlatform/environments`) returns the same `properties.linkedEnvironmentMetadata.instanceUrl` shape as `/scopes/admin/environments` so the per-env Dataverse call works unchanged.
* Whether the per-surface listing functions should be exposed as MCP tools (reusing the FastMCP pattern in this repo) or kept as direct internal HTTP/SDK calls. MCP packaging would let other tools/agents reuse the discovery surface.
* Define App Insights custom events for clarifier drop-off, per-surface latency, 429 hits, and `verify_state` failures.

## Research Executed

### File Analysis

* `.github/copilot-instructions.md` — Python 3.12, Azure Container Apps, FastMCP MCP servers, Entra ID auth, Bicep IaC. (Cosmos DB Serverless mentioned for other services but **not used by this bot** in the no-storage design.)
* `.github/skills/webapp-deployment/SKILL.md` — ACA + ACR + managed identity + `azd`/Docker deployment pattern.
* `.github/skills/troubleshooting-authentication/SKILL.md` — JWT validation accepting both `<clientId>` and `api://<clientId>` audiences; `ChainedTokenCredential(AzureCliCredential, AzureDeveloperCliCredential)` in dev, `ManagedIdentityCredential` in prod (explicitly NOT `DefaultAzureCredential`). The bot reuses this pattern only to fetch the HMAC signing key from Key Vault, not for any data-plane call.

### Code Search Results

* `mcp-server/auth.py` referenced in `copilot-instructions.md` was NOT found in the workspace at research time — flagged as a follow-up.

### External Research

* Microsoft Learn — M365 Agents SDK Python quickstart and ATK CLI: https://learn.microsoft.com/en-us/microsoft-365/agents-sdk/quickstart-python
* Microsoft Learn — Deploy Agents SDK to Azure Bot Service: https://learn.microsoft.com/en-us/microsoft-365/agents-sdk/deploy-azure-bot-service-manually
* Microsoft Learn — Adaptive Cards Universal Actions (`Action.Execute` + `adaptiveCard/action` invoke): https://learn.microsoft.com/microsoftteams/platform/task-modules-and-cards/cards/universal-actions-for-adaptive-cards
* Microsoft Learn — Bot streaming / message edits (`messageUpdate`): https://learn.microsoft.com/microsoftteams/platform/bots/how-to/update-and-delete-bot-messages
* Microsoft Graph — `/appCatalogs/teamsApps` with `$expand=appDefinitions($expand=bot,declarativeCopilots)`.
* Azure Resource Graph KQL for `microsoft.cognitiveservices/accounts/projects` and `microsoft.botservice/botservices`.
* Azure AI Agents Python SDK (`azure-ai-projects`, `azure-ai-agents`) — `AgentsClient.list_agents` data-plane call.
* Power Platform BAP API — user-scoped environment listing `https://api.bap.microsoft.com/providers/Microsoft.BusinessAppPlatform/environments?api-version=2020-10-01` (NOT the `/scopes/admin/environments` admin variant — admin scope returns environments outside the user's view and changes the trust contract); then per-env Dataverse `/api/data/v9.2/bots`.
* Microsoft Fabric REST — `GET /v1/workspaces`, `GET /v1/workspaces/{id}/items?type=DataAgent` (delegated, RBAC-filtered server-side), `GET /v1/workspaces/{id}/items/{itemId}/permissions`.
* Adaptive Cards 1.5 schema — https://adaptivecards.io/explorer/.

### Project Conventions

* Python 3.12, `uv` for environment management.
* FastMCP / aiohttp services behind Azure Container Apps, container images in ACR, deployed via `azd` + Bicep.
* User-assigned managed identity for Azure-side auth (Key Vault, ACR pulls); `ChainedTokenCredential` for local development.
* Logging via `logging.basicConfig(level=logging.INFO)`.

### Subagent Research Documents

* `.copilot-tracking/research/subagents/2026-05-04/01-teams-bot-framework-research.md`
* `.copilot-tracking/research/subagents/2026-05-04/02-tenant-agent-inventory-research.md`
* `.copilot-tracking/research/subagents/2026-05-04/03-teams-sso-obo-auth-research.md`
* `.copilot-tracking/research/subagents/2026-05-04/04-guided-question-ux-research.md`
* `.copilot-tracking/research/subagents/2026-05-04/05-fabric-agents-inventory-research.md`
* `.copilot-tracking/research/subagents/2026-05-04/06-live-no-storage-architecture-research.md`

## Key Discoveries

### Project Structure

The repo already operates a Python + Container Apps + Entra ID stack with managed-identity-fronted Key Vault. The new Teams bot fits as a single new Container App with **no companion ingestion worker and no new Cosmos containers** — a cleaner footprint than the earlier cached design. The only new infrastructure beyond ACA itself is an Azure Bot resource, an Entra app exposing `access_as_user`, and a Key Vault secret holding the HMAC signing key for card state.

### Implementation Patterns

* **Bot Framework SDK v4 is in maintenance mode.** Microsoft has consolidated Teams bot work onto the **Microsoft 365 Agents SDK** (`microsoft-agents-hosting-*`) and renamed Teams Toolkit to **Microsoft 365 Agents Toolkit (ATK)**. Use `microsoft-agents-hosting-aiohttp` for Python.
* **Dialog state lives in the Adaptive Card payload, not on the server.** Each card carries an HMAC-signed `_state` blob (`filters`, `asked`, `failedSurfaces`, `ts`, `session_id`). On every submit/invoke, the bot verifies the HMAC, applies an **allow-list of permitted filter keys**, and treats the verified blob as authoritative prior state. This eliminates Cosmos / Redis / `MemoryStorage` for dialog state and gives every turn a pure-function shape: `f(sso_token, user_text, prior_card_state) → next_card`. **By-design consequences worth calling out explicitly:**
  - **Stale-card isolation** is the 15-minute HMAC `MAX_AGE_SEC` window — there is no server-side active-session compare. A user clicking an old card within the TTL gets the (stale) state from that card; outside the TTL the action is rejected as expired.
  - **Free-form text starts a new search.** A `message` activity without an `_state` payload deliberately resets the dialog — the user typing a new question is the explicit "start over" signal. To preserve in-flight slot answers across a free-form rephrase, the user must click an action on the current card instead.
* **Adaptive Card actions are invoke activities, not messages.** `Action.Execute` is delivered as `invoke` with `name == "adaptiveCard/action"` and payload at `activity.value.action.data`. Use `Action.Execute` with an `Action.Submit` `fallback` so older clients still work; route both into a single turn handler.
* **No tenant-wide aggregator API exists for any surface.** Every surface is "list containers → list per container" — but **all four surfaces are RBAC-filtered server-side when called via delegated/OBO tokens**, so the bot never has to apply its own per-user filter:
  * **Foundry**: ARG returns only projects the user can read (`Reader`-equivalent on the parent account). `AgentsClient.list_agents` then returns agents the user can see (`Azure AI User`). **Accepted limitation:** users granted only data-plane `Azure AI User` (no ARM `Reader` on the host account) are invisible to ARG-anchored discovery; for tenants where this matters, layer in a fallback that walks Graph `roleAssignmentScheduleInstances` filtered to AI-resource principals, or stamp known project endpoints into a dev-time bootstrap list. Tracked under `Potential Next Research`.
  * **Copilot Studio**: BAP `/providers/Microsoft.BusinessAppPlatform/environments` (user-scoped) honors the user's PP roles; per-env Dataverse `/api/data/v9.2/bots` honors Dataverse role privileges (`prvReadbot`).
  * **Fabric**: `GET /v1/workspaces` returns workspaces the user has Viewer+ on; `GET /v1/workspaces/{id}/items?type=DataAgent` returns only items the user can see.
  * **Teams**: Graph `/me/teamwork/installedApps` is inherently per-user; combined with the org `appCatalogs/teamsApps` listing it gives the apps actually visible to the user.
  This is the central simplification vs. the earlier design — it eliminates the per-surface entitlement resolver, the candidate cache, and the entire ingestion worker.
* **Multi-resource OBO is parallelizable.** Entra issues one access token per resource; MSAL `ConfidentialClientApplication.acquire_token_on_behalf_of` is thread-safe. Acquire all five resource tokens (ARM, Graph, Foundry, BAP, Fabric) **in parallel** at the top of every turn; subsequent calls within the request reuse the in-process MSAL cache.
* **Streaming partial results via `messageUpdate` is essential.** Live fan-out is ~234 HTTP calls in a mid-size tenant; total latency P95 ~ 4 s. Send a `typing` activity, then a placeholder `messageUpdate` card, then update that same message id as each surface completes. Users see "Foundry: 12 ✓ · Power Platform: 4 ✓ · Fabric: searching… · Teams: 7 ✓" within ~400 ms.
* **Foundry agents do not return an `owner` field** — owner must be stamped into `agent.metadata` at deploy time or correlated via Activity Log. The bot displays "—" for owner when missing.
* **`AISkill` is no longer a Fabric item type.** Legacy AI Skills were converted to `DataAgent` in 2025; the bot enumerates `DataAgent` and `OperationsAgent` only.
* **Hard cap on clarifying questions matters.** ≥ 3 questions tank engagement; always offer "I don't know — show all" and "Skip — search now".

### Latency Budget (mid-size tenant: ~50 subs / ~30 Foundry projects / ~20 PP envs / ~100 Fabric workspaces)

| Phase | P50 | P95 | Notes |
|---|---|---|---|
| MSAL OBO ×5 resources (parallel) | 180 ms | 450 ms | Cached for the rest of the request |
| Surface fan-out (semaphored) | 1.2 s | 3.5 s | Bounded by slowest surface (Foundry per-project) |
| First partial paint (`messageUpdate`) | 350 ms | 900 ms | Triggered by **any** surface returning |
| LLM clarifier (when needed) | 600 ms | 1.5 s | Pure function call; no chat history |
| HMAC sign + final card render | 5 ms | 15 ms | |
| **End-to-end** | **1.6 s** | **4.0 s** | First-paint < 1 s |

### Per-Surface Cost & Authorization Model

| Surface | Listing API (delegated) | Token audience | RBAC-filtered server-side? | Round-trips (mid-size tenant) | Concurrency cap |
|---|---|---|---|---|---|
| **Foundry** | ARM `Resources` (ARG) → per-project `AgentsClient.list_agents` | `https://management.azure.com/.default` + `https://ai.azure.com/.default` | Yes | ~111 | 8 |
| **Copilot Studio (Power Platform)** | BAP `/providers/Microsoft.BusinessAppPlatform/environments` (user-scoped) → per-env Dataverse `/api/data/v9.2/bots` | `https://api.bap.microsoft.com/.default` + per-env `{orgUrl}/.default` | Yes (Dataverse `prvReadbot`) | ~21 | 4 |
| **Fabric** | `/v1/workspaces` → per-workspace `/v1/workspaces/{id}/items?type=DataAgent` (also `OperationsAgent`) | `https://api.fabric.microsoft.com/.default` | Yes (workspace role) | ~101 | 6 |
| **Teams** | Graph `/appCatalogs/teamsApps?$filter=distributionMethod eq 'organization'&$expand=appDefinitions($expand=bot,declarativeCopilots)` ∩ Graph `/me/teamwork/installedApps` | `https://graph.microsoft.com/.default` | Yes (combined) | 2 | 2 |
| **Total** | | | | **~235** | |

### Complete Examples

#### `requirements.txt`

> Versions are intentionally **unpinned floors** here pending implementation-time validation (see `Potential Next Research`). The Agents SDK Python is pre-1.0 and minor releases have shifted import paths; pin exact tested versions in the actual `requirements.txt` once a working scaffold is in.

```text
microsoft-agents-hosting-aiohttp     # confirm latest on PyPI; pre-1.0
agent-framework-azure-ai             # confirm beta tag matches Foundry agent runtime
azure-identity>=1.19.0
azure-ai-projects                    # confirm major version against Foundry SDK rev
azure-ai-agents                      # ditto
azure-mgmt-resourcegraph>=8.0.0
azure-keyvault-certificates>=4.8.0
azure-keyvault-secrets>=4.8.0
cryptography>=43.0.0
msal>=1.31.0
msgraph-sdk>=1.0.0
aiohttp>=3.10.0
```

#### `app.py` — Agents SDK handler with HMAC-stateless dialog

> **SDK API caveat.** The Microsoft 365 Agents SDK Python is still pre-1.0; decorator names and response model import paths have shifted between releases. Validate the following against the **installed package version** before treating as runnable:
> - The Adaptive Card invoke handler — registered here as a generic `@AGENT_APP.activity("invoke")` filtering on `activity.name == "adaptiveCard/action"` (the underlying activity contract is stable; the convenience decorator alias varies by version).
> - The Teams SSO token-exchange handler — same pattern, filter `activity.name == "signin/tokenExchange"`.
> - The `AdaptiveCardInvokeResponse` model — historically located in `microsoft_agents.activity`, sometimes re-exported by `microsoft_agents.hosting.core`. Import from whichever the installed version exposes; the JSON wire shape (`statusCode` + `type` + `value`) is stable.
>
> The `_run_turn` function below is pure SDK-agnostic logic; the handler/decorator surface around it is the only thing that needs version-specific tweaks.

```python
# app.py
import os, uuid
from microsoft_agents.hosting.core import (
    AgentApplication, TurnState, TurnContext, MemoryStorage,
)
# AdaptiveCardInvokeResponse: import path is version-dependent — try `.activity` first.
try:
    from microsoft_agents.activity import AdaptiveCardInvokeResponse
except ImportError:  # older builds re-exported it from hosting.core
    from microsoft_agents.hosting.core import AdaptiveCardInvokeResponse
from microsoft_agents.hosting.aiohttp import CloudAdapter
from azure.identity.aio import (
    ChainedTokenCredential, ManagedIdentityCredential,
    AzureCliCredential, AzureDeveloperCliCredential,
)

from clarifier   import run_clarifier
from fanout      import live_fanout
from cards       import build_question_card, build_progress_card, build_results_card
from card_state  import sign_state, verify_state, SecurityError
from sso         import get_sso_token, exchange_sso_token, request_sso_consent_activity  # see sso.py

def _credential():
    if os.getenv("ENVIRONMENT", "").lower() == "development":
        return ChainedTokenCredential(AzureCliCredential(), AzureDeveloperCliCredential())
    return ManagedIdentityCredential(client_id=os.environ["UAMI_CLIENT_ID"])

# MemoryStorage is a stub: we never read TurnState across turns; all dialog state is in cards.
AGENT_APP = AgentApplication[TurnState](storage=MemoryStorage(), adapter=CloudAdapter())
MAX_QUESTIONS = 2

async def _run_turn(context: TurnContext, *, user_text: str, submit: dict):
    # 0) Resolve the user's SSO token first. If absent, send an OAuthCard and bail.
    #    See "SSO continuation semantics" below — in this no-storage design, an
    #    unauthenticated first turn is NOT auto-resumed; the user must re-send
    #    their query after sign-in completes. The OAuthCard text spells this out.
    sso_token = await get_sso_token(context)
    if not sso_token:
        return await context.send_activity(request_sso_consent_activity())

    # 1) Recover prior dialog state from the card (HMAC-verified) or start fresh.
    prior = {"filters": {}, "asked": [], "failedSurfaces": [], "session_id": str(uuid.uuid4())}
    if signed := submit.get("_state"):
        try:
            prior = verify_state(signed)
        except SecurityError:
            pass  # treat as fresh; no oracle leak

    # 2) Merge the just-clicked card answer.
    if submit.get("verb") == "answerSlot":
        slot = submit.get("slot")
        if slot:
            prior["filters"][slot] = submit.get(slot, "any")
            if slot not in prior["asked"]:
                prior["asked"].append(slot)
    force_search = submit.get("verb") in ("searchNow", "retrySurface")

    # 3) Clarifier is a pure function of (user_text, prior_state).
    decision = await run_clarifier(user_text=user_text, prior=prior)
    for k, v in (decision.get("filters") or {}).items():
        prior["filters"].setdefault(k, v)

    # 4) Decide ask vs. search.
    can_ask = (not force_search
               and decision["action"] == "ask"
               and len(prior["asked"]) < MAX_QUESTIONS
               and (decision.get("ask") or {}).get("slot") not in prior["asked"])

    if can_ask:
        return await context.send_activity(build_question_card(
            decision["ask"], filters=prior["filters"], state=sign_state(prior),
        ))

    # 5) Live fan-out with streaming partial updates.
    placeholder = await context.send_activity(build_progress_card({}, state=sign_state(prior)))

    async def on_partial(progress: dict, failed: list[str]):
        prior["failedSurfaces"] = failed
        upd = build_progress_card(progress, state=sign_state(prior), message_id=placeholder.id)
        await context.update_activity(upd)

    results, failed = await live_fanout(
        sso_token=sso_token,
        filters=prior["filters"],
        only_surfaces=[submit["surface"]] if submit.get("verb") == "retrySurface" else None,
        on_partial=on_partial,  # matches `live_fanout(..., on_partial=...)` signature
    )
    prior["failedSurfaces"] = failed
    await context.send_activity(build_results_card(results, prior["filters"], failed,
                                                   state=sign_state(prior)))

@AGENT_APP.activity("message")
async def on_message(context: TurnContext, state: TurnState):
    submit = context.activity.value or {}  # legacy Action.Submit lands here
    await _run_turn(context, user_text=context.activity.text or "", submit=submit)

# Universal-actions invoke (`Action.Execute`) and SSO token-exchange both arrive
# as `invoke` activities; route by activity.name. This pattern works across the
# Agents SDK pre-1.0 versions where decorator aliases (e.g. `adaptive_card_invoke`,
# `on_token_response`) have moved or been renamed.
@AGENT_APP.activity("invoke")
async def on_invoke(context: TurnContext, state: TurnState):
    name = context.activity.name
    if name == "adaptiveCard/action":
        inv  = context.activity.value or {}
        data = (inv.get("action") or {}).get("data") or {}
        await _run_turn(context, user_text="", submit=data)
        # Empty 200 invoke response — the bot already sent the next card via send_activity.
        return AdaptiveCardInvokeResponse(
            status_code=200,
            type="application/vnd.microsoft.activity.message",
            value={},
        )
    if name == "signin/tokenExchange":
        # Manual-path only: actually exchange the assertion and cache it via the
        # UserTokenClient (sso.exchange_sso_token does the SDK call). When the
        # SDK `UserAuthorization` middleware is wired (recommended), this branch
        # is unreachable because the middleware swallows the invoke. Returning
        # 412 on failure causes Teams to fall back to the magic-code flow.
        token = await exchange_sso_token(context, context.activity.value or {})
        return {"status": 200 if token else 412}
    if name == "signin/verifyState":
        # Magic-code completion path. Same comment as above.
        return {"status": 200}
    return {"status": 501}
```

#### `sso.py` — Teams SSO token-exchange bootstrap

> **SSO continuation semantics (important UX consequence of no-storage).** When the bot replies with the OAuthCard, the original user message is **not preserved** anywhere — there is no server-side per-user pending-query store, by design. After `signin/tokenExchange` (or `signin/verifyState`) completes, the bot acks `200`/`412` and Teams considers the turn done; **the user must re-send their original question** to actually run the search. The consent activity's prompt text reflects this ("Sign in, then re-send your question"). Implementations that need silent resume should add one of:
> - a short-TTL **in-process** pending-query map keyed by `(channelId, userId)` populated when `_run_turn` first sees an unauthenticated message, drained from the `signin/tokenExchange` handler which then re-invokes `_run_turn` with the recovered text — acceptable on a single-replica ACA but breaks horizontal scale-out without a sticky session, OR
> - a signed `resume_state` payload round-tripped through the OAuthCard's `state` parameter (returned in the `signin/verifyState` invoke) — works across replicas but constrains the OAuthCard contract.
> Both are out of scope for the v1 design; tracked under `Potential Next Research`.
>
> **Recommended path: SDK-built-in `UserAuthorization`.** The Microsoft 365 Agents SDK Python ships an authorization middleware that wraps the entire Teams SSO contract — registering the OAuth Connection, sending the right `OAuthCard`/`tokenExchangeResource`, handling the `signin/tokenExchange` and `signin/verifyState` invokes, and caching the resulting JWT keyed by `(channelId, userId, connectionName)`. **Use this in production**; do not re-implement the protocol manually. The exact wiring (constructor name, decorator, accessor) is version-dependent — verify against the installed SDK release. Conceptually:
>
> ```python
> # app.py (sketch — verify against installed SDK)
> from microsoft_agents.hosting.core import AgentApplication, UserAuthorization
> AGENT_APP = AgentApplication[TurnState](
>     storage=MemoryStorage(),
>     adapter=CloudAdapter(),
>     authorization=UserAuthorization(connection_name=os.environ["AAD_CONNECTION_NAME"]),
> )
> # Inside _run_turn:
> sso_token = await AGENT_APP.user_authorization.get_token(context)  # returns None until exchange completes
> ```
>
> When the middleware is wired, the bot does not need to handle `signin/tokenExchange` itself, and the consent-card prompt is also emitted by the middleware on the first turn.
>
> **Why a JWT is required for OBO.** `acquire_token_on_behalf_of` needs a user assertion whose audience is the bot's own Entra app (`api://<BOT_APP_ID>`). Teams SSO returns exactly that — a Graph access token will **not** work as the OBO assertion. The Entra app must expose `access_as_user` and admin-consent the downstream resources (ARM, Foundry, Fabric, Graph, BAP).
>
> **Manual path (illustrative — version-pending).** If the installed SDK version doesn't yet expose `UserAuthorization`, the same protocol can be implemented by hand against the lower-level Bot Framework auth surface. The sketch below uses the BF v4 `UserTokenClient` shape (`turn_state[BotAdapter.USER_TOKEN_CLIENT_KEY]`) which the Agents SDK inherits; **every accessor and method name in this snippet must be re-validated against the installed package** before treating it as runnable. The `signin/tokenExchange` invoke must do an actual `exchange_token(...)` call and store the result; a bare `200` ack is **not** sufficient.

```python
# sso.py — manual fallback only; prefer the SDK UserAuthorization middleware above.
import os
from microsoft_agents.hosting.core import TurnContext, MessageFactory
# Bot Framework auth surfaces inherited by the Agents SDK; verify import paths
# against the installed package (e.g. `microsoft_agents.activity` for OAuthCard).
from botframework.connector.auth import UserTokenClient  # type: ignore
from botframework.schema import Activity, Attachment, OAuthCard, CardAction, ActionTypes  # type: ignore

AAD_CONNECTION_NAME = os.environ["AAD_CONNECTION_NAME"]
USER_TOKEN_CLIENT_KEY = "UserTokenClient"  # actual key name is SDK-version-dependent

async def get_sso_token(context: TurnContext) -> str | None:
    utc: UserTokenClient = context.turn_state.get(USER_TOKEN_CLIENT_KEY)
    if utc is None:
        return None
    resp = await utc.get_user_token(
        user_id=context.activity.from_property.id,
        connection_name=AAD_CONNECTION_NAME,
        channel_id=context.activity.channel_id,
        magic_code=None,
    )
    return resp.token if resp and getattr(resp, "token", None) else None

async def exchange_sso_token(context: TurnContext, token_exchange_request: dict) -> str | None:
    """Called from the `signin/tokenExchange` invoke handler."""
    utc: UserTokenClient = context.turn_state.get(USER_TOKEN_CLIENT_KEY)
    resp = await utc.exchange_token(
        user_id=context.activity.from_property.id,
        connection_name=AAD_CONNECTION_NAME,
        channel_id=context.activity.channel_id,
        exchange_request=token_exchange_request,
    )
    return resp.token if resp and getattr(resp, "token", None) else None

def request_sso_consent_activity() -> Activity:
    """Returns a full Activity (not a bare card) suitable for context.send_activity."""
    oauth_card = OAuthCard(
        text="Sign in to search agents on your behalf, then re-send your question.",
        connection_name=AAD_CONNECTION_NAME,
        buttons=[CardAction(type=ActionTypes.signin, title="Sign in", value=None)],
        token_exchange_resource={  # required for silent SSO; verify shape per SDK version
            "id": context_correlation_id(),
            "uri": f"api://{os.environ['BOT_APP_ID']}/access_as_user",
        },
    )
    return MessageFactory.attachment(Attachment(
        content_type="application/vnd.microsoft.card.oauth",
        content=oauth_card,
    ))

def context_correlation_id() -> str:
    import uuid; return str(uuid.uuid4())
```

> The `signin/tokenExchange` invoke handler in `app.py` (manual path) must call `await exchange_sso_token(context, context.activity.value)` and **persist the resulting token** into the `UserTokenClient` cache (or your own per-`(channelId, userId, connectionName)` cache) before returning `200`. Returning `412` instead of `200` when the exchange fails causes Teams to fall back to the magic-code flow — that is the documented contract and worth handling.

#### `card_state.py` — HMAC-signed dialog state

```python
# card_state.py
import hmac, hashlib, base64, json, os, time

SIGNING_KEY = os.environ["CARD_STATE_HMAC_KEY"].encode()  # loaded from Key Vault at startup
ALLOWED_FILTER_KEYS = {"surface", "capability", "owner_or_team", "data_domain", "language"}
MAX_AGE_SEC = 900  # 15 minutes

class SecurityError(Exception): ...

def sign_state(state: dict) -> dict:
    state = dict(state); state["ts"] = int(time.time())
    body = json.dumps(state, sort_keys=True, separators=(",", ":")).encode()
    sig  = hmac.new(SIGNING_KEY, body, hashlib.sha256).digest()
    return {"s": base64.urlsafe_b64encode(body).decode(),
            "h": base64.urlsafe_b64encode(sig).decode()}

def verify_state(payload: dict) -> dict:
    body = base64.urlsafe_b64decode(payload["s"])
    sig  = base64.urlsafe_b64decode(payload["h"])
    if not hmac.compare_digest(sig, hmac.new(SIGNING_KEY, body, hashlib.sha256).digest()):
        raise SecurityError("tampered card state")
    state = json.loads(body)
    if time.time() - state.get("ts", 0) > MAX_AGE_SEC:
        raise SecurityError("expired")
    bad = set((state.get("filters") or {})) - ALLOWED_FILTER_KEYS
    if bad:
        raise SecurityError(f"disallowed filter keys: {bad}")
    return state
```

#### `obo.py` — parallel multi-resource OBO

> The confidential client uses a **certificate loaded from Key Vault via the UAMI** (no long-lived secret on disk). At process start, `_load_cert()` pulls the PFX from Key Vault, splits it into PEM + thumbprint in memory, and feeds it to `ConfidentialClientApplication`. The `CERT_PEM_PATH` / `CERT_THUMBPRINT` env-var fallback is **dev-only** — `CERT_PEM_PATH` must point at a **PEM-encoded private key file** (not a PFX), and `CERT_THUMBPRINT` is the matching SHA-1 thumbprint hex string.

```python
# obo.py
import asyncio, os
from msal import ConfidentialClientApplication
from azure.identity import (  # sync — runs once at import time
    ChainedTokenCredential, ManagedIdentityCredential,
    AzureCliCredential, AzureDeveloperCliCredential,
)
from azure.keyvault.certificates import CertificateClient
from azure.keyvault.secrets import SecretClient
from cryptography.hazmat.primitives.serialization import (
    pkcs12, Encoding, PrivateFormat, NoEncryption,
)

def _credential_sync():
    if os.getenv("ENVIRONMENT", "").lower() == "development":
        return ChainedTokenCredential(AzureCliCredential(), AzureDeveloperCliCredential())
    return ManagedIdentityCredential(client_id=os.environ["UAMI_CLIENT_ID"])

def _load_cert() -> dict:
    """Returns MSAL `client_credential` dict: {thumbprint, private_key, public_certificate}."""
    if os.getenv("CERT_PEM_PATH"):  # dev-only stand-in
        return {
            "thumbprint": os.environ["CERT_THUMBPRINT"],
            "private_key": open(os.environ["CERT_PEM_PATH"]).read(),
        }
    cred = _credential_sync()
    vault = os.environ["KEY_VAULT_URL"]
    name  = os.environ["BOT_CERT_NAME"]
    cert_meta = CertificateClient(vault, cred).get_certificate(name)
    pfx_bytes = SecretClient(vault, cred).get_secret(name).value  # KV stores cert as base64 PFX in the secret
    import base64
    pfx = base64.b64decode(pfx_bytes)
    key, cert, _ = pkcs12.load_key_and_certificates(pfx, password=None)
    pem_key  = key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode()
    pem_cert = cert.public_bytes(Encoding.PEM).decode()
    return {
        "thumbprint": cert_meta.properties.x509_thumbprint.hex(),
        "private_key": pem_key,
        "public_certificate": pem_cert,  # required for SN+I when downstream APIs need it
    }

_cca = ConfidentialClientApplication(
    client_id=os.environ["BOT_APP_ID"],
    client_credential=_load_cert(),
    authority=f"https://login.microsoftonline.com/{os.environ['TENANT_ID']}",
)

RESOURCES = {
    "arm":      ["https://management.azure.com/.default"],
    "graph":    ["https://graph.microsoft.com/.default"],
    "foundry":  ["https://ai.azure.com/.default"],
    "bap":      ["https://api.bap.microsoft.com/.default"],
    "fabric":   ["https://api.fabric.microsoft.com/.default"],
}

class OboError(Exception): ...

async def acquire_all(user_assertion: str) -> dict[str, str]:
    loop = asyncio.get_running_loop()
    async def one(name, scopes):
        r = await loop.run_in_executor(
            None, lambda: _cca.acquire_token_on_behalf_of(user_assertion, scopes))
        if "access_token" not in r:
            raise OboError(f"{name}: {r.get('error_description')}")
        return name, r["access_token"]
    return dict(await asyncio.gather(*[one(n, s) for n, s in RESOURCES.items()]))
```

#### `fanout.py` — semaphored surface runner with 429 back-off and partial streaming

```python
# fanout.py
import asyncio, random
from typing import Callable, Awaitable
from obo import acquire_all
from surfaces import (
    list_foundry_agents, list_copilot_studio_agents,
    list_fabric_agents, list_teams_agents,
)

SURFACE_CAPS = {"foundry": 8, "power_platform": 4, "fabric": 6, "teams": 2}

class RateLimited(Exception):
    def __init__(self, retry_after: float): self.retry_after = retry_after

async def _runner(name: str, list_fn: Callable[[], Awaitable[list]],
                  sem: asyncio.Semaphore, on_partial):
    async with sem:
        for attempt in range(3):
            try:
                items = await asyncio.wait_for(list_fn(), timeout=8.0)
                await on_partial(name, items, None)
                return name, items, None
            except RateLimited as e:
                await asyncio.sleep(e.retry_after + random.uniform(0, 0.5))
            except (asyncio.TimeoutError, Exception) as e:
                if attempt == 2:
                    await on_partial(name, [], str(e))
                    return name, [], str(e)
                await asyncio.sleep(2 ** attempt)

async def live_fanout(*, sso_token: str, filters: dict,
                      only_surfaces: list[str] | None, on_partial):
    tokens = await acquire_all(sso_token)
    sems = {k: asyncio.Semaphore(v) for k, v in SURFACE_CAPS.items()}
    progress: dict = {}
    failed: list[str] = []

    async def _emit(name: str, items: list, err: str | None):
        progress[name] = {"count": len(items), "error": err, "items": items}
        if err: failed.append(name)
        await on_partial(progress, failed)

    list_fns = {
        "foundry":        lambda: list_foundry_agents(tokens["arm"], tokens["foundry"], filters),
        "power_platform": lambda: list_copilot_studio_agents(tokens["bap"], filters),
        "fabric":         lambda: list_fabric_agents(tokens["fabric"], filters),
        "teams":          lambda: list_teams_agents(tokens["graph"], filters),
    }
    if only_surfaces:
        list_fns = {k: v for k, v in list_fns.items() if k in only_surfaces}

    await asyncio.gather(*[_runner(n, fn, sems[n], _emit) for n, fn in list_fns.items()])
    merged = [it for surf in progress.values() for it in surf.get("items", [])]
    return merged, failed
```

#### `surfaces/fabric.py` — example surface (delegated, RBAC-filtered)

```python
# surfaces/fabric.py
import aiohttp

BASE = "https://api.fabric.microsoft.com/v1"
AGENT_TYPES = ("DataAgent", "OperationsAgent")

async def list_fabric_agents(token: str, filters: dict) -> list[dict]:
    headers = {"Authorization": f"Bearer {token}"}
    out: list[dict] = []
    async with aiohttp.ClientSession(headers=headers) as s:
        # Workspaces visible to the user
        wsids: list[tuple[str, str]] = []
        url = f"{BASE}/workspaces"
        while url:
            async with s.get(url, timeout=10) as r:
                r.raise_for_status(); body = await r.json()
            for ws in body.get("value", []):
                wsids.append((ws["id"], ws["displayName"]))
            url = body.get("continuationUri")
        # Items per workspace, parallelized inside the surface (bounded externally)
        async def items_in(wsid: str, wsname: str):
            for t in AGENT_TYPES:
                url = f"{BASE}/workspaces/{wsid}/items?type={t}&include=DefaultIdentity"
                while url:
                    async with s.get(url, timeout=10) as r:
                        r.raise_for_status(); body = await r.json()
                    for it in body.get("value", []):
                        out.append({
                            "surface":     "fabric",
                            "id":          it["id"],
                            "name":        it["displayName"],
                            "description": it.get("description") or "",
                            "type":        t,
                            "owner":       (it.get("defaultIdentity") or {}).get("userPrincipalName"),
                            "workspace":   wsname,
                            "deepLink":    f"https://app.fabric.microsoft.com/groups/{wsid}/dataagents/{it['id']}",
                        })
                    url = body.get("continuationUri")
        import asyncio
        await asyncio.gather(*[items_in(i, n) for i, n in wsids])
    return out
```

Sibling modules `surfaces/foundry.py`, `surfaces/copilot_studio.py`, and `surfaces/teams.py` follow the same shape (delegated token, paginated walk, normalized result row).

### API and Schema Documentation

| Surface | Discovery API (delegated) | Token audience | RBAC-filtered server-side? | GA/Preview |
|---|---|---|---|---|
| Foundry projects (host) | ARG `Microsoft.CognitiveServices/accounts/projects` (and `MachineLearningServices/workspaces`) | `management.azure.com/.default` | Yes (`Reader`) | GA |
| Foundry Agent Service agents | `AgentsClient.list_agents({projectEndpoint})` | `ai.azure.com/.default` | Yes (`Azure AI User`) | GA (Aug 2025) |
| Copilot Studio environments | BAP `/providers/Microsoft.BusinessAppPlatform/environments?api-version=2020-10-01` (user-scoped) | `api.bap.microsoft.com/.default` | Yes (PP role) | GA |
| Copilot Studio bots | Per-env Dataverse `/api/data/v9.2/bots` | `{orgUrl}/.default` | Yes (`prvReadbot`) | GA |
| Fabric workspaces | `GET /v1/workspaces` | `api.fabric.microsoft.com/.default` | Yes (Viewer+) | GA |
| Fabric agents | `GET /v1/workspaces/{id}/items?type=DataAgent` (also `OperationsAgent`) | same | Yes | GA |
| Fabric agent permissions | `GET /v1/workspaces/{id}/items/{itemId}/permissions` | same | Yes | Preview |
| M365 declarative + custom-engine agents | Graph `/appCatalogs/teamsApps?$filter=distributionMethod eq 'organization'&$expand=appDefinitions($expand=bot,declarativeCopilots)` | `graph.microsoft.com/.default` | Yes (combined with `/me/teamwork/installedApps`) | GA / `declarativeCopilots` expand: `beta` |
| Bot Service registrations | ARG `Microsoft.BotService/botServices` | `management.azure.com/.default` | Yes (`Reader`) | GA |

### Configuration Examples

#### Adaptive Card 1.5 — clarifying-question card with embedded HMAC state

```json
{
  "type": "AdaptiveCard",
  "version": "1.5",
  "body": [
    { "type": "TextBlock", "text": "Which platform should I focus on?", "wrap": true, "weight": "Bolder" },
    {
      "type": "Input.ChoiceSet", "id": "surface", "style": "expanded", "isRequired": true,
      "choices": [
        { "title": "Azure AI Foundry",          "value": "foundry" },
        { "title": "Microsoft Copilot Studio",  "value": "power_platform" },
        { "title": "Microsoft Fabric",          "value": "fabric" },
        { "title": "Microsoft Teams agents",    "value": "teams" },
        { "title": "I don't know — show all",   "value": "any" }
      ]
    }
  ],
  "actions": [
    {
      "type": "Action.Execute", "title": "Continue", "verb": "answerSlot",
      "data": { "verb": "answerSlot", "slot": "surface", "_state": "${state}" },
      "fallback": { "type": "Action.Submit", "title": "Continue",
                    "data": { "verb": "answerSlot", "slot": "surface", "_state": "${state}" } }
    },
    {
      "type": "Action.Execute", "title": "Skip — search now", "verb": "searchNow",
      "data": { "verb": "searchNow", "_state": "${state}" },
      "fallback": { "type": "Action.Submit", "title": "Skip — search now",
                    "data": { "verb": "searchNow", "_state": "${state}" } }
    }
  ]
}
```

#### Clarifier system prompt (Foundry agent instructions)

```text
You are the Agent Finder for an Entra tenant. You help users locate AI agents
across Foundry, Copilot Studio (Power Platform), Fabric, and Teams.

Slots to fill: surface, capability, owner_or_team, data_domain, language.

Rules:
- Extract every slot you can from the user's message.
- NEVER ask for a slot already inferred with confidence >= 0.7 or already in `asked`.
- Ask AT MOST one question per turn. Stop after 2 questions total.
- Always include "I don't know — show all" as an option.
- If >= 2 slots are filled OR the user said "search now" / "show all", emit action="search".
- After search returns < 4 results, emit action="present" — do not ask more questions.

Respond ONLY with JSON matching the provided schema.
```

#### Clarifier structured-output schema (excerpt)

```json
{
  "type": "object",
  "required": ["filters", "action"],
  "properties": {
    "filters": {
      "type": "object",
      "properties": {
        "surface":       { "type": ["string","null"], "enum": ["foundry","power_platform","fabric","teams","any",null] },
        "capability":    { "type": ["string","null"] },
        "owner_or_team": { "type": ["string","null"] },
        "data_domain":   { "type": ["string","null"] },
        "language":      { "type": ["string","null"] }
      }
    },
    "action": { "type": "string", "enum": ["ask","search","present"] },
    "ask": {
      "type": "object",
      "properties": {
        "slot":     { "type": "string" },
        "question": { "type": "string" },
        "choices":  { "type": "array", "items": { "type": "string" } }
      }
    }
  }
}
```

## Technical Scenarios

### Selected Approach: Live, stateless, no-storage Teams bot with parallel OBO + per-surface fan-out and HMAC-signed card state

**Description.** Scaffold a Python Teams bot with the Microsoft 365 Agents Toolkit (`atk new -c teams-agent -l python`), host it on the Microsoft 365 Agents SDK (`microsoft-agents-hosting-aiohttp`), and deploy it as a single Azure Container App. The bot has **no companion ingestion worker, no Cosmos containers, and no in-process cache for inventory**. On every turn the bot:

1. Verifies the HMAC-signed `_state` payload coming back in the Adaptive Card submission (or starts fresh if missing/invalid).
2. Runs the LLM clarifier (a Foundry agent with strict structured output) as a pure function of `(user_text, prior_state)`.
3. If a clarifying question is warranted (≤ 2 hard cap, allow-listed slots), renders a card with the new state HMAC-signed back in.
4. Otherwise acquires all five OBO tokens in parallel and runs the live fan-out: Foundry, Copilot Studio, Fabric, Teams. Each surface call uses the user's delegated token and is therefore RBAC-filtered server-side by the upstream service — **the bot never sees data the user can't**.
5. Streams partial results via `typing` + repeated `messageUpdate` against a placeholder card so the user sees progress within ~400 ms.
6. Renders a final results card (also HMAC-state-signed) with deep links and a per-surface "Retry just X" affordance for any surface that hit a 429 or timeout.

**Requirements.**

* One new Container App: `ca-agent-finder-bot`.
* New Entra app for the bot exposing `access_as_user`, with **delegated** API permissions only:
  * Microsoft Graph: `User.Read`, `AppCatalog.Read.All`, `TeamworkAppSettings.Read.All` (or `TeamsAppInstallation.ReadForUser`).
  * Azure Service Management: `user_impersonation`.
  * Azure AI: `user_impersonation` (audience `https://ai.azure.com/`).
  * Power Platform BAP: `https://api.bap.microsoft.com/.default`.
  * Microsoft Fabric: `Workspace.Read.All` (audience `https://api.fabric.microsoft.com/.default`).
  * Dataverse: dynamic per-org `{orgUrl}/.default` (token acquired at request time).
* New Azure Bot resource and OAuth Connection ("Azure Active Directory v2") pointing at the bot's Entra app (scope `User.Read access_as_user`).
* Key Vault secret `CARD_STATE_HMAC_KEY` (32 random bytes, base64-encoded), pulled at startup via the existing UAMI.
* Foundry-hosted clarifier agent with the structured-output schema.
* Confidential client credential: certificate (preferred) stored in Key Vault and referenced via UAMI, **not** a long-lived client secret.

**Preferred Approach Rationale.**

* Aligns with the repo's stack (Python 3.12, Container Apps, Entra ID, managed identity, Bicep) — minimal new infrastructure shape; **no new data store**.
* Microsoft 365 Agents SDK is the actively-recommended successor to Bot Framework v4 and the only Python path that supports ATK scaffolding, Agents Playground (tunnel-free debug), and Bicep-emitted ACA targets.
* Live fan-out with delegated/OBO calls is acceptable because every target API is RBAC-filtered server-side — there is no "candidate cache that needs a separate entitlement filter", which removes an entire class of data-leak bugs.
* Per-surface concurrency caps + 429 back-off + streaming `messageUpdate` keeps perceived latency low (<1 s first paint) without persistent caching.
* Stateless dialog state via HMAC-signed card payloads gives every turn a pure-function shape — there is no cache to invalidate, no per-user state to garbage-collect, no GDPR DSR pipeline to operate.
* Adaptive Cards 1.5 with `Action.Execute` (and `Action.Submit` fallback) plus explicit "I don't know — show all" / "Skip — search now" affordances directly address the documented anti-patterns.

**File tree changes:**

```text
ai-registry/
├── teams-bot/                          # NEW Container App (only new service)
│   ├── app.py                          # AgentApplication; message + invoke (adaptiveCard + signin)
│   ├── start_server.py                 # aiohttp + jwt_authorization_middleware (Teams SSO)
│   ├── sso.py                          # OAuthCard + get_user_token (Teams SSO bootstrap)
│   ├── clarifier.py                    # Foundry agent invocation, JSON-schema parsing (pure fn)
│   ├── obo.py                          # ConfidentialClientApplication + Key-Vault cert + parallel OBO acquire_all
│   ├── fanout.py                       # Semaphored runner, 429 back-off, partial streaming
│   ├── surfaces/
│   │   ├── foundry.py                  # ARG → list_agents (delegated)
│   │   ├── copilot_studio.py           # BAP → Dataverse bots (delegated)
│   │   ├── fabric.py                   # /v1/workspaces → /v1/workspaces/{id}/items (delegated)
│   │   └── teams.py                    # Graph appCatalogs/teamsApps + /me/teamwork/installedApps
│   ├── card_state.py                   # HMAC sign/verify + filter-key allow-list
│   ├── cards.py                        # Adaptive Card builders (question / progress / results)
│   ├── appPackage/                     # ATK-generated manifest, color/outline icons
│   ├── infra/                          # ATK-emitted Bicep merged with repo conventions
│   ├── Dockerfile
│   └── requirements.txt
├── infra/
│   └── teams-bot/main.bicep            # NEW — ACA + Bot Service + KV secret + UAMI binding
└── scripts/
    └── deploy-teams-bot.ps1            # NEW — mirrors existing deploy-mcp-server.ps1
```

**Architecture diagram (live, no storage):**

```mermaid
flowchart LR
    User[Teams User] -->|SSO + activity / card invoke| Teams[Teams Client]
    Teams --> Bot[ca-agent-finder-bot<br/>ATK + Agents SDK Python<br/>stateless]
    Bot -->|verify HMAC| Card[(Adaptive Card<br/>signed _state blob)]
    Card -.round-trip.-> Teams
    Bot -->|clarifier prompt + JSON schema| Foundry[Foundry agent<br/>clarifier]
    Bot -->|parallel OBO ×5| Entra[Microsoft Entra ID]
    Bot -.->|delegated| ARG[ARM / Resource Graph]
    Bot -.->|delegated| FoundryDP[Foundry Agents data plane]
    Bot -.->|delegated| BAP[Power Platform BAP]
    Bot -.->|delegated| Dataverse[Dataverse per env]
    Bot -.->|delegated| Fabric[Fabric REST<br/>/v1/workspaces]
    Bot -.->|delegated| Graph[Microsoft Graph]
    Bot -->|typing + messageUpdate| Teams
    KV[(Key Vault<br/>HMAC signing key)] -.UAMI startup pull.-> Bot
```

**Sequence diagram (single turn):**

```mermaid
sequenceDiagram
  autonumber
  participant U as User (Teams)
  participant B as Bot (stateless)
  participant M as MSAL (in-mem cache)
  participant F as Foundry (ARM + DP)
  participant D as Dataverse (per env)
  participant X as Fabric
  participant G as Graph
  U->>B: message OR card invoke (with prior _state)
  B->>B: verify_state(HMAC) → prior
  par OBO ×5 (parallel)
    B->>M: acquire_token_on_behalf_of(arm, graph, foundry, bap, fabric)
  end
  B-->>U: typing
  B-->>U: messageUpdate (placeholder progress card, id=msg1)
  par Surface fan-out (per-surface semaphores + 429 back-off)
    B->>F: list projects + agents
    B->>D: list bots in envs
    B->>X: list DataAgent + OperationsAgent
    B->>G: appCatalogs/teamsApps ∩ /me/teamwork/installedApps
  end
  F-->>B: partial
  B-->>U: messageUpdate(msg1, "Foundry: 12 ✓ ...")
  X--xB: 429 / timeout
  B-->>U: messageUpdate(msg1, partial + failedSurfaces=["fabric"])
  B->>B: sign_state({filters,asked,failedSurfaces})
  B-->>U: final results card with embedded HMAC-signed _state
```

**Dialog state machine (no persistent storage):**

```mermaid
stateDiagram-v2
    [*] --> VerifyState
    VerifyState: HMAC-verify _state from card<br/>(start fresh on failure)
    VerifyState --> Extract
    Extract: LLM clarifier (pure fn)
    Extract --> Decide
    Decide --> Ask: action=ask AND askedCount<2
    Decide --> Search: action=search OR askedCount>=2 OR force_search
    Ask --> SignAndRender: sign_state({filters,asked})
    SignAndRender --> [*]: card delivered
    Search --> Fanout: parallel OBO + semaphored surfaces
    Fanout --> Stream: typing + messageUpdate per partial
    Stream --> Present: sign_state({filters,asked,failedSurfaces})
    Present --> [*]: results card delivered
```

**Implementation Details.**

1. Scaffold with `atk new -c teams-agent -n agent-finder-bot -l python -i false`. Replace ATK's default handler with `app.py` above. Commit ATK-generated `appPackage/` and `m365agentstoolkit.yml`.
2. Diff ATK's emitted `infra/` Bicep against the repo's existing ACA Bicep and merge — keep ATK's Bot Service + Entra wiring; switch the Container App config to repo conventions (UAMI, ACR, Log Analytics).
3. Provision a Key Vault secret `CARD_STATE_HMAC_KEY` and grant the bot's UAMI `Key Vault Secrets User`. Load it at startup; rotate quarterly with a dual-key overlap (verify against either key for one rotation cycle).
4. Confidential-client OBO uses a **certificate** stored in Key Vault as a base64-encoded PFX (the canonical Key Vault "certificate" representation — Key Vault auto-populates the matching secret with the PFX bytes). At startup, `obo._load_cert()` pulls the PFX via UAMI, splits it into PEM private key + PEM public cert + thumbprint in memory, and feeds those to MSAL. Do not use a long-lived client secret. Do not store a separate `.pem` on disk in prod.
5. Bot Service OAuth Connection scopes: `User.Read access_as_user` only. Per-resource downstream tokens come from OBO inside the bot, not from the connection.
6. Per-surface concurrency caps: `foundry=8`, `power_platform=4`, `fabric=6`, `teams=2`. Per-surface call timeout: 8 s. Up to 2 retries on transient failure with exponential back-off; honor `Retry-After` on 429.
7. Streaming: send a `typing` activity, then a `messageUpdate` placeholder card; update that same `id` as each surface completes. Send the final results card as a separate message so the user keeps the progress trail.
8. The clarifier is a Foundry agent (not raw Azure OpenAI) so it is operable, evaluable, and traceable through Foundry's tooling (per the repo's existing `microsoft-foundry` skill).
9. **No `TurnState` reads across turns.** `MemoryStorage` is wired only because the Agents SDK requires a storage instance; the bot never relies on it surviving a turn.
10. Failure modes:
    * One surface 429/timeout → `failedSurfaces=["fabric"]` in card state; user sees a "Retry just Fabric" action that posts `verb=retrySurface, surface=fabric` and re-runs only that surface.
    * OBO failure on one resource → mark that surface disabled in the card; user re-consents.
    * `verify_state` fails → silently start fresh; never error to the user (avoids tampering oracle).
    * All surfaces fail → render error card with a correlation id (App Insights `operation_Id`).

#### Considered Alternatives

* **Cosmos-backed inventory cache + scheduled ingestion worker (the previous design).** Rejected — the cache adds operational burden (containers to manage, TTL tuning, GDPR retention surface) and forces a per-surface RBAC-filter resolver on read because the cache itself is over-privileged. The live-fan-out design eliminates both: every upstream API is RBAC-filtered server-side when called via OBO.
* **Cosmos-backed bot dialog state (`microsoft-agents-storage-cosmos`).** Rejected — unnecessary once dialog state is moved into the HMAC-signed card payload. Removes a Cosmos container and a UAMI grant from scope.
* **Bot Framework SDK v4 (Python) directly with Azure Bot Service.** Rejected — now in maintenance mode; superseded by the M365 Agents SDK.
* **Teams AI Library v2.** Rejected — TypeScript-only at v2; would force a polyglot service against the Python-only repo.
* **Microsoft Agent Framework alone as the Teams host.** Rejected — Agent Framework is an orchestration layer, not a Teams channel adapter.
* **Pure app-only (managed identity) inventory enumeration with server-side RBAC filter.** Rejected — every result row would need a separate per-user authorization check, duplicating logic the upstream APIs already implement and creating data-leak risk on bugs. Delegated/OBO calls give correct authorization for free.
* **Single `/me` RBAC predicate as the authorization layer.** Rejected — `/me` does not expand group-inherited Foundry data-plane assignments, says nothing about Dataverse per-bot ACLs, ignores Teams app setup policies, and doesn't see Fabric workspace roles. Live OBO per surface is the authoritative answer.
* **`WaterfallDialog` / `ChoicePrompt` only (no LLM clarifier).** Rejected as primary path — rigid order forces asking what could be inferred from free text. Kept as a graceful-degradation fallback when the clarifier agent is unhealthy.
* **Pure-LLM function-calling ("ask up to N then call `search_agents`").** Rejected as primary path — non-deterministic question count and weaker guardrails on filter enums. The hybrid (ActionPlanner-style with strict JSON schema and capped `asked` counter) gives most of the benefit deterministically.
* **Microsoft Graph `/copilot/agents` beta endpoints as primary discovery.** Rejected — not GA, inconsistently documented; falls back to `appCatalogs/teamsApps` in practice.
* **Server-side conversation state (`MemoryStorage` / `CosmosDBStorage`) with a session id key.** Rejected — adds a state surface (cross-replica consistency, TTL, GDPR) that is unnecessary once the card payload is HMAC-signed. The card already round-trips with the message; piggy-backing on it is free.
* **Tenant-wide admin enumeration paths (Graph admin/items, Fabric `/v1/admin/items`, BAP admin scope without OBO).** Rejected as primary — they require Fabric/Power Platform admin role and bypass user RBAC, reintroducing the data-leak class. They remain a candidate for a future "tenant admin overview" mode separate from the per-user discovery flow.
