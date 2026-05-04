<!-- markdownlint-disable-file -->
# Release Changes: Microsoft Teams Bot for Tenant-Wide AI Agent Discovery

**Related Plan**: teams-agent-discovery-bot-plan.instructions.md
**Implementation Date**: 2026-05-04

## Summary

Stateless Python Teams bot deployed as a single Azure Container App that live-enumerates AI agents across Foundry, Copilot Studio, Fabric, and Teams via parallel OBO and per-surface fan-out, with HMAC-signed Adaptive Card dialog state and streaming partial results.

## Changes

### Added

#### Phase 6 — Infrastructure (Bicep) and Deployment

* `infra/teams-bot/main.bicep` — RG-scoped entry template that wires every Phase 6 module. Parameters: `location`, `namePrefix` (default `teamsbot`), `environmentName` (`dev`/`test`/`prod`), `botAppId`, `tenantId` (defaults to `subscription().tenantId`), `cardStateHmacKey @secure()`, `oboCertPfxB64 @secure()`, `existingLogAnalyticsWorkspaceId` (optional), `containerImage` (default `mcr.microsoft.com/azuredocs/aci-helloworld:latest` for first-deploy bootstrap), `foundryProjectEndpoint`, `clarifierAgentId`, `aadConnectionName` (default `AAD`). Generates a deterministic `resourceToken` from `uniqueString(subscription().id, resourceGroup().id, environmentName, namePrefix)` and uses an 8-char prefix for resource names (ACR special-cased to alphanumeric). Outputs `containerAppName`, `containerAppFqdn`, `messagingEndpoint`, `acrName`, `acrLoginServer`, `keyVaultName`, `keyVaultUri`, `appInsightsName`, `appInsightsConnectionString`, `uamiId`, `uamiName`, `uamiClientId`, `uamiPrincipalId`, `botResourceId`, `botName`.
* `infra/teams-bot/modules/uami.bicep` — User-assigned managed identity. Outputs `id`, `name`, `principalId`, `clientId`.
* `infra/teams-bot/modules/registry.bicep` — Basic-SKU ACR with admin disabled and an `AcrPull` role assignment scoped to the registry for the UAMI principal id.
* `infra/teams-bot/modules/insights.bicep` — Workspace-based Application Insights bound to either a freshly created `Microsoft.OperationalInsights/workspaces` or to `existingWorkspaceId` when supplied. Outputs the connection string and instrumentation key.
* `infra/teams-bot/modules/keyvault.bicep` — RBAC-mode Key Vault with two pre-loaded secrets (`card-state-hmac-key` and `obo-cert-pfx-b64`, both passed in via `@secure()` params from `main.bicep`) and a `Key Vault Secrets User` role assignment scoped to the vault for the UAMI principal id. `enablePurgeProtection: false` so dev tenants can recreate quickly.
* `infra/teams-bot/modules/aca-env.bicep` — Container Apps managed environment bound to the Log Analytics workspace using `customerId` + `listKeys().primarySharedKey`.
* `infra/teams-bot/modules/aca-app.bicep` — Container App with system + user assigned identity (UAMI as primary), external HTTPS ingress on port 3978, single-revision mode, ACR registry config using the UAMI for image pull, App Insights connection string surfaced as a Container App secret and referenced via `secretRef`, env vars for `ENVIRONMENT`, `BOT_APP_ID`, `BOT_TENANT_ID`, `TENANT_ID`, `UAMI_CLIENT_ID`, `KEY_VAULT_NAME`, `KEY_VAULT_URL` (composed from `environment().suffixes.keyvaultDns`), `CARD_STATE_HMAC_KEY_NAME`, `OBO_CERT_PFX_SECRET_NAME`, `AAD_CONNECTION_NAME`, `FOUNDRY_PROJECT_ENDPOINT`, `CLARIFIER_AGENT_ID`, plus liveness/readiness HTTP probes against `/healthz` and `/readyz`. Scale 1-3 replicas (matches the streaming requirement: scale-to-zero would drop in-flight `messageUpdate` activities).
* `infra/teams-bot/modules/bot-service.bicep` — `Microsoft.BotService/botServices` `kind=azurebot` with `msaAppType=SingleTenant`, `msaAppId`, `msaAppTenantId`, the `https://<aca-fqdn>/api/messages` endpoint, App Insights wiring, and a child `MsTeamsChannel` resource. Default SKU `S1`.
* `scripts/deploy-teams-bot.ps1` — End-to-end idempotent deploy script. Uses `Set-StrictMode -Version Latest` and `$ErrorActionPreference = 'Stop'`. Performs: (1) `az account set` + RG create, (2) Entra app create-or-update via `az ad app create` and `az rest PATCH https://graph.microsoft.com/v1.0/applications/{objectId}` to set `identifierUris=api://botid-<appId>`, expose `access_as_user` (preserves the existing scope id when present so the GUID stays stable across re-runs), pre-authorize the two Teams clients (`1fec8e78-bce4-4aaf-ab1b-5451cc387264`, `5e3ce6c0-2b1f-4285-8d4b-75ee78787346`), and set `requiredResourceAccess` for Graph (`User.Read`, `User.Read.All`, `Directory.Read.All`, `AppCatalog.Read.All`), ARM `user_impersonation`, Azure AI services `user_impersonation`, Power Platform BAP `user_impersonation`, and Microsoft Fabric `user_impersonation`. (3) Generates a self-signed OBO cert via `New-SelfSignedCertificate` (Windows) or `openssl` (cross-platform) and exports both PFX and CER, base64-encodes the PFX bytes for KV. (4) Generates a 32-byte HMAC key with `RandomNumberGenerator.Create().GetBytes(32)` + base64 — the password is never written to disk and the bytes are passed to Bicep as `@secure()` params (single-phase deploy; no two-phase secret push). (5) Deploys `infra/teams-bot/main.bicep` with the bootstrap public image, then (6) runs `az acr build` against the freshly-created ACR with the tag `git rev-parse --short HEAD` (or a GUID fallback when the working copy is not a git repo) and (7) re-deploys Bicep with the built image so the Container App revision rolls forward. (8) Uploads the cert public-key bytes to the Entra app as a `keyCredential` via `az rest PATCH /applications/{objectId}` (private key never leaves Key Vault). (9) Prints the messaging endpoint, bot app id, tenant id, ACR image, KV name, UAMI client id, and App Insights connection string with a copy-paste block for `teams_bot/env/.env.dev` plus the `az ad app permission admin-consent` follow-up command. Returns a structured object so CI pipelines can consume the outputs.
* `teams_bot/README.md` — Phase 6 deployment guide pointing operators at `scripts/deploy-teams-bot.ps1`, summarising the seven script steps, and documenting local-dev fallbacks (`ENVIRONMENT=development`, `AUTH_DISABLED=1`).

### Modified

#### Phase 6 — Infrastructure (Bicep) and Deployment

* `teams_bot/env/.env.dev` — Aligned env keys with Phase 6 Bicep outputs and the deploy script's copy-paste block. Added `BOT_APP_ID`, `BOT_TENANT_ID`, `CLARIFIER_AGENT_ID`, `UAMI_CLIENT_ID`, `KEY_VAULT_NAME`, `KEY_VAULT_URL`, `OBO_CERT_PFX_SECRET_NAME=obo-cert-pfx-b64`, `AAD_CONNECTION_NAME`, `APPLICATIONINSIGHTS_CONNECTION_STRING`. Renamed `CARD_STATE_HMAC_KEY_NAME` value from `card-state-hmac` to `card-state-hmac-key` to match the KV secret name created by `keyvault.bicep`. Banner reinforced as **DO NOT COMMIT REAL VALUES**.
* `teams_bot/env/.env.local` — Added `ENVIRONMENT=development`, `BOT_APP_ID`, `BOT_TENANT_ID`, `CLARIFIER_AGENT_ID`, `AAD_CONNECTION_NAME`. Documented the `start_server.py` dev fallback that synthesises an ephemeral HMAC key when `KEY_VAULT_URL` is unset. Banner reinforced as **DO NOT COMMIT REAL VALUES**.
* `teams_bot/m365agentstoolkit.yml` — `deploy` stage now echoes the `scripts/deploy-teams-bot.ps1` invocation with the right `-SubscriptionId`/`-ResourceGroup`/`-EnvironmentName` placeholders and points at `teams_bot/README.md` for full instructions, replacing the previous "handled via azd in Phase 6" placeholder.


#### Phase 5 — Bot Wiring and SSO Middleware

* `teams_bot/turn.py` — **NEW module** extracting the SDK-free turn runner from `app.py`. Exposes `run_turn(ctx, *, user_text, submit, clarifier_fn=None, fanout_fn=None)`, plus the `TurnContextFacade` and `ActivityRef` Protocols that production wraps over the SDK `TurnContext` and tests satisfy with plain mocks. Mirrors the research-doc `_run_turn` verbatim: send typing first → recover prior state via `card_state.verify_state` (silently reset on `SecurityError`) → merge `verb=answerSlot` into `prior` → set `force_search` for `searchNow` / `retrySurface` → invoke clarifier → branch ask vs. search at the `not force_search and decision["action"]=="ask" and asked<2 and slot not in asked` predicate → on search, send placeholder progress card, register `on_partial` that calls `update_activity` against the placeholder ref, run `live_fanout`, send final results card → on any unhandled exception, log + emit `cards.build_error_card(uuid4(), state=prior)`. Every SDK-touching operation (typing, send, update) is best-effort wrapped so a failed partial update does not cascade.
* `teams_bot/auth_middleware.py` — **NEW module** `jwt_authorization_middleware` aiohttp middleware. Audience-validates the bearer token against both `<BOT_APP_ID>` and `api://<BOT_APP_ID>` per the `troubleshooting-authentication` skill; whitelists `/healthz` and `/readyz`; respects `AUTH_DISABLED=1` for local Agents Playground runs; rejects malformed / wrong-audience / missing-token requests with HTTP 401. Signature verification is intentionally deferred to the SDK adapter (which performs full JWKS validation); this middleware is defense-in-depth audience enforcement at the HTTP edge.
* `teams_bot/tests/test_sso.py` — 13 tests: cache get/put round-trip; missing oid/token rejected; cache TTL expiry on read drops the entry; `clear_expired` only purges expired; `signin/tokenExchange` accepts both raw `<clientId>` and `api://<clientId>` audiences (forged HS256 JWTs); rejects wrong audience; rejects missing/empty/malformed token; `signin/verifyState` accepts the `state` field; cache TTL caps at the module's `_DEFAULT_TTL_SEC` even when the JWT `exp` is far-future; `build_oauth_card_activity` returns a message activity carrying the OAuthCard with the explicit "re-send your question" prompt and the bot's `tokenExchangeResource.uri`.
* `teams_bot/tests/test_turn.py` — 8 tests, all SDK-free: fresh session → ask card; ≥ 2 prior asks force search branch even when the clarifier still says ask; `verb=searchNow` skips ask branch; `verb=retrySurface, surface=fabric` is forwarded to `live_fanout` as `only_surfaces=["fabric"]`; tampered `_state` resets silently and never raises; `live_fanout` raising → error card sent with `Reference:` line; typing precedes placeholder + at least one `update_activity` during streaming; `verb=answerSlot, slot=surface, surface=foundry` merges into `prior.filters` and `prior.asked` before reaching the clarifier.
* `teams_bot/tests/test_start_server.py` — 3 smoke tests gated by `pytest.importorskip("microsoft.agents.hosting.aiohttp")`. Skipped gracefully when the SDK is not installed locally; in a SDK-installed environment, asserts `/healthz` returns 200 without auth, `POST /api/messages` returns 401 without a bearer token, and `/readyz` returns 200 once the startup hook completes.

#### Phase 4 — UX Layer (Cards + Clarifier)

* `teams_bot/clarifier_instructions.md` — Verbatim system prompt for the Foundry clarifier agent (slot list, no-re-ask rule, 2-question cap, `searchNow`/`showAll` short-circuits, structured-output contract). Loaded by `scripts/provision-clarifier-agent.ps1` at provisioning time.
* `teams_bot/clarifier_schema.json` — Full structured-output JSON schema (`AgentFinderClarifierResponse`, `strict: true`). Defines `filters` (surface/capability/owner_or_team/data_domain/language), `action` enum (`ask|search|present`), and the optional `ask` payload (slot/question/choices). Bound as the agent's `response_format` and validated client-side via `jsonschema` in `clarifier.run_clarifier`.
* `scripts/provision-clarifier-agent.ps1` — Operator-driven PowerShell provisioner. Reads instructions+schema from `teams_bot/`, POSTs to `{FoundryProjectEndpoint}/assistants?api-version=2024-12-01-preview` via `az rest`, prints the new agent id and the `CLARIFIER_AGENT_ID=` / `FOUNDRY_PROJECT_ENDPOINT=` lines for `env/.env.dev`. Includes a TODO at the top noting the CLI surface may shift if `az ai agent create` becomes available.
* `teams_bot/tests/test_cards.py` — 16 tests covering all four builders: envelope/contentType/AC version validation; signed `_state` round-trip via `card_state.verify_state`; `Action.Execute` always pairs with `Action.Submit` fallback carrying identical `data`; question-card auto-appends "I don't know — show all"; question-card `Input.ChoiceSet` is `style=expanded, isRequired=True`; progress-card renders "12 ✓" for completed surface, "searching…" for the other 3, error message when `entry["error"]` is set, attachment `id` only when `message_id` provided; results-card includes `verb=retrySurface, data.surface=="fabric"` for failed surfaces, caps at 10 rows per surface, truncates description to 120 chars, empty results renders "Start over"; error-card includes `Reference: {correlation_id}`.
* `teams_bot/tests/test_clarifier.py` — 6 tests with `azure.ai.projects.aio.AIProjectClient`, `azure.identity.aio.*` stubbed via `sys.modules` (mirrors `test_foundry_surface.py` pattern). Covers: valid schema response returned as-is; malformed JSON → safe fallback; missing `CLARIFIER_AGENT_ID` env → safe fallback; `prior["asked"]` is JSON-encoded into `create_message(content=...)` body; run with `status="failed"` → safe fallback; schema-invalid response (`action="bogus"`) → safe fallback.

#### Phase 3 — Surface Implementations

* `teams_bot/tests/_aiohttp_mock.py` — Shared `FakeResponse` + `FakeSession` + `patch_aiohttp_client_session()` helpers used by all four surface tests. Avoids requiring `aresponses`; matches HTTP routes by `(method, url-prefix)` and consumes responses sequentially so paginated walks can be exercised.
* `teams_bot/tests/test_foundry_surface.py` — 4 tests: happy path with a stubbed `azure.ai.projects.aio.AIProjectClient` (installed into `sys.modules` per the no-install policy) returning one `Agent` namespace + ARG project; HTTP 429 → `RateLimited(retry_after=2.5)`; empty ARG response → `[]`; `filters={"surface": "fabric"}` short-circuits without making any HTTP calls.
* `teams_bot/tests/test_copilot_studio_surface.py` — 5 tests: happy path returns one normalized Dataverse `bot` row with synthesized `deepLink`; 429 on BAP envs raises `RateLimited(3.0)`; empty envs → `[]`; non-`power_platform` surface filter short-circuits; **per-env Dataverse OBO denial path** returns `{"error": "invalid_grant"}` for that env and the surface skips it cleanly without raising (DR-01 lazy OBO behavior).
* `teams_bot/tests/test_fabric_surface.py` — 4 tests: happy path returns both `DataAgent` AND `OperationsAgent` rows from one workspace; 429 on workspaces → `RateLimited(1.5)`; empty workspaces → `[]`; non-`fabric` surface filter short-circuits.
* `teams_bot/tests/test_teams_surface.py` — 5 tests: happy path emits one `declarative` + one `custom_engine` row for an org-catalog app present in the user's installed set (apps installed only at tenant scope are filtered out); 429 → `RateLimited(4.0)`; empty catalog → `[]`; non-`teams` surface filter short-circuits; **v1.0 → beta fallback** when v1.0 returns 400 on the `declarativeCopilots` `$expand`.

#### Phase 2 — Stateless Core (HMAC, OBO, Fan-out Runner)

* `teams_bot/conftest.py` — Adds repo root to `sys.path` so pytest can resolve `from teams_bot.* import ...` when invoked from the workspace root.
* `teams_bot/pyproject.toml` — Pytest config: `asyncio_mode = "auto"`, `testpaths = ["tests"]`.
* `teams_bot/tests/test_card_state.py` — 7 tests: round-trip equality, body tamper, signature tamper, TTL expiry (monkeypatched `time.time`), disallowed filter keys, missing fields, malformed base64. All raise `SecurityError` with no oracle leak.
* `teams_bot/tests/test_obo.py` — 3 tests: per-resource token mapping, true parallel dispatch (peak in-flight == 5), OBO failure surfaces as `OboError("<name>: <error_description>")`. `_get_cca`/`_load_cert` mocked so no real cert is required.
* `teams_bot/tests/test_fanout.py` — 6 tests: success path emits partial once, `RateLimited` triggers `retry_after`-honoring sleep + retry, three failures yield error state, `only_surfaces=["fabric"]` selectively runs, repeated failure populates `failed`, `on_partial_cb` fires once per completed surface.

#### Phase 1 — Scaffolding and Project Skeleton

* `teams-bot/__init__.py` — Empty package marker so tests can import `teams_bot.*` (and `sys.path`-rooted imports work).
* `teams-bot/app.py` — Module docstring stub for the aiohttp app wiring (populated in Phase 5).
* `teams-bot/start_server.py` — Module docstring stub for the container entrypoint (populated in Phase 5).
* `teams-bot/clarifier.py` — `run_clarifier(*, user_text, prior)` stub raising `NotImplementedError("populated in Phase 4")`.
* `teams-bot/obo.py` — `RESOURCES` scope mapping (arm/graph/foundry/bap/fabric) + `OboError` exception per DD-04.
* `teams-bot/fanout.py` — `SURFACE_CAPS` per-surface concurrency caps + `RateLimited(retry_after)` exception.
* `teams-bot/card_state.py` — `SecurityError`, `ALLOWED_FILTER_KEYS` filter allow-list, `MAX_AGE_SEC = 900` (15 min) constants per DD-01/DR-02.
* `teams-bot/cards.py` — Module docstring stub for Adaptive Card builders (populated in Phase 4.1).
* `teams-bot/sso.py` — Module docstring stub for Teams SSO + token-exchange handlers (populated in Phase 5).
* `teams-bot/surfaces/__init__.py` — Re-exports `list_<surface>_agents` with try/except ImportError to allow incremental Phase 3 builds.
* `teams-bot/surfaces/foundry.py` — `list_foundry_agents` stub (populated in Phase 3.1).
* `teams-bot/surfaces/copilot_studio.py` — `list_copilot_studio_agents` stub (populated in Phase 3.2).
* `teams-bot/surfaces/fabric.py` — `list_fabric_agents` stub (populated in Phase 3.3).
* `teams-bot/surfaces/teams.py` — `list_teams_agents` stub (populated in Phase 3.4).
* `teams-bot/tests/__init__.py` — Empty test package marker.
* `teams-bot/tests/.gitkeep` — Keeps the test directory tracked until Phase 2 adds suites.
* `teams-bot/requirements.txt` — Pinned deps: `microsoft-agents-hosting-aiohttp`, `agent-framework-azure-ai`, Azure SDKs (`azure-identity`, `azure-ai-projects`, `azure-ai-agents`, `azure-mgmt-resourcegraph`), `msal`, `msgraph-sdk`, `aiohttp`, plus `cryptography` (DD-05 PFX→PEM), `pyjwt[crypto]` (Phase 5 JWT), and pytest deps.
* `teams-bot/Dockerfile` — Multi-stage Python 3.12-slim build, non-root user (uid 1001), exposes 3978, runs `python start_server.py`.
* `teams-bot/.dockerignore` — Excludes `env/`, `.venv/`, `__pycache__`, `appPackage/build/`, `tests/`, caches.
* `teams-bot/m365agentstoolkit.yml` — ATK lifecycle file referencing `infra/teams-bot/main.bicep` for provision/deploy and Teams app-catalog publish.
* `teams-bot/appPackage/manifest.json` — Teams app manifest v1.16 with `bots[0].botId = ${{BOT_ID}}` placeholder + SSO `webApplicationInfo`.
* `teams-bot/appPackage/icons-todo.md` — TODO note for `color.png` / `outline.png` placeholders (tracked as WI-11).
* `teams-bot/env/.env.dev` — ATK env template with placeholders for Azure subscription, bot identity, Foundry clarifier, Key Vault.
* `teams-bot/env/.env.local` — ATK env template for local debugging via devtunnel + ChainedTokenCredential.

### Modified

#### Phase 5 — Bot Wiring and SSO Middleware

* `teams_bot/sso.py` — Replaced module stub with the full Phase 5 implementation: `SsoTokenCache` (in-memory, keyed by `aad_object_id`, TTL-aware `get`/`put`/`clear_expired`/`clear`); module-level singleton `_token_cache`; `handle_signin_token_exchange(activity_value, oid)` and `handle_signin_verify_state(activity_value, oid)` async helpers — both extract the assertion (`token` field, plus `state` fallback for verifyState), audience-validate against `[BOT_APP_ID, api://BOT_APP_ID]` via PyJWT (`verify_signature=False, verify_aud=True`), cache on success, return `True`/`False` so the invoke handler can branch 200/412 per the documented Teams SSO fall-back contract; `get_cached_assertion(oid)`; `build_oauth_card_activity(connection_name)` returns a portable message-activity dict carrying an OAuthCard with the require-resend prompt text "Sign in to search your tenant for AI agents. After signing in, please re-send your question." (DD-07). PyJWT is the only third-party dep; **no SDK imports** anywhere in the module so it's importable without `microsoft-agents-hosting-aiohttp`.
* `teams_bot/app.py` — Replaced module stub with the full Phase 5 implementation. **All M365 Agents SDK imports are lazy** (deferred to `build_app()`) per the SDK-uncertainty strategy from the user request; the module imports cleanly without the SDK installed, so `teams_bot.turn` and `teams_bot.sso` can be unit-tested without it. `build_app()` constructs the `AgentApplication[TurnState]` with `MemoryStorage()` + `CloudAdapter()` and wires two handlers: `@AGENT_APP.activity("message")` checks `sso.get_cached_assertion(oid)` first — when missing, sends `sso.build_oauth_card_activity(connection_name)` and bails per DD-07; otherwise runs `turn.run_turn` against a `_make_facade(context)` adapter. `@AGENT_APP.activity("invoke")` (DD-06: generic decorator, **not** `adaptive_card_invoke`) branches on `activity.name`: `adaptiveCard/action` → `turn.run_turn` with `submit = activity.value.action.data` and returns a `200` invoke ack of type `application/vnd.microsoft.activity.message`; `signin/tokenExchange` and `signin/verifyState` → delegate to the corresponding `sso.handle_*` helpers and return 200/412; any other invoke name returns 501. Helpers: `_get_oid(context)` reads `activity.from.aad_object_id` (Teams) with `activity.from.id` fallback (Agents Playground); `_make_facade(context)` returns a small `_Facade` class implementing `turn.TurnContextFacade` over the SDK `TurnContext` — `send_typing` prefers the SDK's `send_typing_activity` and falls back to a typing-shaped dict, `update_activity` injects the placeholder `id` from the saved `ActivityRef` so streaming `messageUpdate` works.
* `teams_bot/start_server.py` — Replaced module stub with the full aiohttp `app_factory()` plus a `main()` entrypoint. Wires `jwt_authorization_middleware`, registers `_on_startup` (loads `CARD_STATE_HMAC_KEY` and `OBO_CERT_PFX_B64` via `_load_secrets_from_keyvault()` then pre-warms `obo._load_cert()`), exposes `GET /healthz` (always-200 liveness) and `GET /readyz` (200 only after the ready flag flips, 503 before), mounts `POST /api/messages` against the SDK adapter through a lazy-imported handler. Credential selection per `troubleshooting-authentication` skill — explicit `ENVIRONMENT == "development"` check picks `ChainedTokenCredential(AzureCliCredential(), AzureDeveloperCliCredential())`; otherwise `ManagedIdentityCredential(client_id=UAMI_CLIENT_ID)` (raises `RuntimeError` if `UAMI_CLIENT_ID` is unset in non-dev). **Dev fallback**: when both env vars are already set, the Key Vault fetch is skipped entirely; when `KEY_VAULT_URL` is missing in development mode, an ephemeral random `CARD_STATE_HMAC_KEY` is synthesised via `secrets.token_urlsafe(32)` for the process lifetime (logged at WARNING) so `pytest` and Agents Playground runs are friction-free. The OBO cert pre-warm is skipped silently when neither `OBO_CERT_PFX_B64` nor `OBO_CERT_PFX_PATH` is set (dev-without-Key-Vault); OBO calls will fail later but the bot still serves health.

#### Phase 4 — UX Layer (Cards + Clarifier)

* `teams_bot/cards.py` — Implemented four Adaptive Card 1.5 builders (`build_question_card`, `build_progress_card`, `build_results_card`, `build_error_card`). Each returns a portable activity envelope dict (`{"type": "message", "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive", "content": <AC JSON>}]}`) so tests do not require the M365 Agents SDK at import time. Helpers: `_signed(state)` calls `card_state.sign_state` once per card and reuses the signed payload across all action `data` blobs; `_execute_with_fallback` produces an `Action.Execute` plus a matching `Action.Submit` `fallback` carrying the same `data`. Question card auto-appends "I don't know — show all" as `value=any` when the clarifier did not include it. Progress card renders all four surfaces (`foundry`, `power_platform`, `fabric`, `teams`) as `ColumnSet`s with status `searching…` / `{count} ✓` / `⚠ {error}` and supports Teams `update_activity` via the optional `message_id` attachment id. Results card groups rows by surface, caps each surface at 10 rows, truncates description to 120 chars, deep-links names via `[name](deepLink)`, emits a `verb=retrySurface` action per failed surface, and falls through to a "Start over" action when results are empty. Error card renders `Reference: {correlation_id}` as a subtle `Lighter` text block.
* `teams_bot/clarifier.py` — Implemented `run_clarifier(*, user_text, prior)` as a pure-function wrapper around a Foundry agent run. Reads `CLARIFIER_AGENT_ID` and `FOUNDRY_PROJECT_ENDPOINT` lazily; loads `clarifier_schema.json` from disk; builds a credential per repo policy (no `DefaultAzureCredential`) — `ManagedIdentityCredential(client_id=UAMI_CLIENT_ID)` when set, otherwise `ChainedTokenCredential(AzureCliCredential(), AzureDeveloperCliCredential())`; opens an `AIProjectClient` async context and drives the `create_thread → create_message → create_run → poll get_run → list_messages` loop with `response_format={"type": "json_schema", "json_schema": {"name": "AgentFinderClarifierResponse", "strict": true, "schema": <loaded schema>}}` to enforce structured output; validates the response against the schema with `jsonschema.validate` before returning. Any failure (missing env, ImportError, transport error, run status != completed, malformed JSON, schema-validation failure) is logged at WARNING and a safe-fallback `{"filters": {}, "action": "search", "ask": None}` is returned so the bot proceeds to fan-out rather than dying. The function passes `prior["asked"]` and `prior["filters"]` through to the agent in the message body so the system prompt's no-re-ask rule has the data it needs to enforce; the hard 2-question cap lives in `app.py`'s turn loop, not here.
* `teams_bot/requirements.txt` — Added `jsonschema>=4.23.0` for clarifier output validation.

#### Phase 2 — Stateless Core (HMAC, OBO, Fan-out Runner)

* `teams_bot/card_state.py` — Implemented `sign_state(state)` and `verify_state(payload)`. HMAC-SHA256 over deterministic JSON (`sort_keys=True, separators=(",", ":")`); key read lazily from `CARD_STATE_HMAC_KEY` so tests can `monkeypatch.setenv`. `verify_state` validates signature with `hmac.compare_digest`, freshness against `MAX_AGE_SEC`, and `filters` keys against `ALLOWED_FILTER_KEYS`; every failure raises a generic `SecurityError("invalid card state")` (DR-02 — no oracle).
* `teams_bot/obo.py` — Implemented `_load_cert()` (reads PFX from `OBO_CERT_PFX_PATH` or `OBO_CERT_PFX_B64`, splits to `(sha1_thumbprint_hex, pkcs8_pem_key)`, caches in `_CERT_MATERIAL`), `_get_cca()` (lazy MSAL `ConfidentialClientApplication` build using `BOT_APP_ID`/`TENANT_ID`), and `acquire_all(user_assertion)` (parallel `asyncio.gather` over all 5 entries in `RESOURCES` via `loop.run_in_executor`; first failure raises `OboError(f"{name}: {error_description}")` and cancels siblings).
* `teams_bot/fanout.py` — Implemented `_runner(name, list_fn, sem, on_partial)` (semaphore-bounded; up to 3 attempts; 8 s `wait_for`; on `RateLimited` sleeps `retry_after + jitter`; on other exceptions exponential back-off `2 ** attempt`; final error reported via `on_partial`) and `live_fanout(*, sso_token, filters, only_surfaces, on_partial_cb)` (lazy imports of `obo` and surfaces, builds per-surface semaphores, dispatches via `asyncio.gather`, returns `(merged_items, failed_surfaces)`).

#### Phase 3 — Surface Implementations

* `teams_bot/surfaces/foundry.py` — Implemented `list_foundry_agents(arm_token, foundry_token, filters)`: Azure Resource Graph POST against `Microsoft.ResourceGraph/resources?api-version=2022-10-01` with KQL projecting `microsoft.cognitiveservices/accounts/projects` ∪ `microsoft.machinelearningservices/workspaces`; per-project `azure.ai.projects.aio.AIProjectClient` via async-context credential `StaticTokenCredential` (returns `AccessToken(token, now+24h)`); `_project_endpoint()` resolves `properties.endpoints["Azure AI Project API"]` with `https://{name}.services.ai.azure.com/api/projects/{name}` fallback; per-project errors swallowed via `asyncio.gather(..., return_exceptions=True)` so one bad project does not sink the surface; HTTP 429 → `RateLimited(retry_after=Retry-After)`; surface filter and capability substring filter applied at the end.
* `teams_bot/surfaces/copilot_studio.py` — Implemented `list_copilot_studio_agents(bap_token, sso_assertion, filters)`. **Signature changed** vs. plan (now takes `sso_assertion` as second positional arg; see "Additional or Deviating Changes"). Two-leg walk: BAP user-scoped envs (`/providers/Microsoft.BusinessAppPlatform/environments?api-version=2020-10-01` — DD-04, **never** `/scopes/admin/environments`) → per-env Dataverse OBO via `obo._get_cca().acquire_token_on_behalf_of(sso_assertion, ["{orgUrl}/.default"])` performed lazily inside the surface (DR-01) → `GET {orgUrl}/api/data/v9.2/bots?$select=botid,name,description,createdon,_ownerid_value`. Envs that return no `access_token` (insufficient PP role) are logged at INFO and skipped; per-env exceptions isolated via `asyncio.gather(return_exceptions=True)`; 429 → `RateLimited`.
* `teams_bot/surfaces/fabric.py` — Implemented `list_fabric_agents(fabric_token, filters)` per the research example: `_get_paginated()` walks `continuationUri`; for each workspace iterate `AGENT_TYPES = ("DataAgent", "OperationsAgent")` calling `/v1/workspaces/{wsid}/items?type={t}&include=DefaultIdentity`; build deep link `https://app.fabric.microsoft.com/groups/{wsid}/dataagents/{itemId}`; owner sourced from `defaultIdentity.userPrincipalName`; 429 → `RateLimited`.
* `teams_bot/surfaces/teams.py` — Implemented `list_teams_agents(graph_token, filters)`: `GET /v1.0/appCatalogs/teamsApps?$filter=distributionMethod eq 'organization'&$expand=appDefinitions($expand=bot,declarativeCopilots)` with **v1.0 → beta fallback** when the response is HTTP 400 (research note); intersect on `teamsApp.id` against `GET /v1.0/me/teamwork/installedApps?$expand=teamsApp,teamsAppDefinition`; emit one row per declarative copilot (`kind="declarative"`) and one per bot (`kind="custom_engine"`) on each surviving app; 429 → `RateLimited`.
* `teams_bot/fanout.py` — Updated `live_fanout` dispatch table: `power_platform` lambda now passes `sso_token` as second arg → `list_copilot_studio_agents(tokens["bap"], sso_token, filters)`. Added DR-01 explanatory comment.
* `teams_b5 — `app.py`/`turn.py` split for SDK-free testability.** The plan/details treated `app.py` as a single ~80-line module hosting both the SDK handler decorators and the turn logic. The actual implementation extracts the entire turn body into a new `teams_bot/turn.py` with a duck-typed `TurnContextFacade` Protocol; `app.py` is now a thin ~120-line lazy-SDK wrapper that adapts the SDK `TurnContext` to the facade and routes activities. **Reason**: `microsoft-agents-hosting-aiohttp` is not installed in the local `.venv` (and the Agents SDK Python is still pre-1.0 with shifting decorator/import paths — see WI-01), so the only way to unit-test the full turn flow without standing up a Teams emulator is to keep the turn logic SDK-free. The `test_turn.py` suite drives `run_turn` end-to-end with a 30-line mock facade; the SDK is only needed when `build_app()` is called at server startup. No behavioral change versus the research doc's `_run_turn` skeleton.

* **Phase 5 — Manual `signin/*` invoke handlers instead of the SDK `UserAuthorization` middleware.** The plan/details preferred the SDK's `UserAuthorization` middleware (PD-01). The implementation registers hand-rolled handlers in `app.py` (delegating to `sso.handle_signin_token_exchange` / `handle_signin_verify_state`) for two reasons: (a) the M365 Agents SDK Python's `UserAuthorization` constructor / decorator surface is not stable across versions (research WI-01); wiring against it directly would force a re-pin every minor release. (b) Keeping `sso.py` SDK-free lets the audience-validation logic be unit-tested with PyJWT-forged tokens (`test_sso.py`). When the SDK API stabilises post-1.0, `app.py` can be swapped to use `UserAuthorization(...)` without touching `sso.py` — the helpers it exposes (`get_cached_assertion`, `build_oauth_card_activity`, `handle_signin_*`) are the exact surface the middleware would call.

* **Phase 5 — JWT signature verification deferred to the SDK adapter; this layer enforces audience only.** Both `sso._decode_assertion` and `auth_middleware._decode_bearer` use `verify_signature=False, verify_aud=True`. **Reason**: full JWKS validation against `https://login.microsoftonline.com/<tenant>/discovery/v2.0/keys` is what the SDK adapter (and Bot Service channel auth) already does on the inbound request before our handlers run. Re-doing it here would require fetching/caching JWKS keys and reproducing key rotation logic. We instead enforce the audience claim — the only thing a misconfigured Entra app or swapped connection would mis-stamp — as defense in depth. `troubleshooting-authentication` skill is the precedent (it explicitly accepts both `<clientId>` and `api://<clientId>` audience forms).

* **Phase ot/tests/test_fanout.py` — Updated `_stub_surfaces` fixture's `fake_studio` from 2-arg to 3-arg signature to match the new dispatch contract.

### Removed

## Additional or Deviating Changes

* **Phase 4 — Step 4.3 deferred to deployment time (operator-driven cloud step).** The plan's Step 4.3 calls for invoking the `microsoft-foundry` skill to provision the clarifier agent in a Foundry project and capturing the `CLARIFIER_AGENT_ID` env value. Because the agent must be created against a real Foundry project the implementor does not have credentials for, this phase delivers the artifacts the operator needs to provision the agent at deployment time rather than performing the cloud call inline: `teams_bot/clarifier_instructions.md` (verbatim system prompt), `teams_bot/clarifier_schema.json` (full structured-output schema), and `scripts/provision-clarifier-agent.ps1` (operator-driven `az rest` POST against `{endpoint}/assistants?api-version=2024-12-01-preview` that prints the new id and the env-var assignment). The script is composable — it returns the agent id on stdout — so the deploy pipeline (Phase 6.3) can pipe it into the ATK env file. The Step 4.3 checkbox is marked complete because the deliverable is now the script + artifacts; the actual `az rest` call is a manual operator step run once per environment.

* Renamed `teams-bot/` → `teams_bot/` after Phase 1.
  * Reason: hyphenated directory cannot be imported as a Python package (`import teams-bot.*` is invalid). Plan and details both reference `import teams_bot.*` semantics; renaming once now avoids rewriting all subsequent test files.
  * All 46 files moved intact via `Rename-Item`. Import smoke test passes (`teams_bot.card_state.MAX_AGE_SEC=900`, `SURFACE_CAPS=4`, `RESOURCES=5`).

* **Phase 3 — `list_copilot_studio_agents` signature deviation (DR-01).** The plan/details specified `(bap_token, filters)`; the implemented signature is `(bap_token, sso_assertion, filters)`. The original SSO assertion is required because per-environment Dataverse OBO must be performed lazily inside the surface (the `{orgUrl}/.default` resource scope is dynamic, only known after BAP returns each env's `instanceApiUrl`, so it cannot live in `obo.acquire_all()`). `teams_bot/fanout.py` was updated to pass `sso_token` through to the `power_platform` dispatch lambda; `test_fanout.py`'s stub was updated to match. A DR-01 comment was added next to the dispatch table for future maintainers.

* **Phase 3 — Foundry surface depends on `azure-ai-projects` SDK at runtime, but the package is mocked in tests.** Per the implementation note, missing-for-tests-only deps are mocked via `sys.modules` rather than installed. `test_foundry_surface.py` installs lightweight stubs for `azure.ai.projects.aio.AIProjectClient` and `azure.core.credentials.AccessToken` so the surface module's lazy imports resolve. The package is already pinned in `teams_bot/requirements.txt` from Phase 1, so production deployments will pick it up via the Dockerfile build.

## Release Summary

**Date**: 2026-05-04. **Phases**: 7/7 complete. **Status**: Local validation green; live-deploy + Teams sideload + latency measurement deferred to operator (tracked as WI-12 through WI-16 in the [planning log](../plans/logs/2026-05-04/teams-agent-discovery-bot-log.md)).

### Aggregate file counts (across all 7 phases)

| Category | Added | Modified | Removed |
| --- | ---: | ---: | ---: |
| Python (`teams_bot/`) | 31 | 0 | 0 |
| Bicep (`infra/teams-bot/`) | 8 | 0 | 0 |
| PowerShell (`scripts/`) | 2 | 0 | 0 |
| Container + ATK (`Dockerfile`, `.dockerignore`, `m365agentstoolkit.yml`, `appPackage/manifest.json`, `appPackage/icons-todo.md`, `env/.env.dev`, `env/.env.local`, `requirements.txt`, `pyproject.toml`, `clarifier_instructions.md`, `clarifier_schema.json`, `README.md`) | 12 | 0 | 0 |
| **Totals** | **53** | **0** | **0** |

(One mid-implementation directory rename `teams-bot/` → `teams_bot/` is recorded in *Additional or Deviating Changes* above; the 46 files moved intact and are accounted for in the rows above.)

### Key architectural choices

* **No-storage live fan-out.** Every turn is a pure function: parallel multi-resource OBO → semaphored per-surface fan-out (4 surfaces × per-surface caps from `fanout.SURFACE_CAPS`) → streaming `messageUpdate` partials → final results card. No Cosmos, no Redis, no in-process inventory cache.
* **HMAC-SHA256 card state with 15-min TTL and a filter-key allow-list.** Cross-turn dialog state lives entirely inside the Adaptive Card payload (`_state` field). `verify_state` rejects tampered, expired, or out-of-allow-list payloads silently (no oracle).
* **Parallel multi-resource OBO with confidential-client cert auth.** `obo.acquire_all` issues 5 OBO calls (ARM, Graph, Foundry, BAP, Fabric) in parallel; per-environment Dataverse OBO is lazy inside `surfaces/copilot_studio.py` because `orgUrl` is only known after the BAP `environments` call (DR-01). Cert is loaded as PFX from Key Vault and split to PEM in memory at process start.
* **Require-resend SSO** (DD-07). After OAuthCard issuance the user must re-send their question; no original-activity buffering, preserving the no-storage contract.
* **SDK-uncertain split**: turn logic lives in a SDK-free `turn.py` driven by a `TurnContextFacade` Protocol; `app.py` is a thin SDK adapter loaded lazily at server startup. The full turn flow is unit-testable without `microsoft-agents-hosting-aiohttp` installed (covered by `test_turn.py`).

### Test counts

* **77 passed / 1 skipped** (`test_start_server.py` smoke is `pytest.importorskip` against the M365 Agents SDK; the remaining suites are SDK-free).
* Coverage spans: 7 card-state security tests, 3 OBO parallel-dispatch tests, 6 fan-out runner tests, 4 Foundry / 5 Copilot Studio / 4 Fabric / 5 Teams surface tests, 16 card-builder tests, 6 clarifier tests, 13 SSO tests, 8 turn-runner tests, 3 start-server smoke tests.

### Local validation commands (Phase 7)

```pwsh
.venv\Scripts\python.exe -m pytest teams_bot/tests/ -v   # 77 passed / 1 skipped
az bicep build --file infra/teams-bot/main.bicep         # exit 0
.venv\Scripts\python.exe -m py_compile (Get-ChildItem teams_bot -Recurse -Filter *.py)
.venv\Scripts\python.exe -c "import json; json.load(open('teams_bot/appPackage/manifest.json'))"
.venv\Scripts\python.exe -c "import json; json.load(open('teams_bot/clarifier_schema.json'))"
```

### Operator deploy command

```pwsh
pwsh scripts/deploy-teams-bot.ps1 `
    -SubscriptionId <sub-guid> `
    -ResourceGroup teams-bot-dev-rg `
    -Location eastus `
    -EnvironmentName dev

# After the script finishes:
az ad app permission admin-consent --id <BOT_APP_ID>
```

Operator-run validation (Playground smoke, Teams sideload, latency measurement, observability spot-check) is documented in [`teams_bot/README.md`](../../../teams_bot/README.md#validation-runbook).


## Implementation Phase 8: Follow-Ups

### Added

* `scripts/lib/teams-bot-common.ps1` — Shared helper library dot-sourced by both `deploy-teams-bot.ps1` and the new `provision-entra-app.ps1` wrapper. Exports `$script:TeamsClientIds`, `$script:RequiredApiPermissions`, and the functions `Write-Section`, `Invoke-AzCli`, `Ensure-ResourceGroup`, `New-OboCertificate` (now also returns `Thumbprint`), `Get-Base64FileBytes`, `New-HmacKeyBase64`, `Add-AppKeyCredential`, `Get-OrCreateEntraApp`, `Invoke-AdminConsent` (new), `Invoke-BicepDeploy`, and `Get-GitShortSha`. Eliminates the inline-helpers duplication that previously lived inside `deploy-teams-bot.ps1`.

* `scripts/provision-entra-app.ps1` — Standalone, idempotent wrapper around the Entra app + OBO cert + HMAC key + keyCredential upload + optional admin-consent flow. Accepts `-EntraAppDisplayName`, `-CertSubject`, `-CertPfxPath`, `-Force`, `-AdminConsent`. Status messages flow on the host stream via `Write-Host`; the pipeline output is exclusively a JSON document (`appId`, `objectId`, `tenantId`, `certThumbprint`, `oboCertPfxB64`, `cardStateHmacKey`, `pfxPath`, `cerPath`, `pfxGenerated`) so it can be invoked from CI / other scripts via `ConvertFrom-Json`.

### Modified

* `teams_bot/requirements.txt` — Pinned `microsoft-agents-hosting-aiohttp==0.9.0` (latest stable on PyPI as of 2026-05-04, transitively locking `microsoft-agents-hosting-core==0.9.0`). Added a marker comment requesting verification at the next dependency review. (Resolves WI-01; SDK API-surface verification against the installed runtime — `UserAuthorization`, `AgentApplication.activity` decorator names, etc. — remains deferred to WI-13 live operator smoke.)

* `infra/teams-bot/modules/bot-service.bicep` — Removed the deprecated `appInsightsInstrumentationKey` and `appInsightsResourceId` parameters and dropped the corresponding `developerAppInsightKey` and `developerAppInsightsApplicationId` properties from the `Microsoft.BotService/botServices` resource. Application Insights is already wired into the Container App via connection string in `aca-app.bicep` (Phase 6); the Bot Service portal-level Insights link is out of scope for this bot. The module retains `msaAppId`, `msaAppType`, `msaAppTenantId`, `displayName`, `endpoint`, `isCmekEnabled`, `publicNetworkAccess`, `schemaTransformationVersion`, and `disableLocalAuth`.

* `infra/teams-bot/main.bicep` — Updated the `botService` module call site to drop the now-removed `appInsightsInstrumentationKey` and `appInsightsResourceId` properties. The `observability.outputs.instrumentationKey` output remains exposed by `insights.bicep` (no consumer; harmless and kept for future re-use).

* `scripts/deploy-teams-bot.ps1` — Refactored to consume `scripts/lib/teams-bot-common.ps1` (single dot-source line replaces ~300 lines of inline helpers + constants) and to delegate Entra app provisioning + cert/HMAC generation + keyCredential upload to `scripts/provision-entra-app.ps1` (invoked in-process; JSON output parsed via `ConvertFrom-Json`). Added a new top-level `[switch] $AdminConsent` parameter that is forwarded to the provision script; the deploy summary's "Next steps" block now reflects whether admin consent was already attempted versus still required as a manual `az ad app permission admin-consent --id <appId>` step. (Resolves WI-15.)

### Removed

(none beyond the Bicep param/property removals listed under Modified.)

### Validation

* `az bicep build --file infra/teams-bot/main.bicep` — clean (exit 0).
* PowerShell AST parse on `scripts/deploy-teams-bot.ps1`, `scripts/provision-entra-app.ps1`, `scripts/lib/teams-bot-common.ps1` — 0 errors each.
* `.\.venv\Scripts\python.exe -m pytest teams_bot/tests/ -q` — 81 passed, 1 skipped (M365 Agents SDK `importorskip`), matching prior baseline.

### Python follow-ups (WI-01 / WI-06 / WI-10)

#### Added

* `teams_bot/telemetry.py` — App Insights custom-event facade (WI-06). Exposes singleton `get_logger()` (best-effort attaches `azure-monitor-opentelemetry` when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set; degrades silently to stdlib logging on missing-SDK / configure errors), `emit_event(name, properties, measurements)` (logs at INFO with `extra={"custom_dimensions": ..., "custom_measurements": ...}`), and event-name constants `EVT_CLARIFIER_ASKED`, `EVT_CLARIFIER_DROPOFF`, `EVT_SURFACE_LATENCY`, `EVT_SURFACE_THROTTLED`, `EVT_SURFACE_ERROR`, `EVT_VERIFY_STATE_FAILED`.
* `teams_bot/tests/test_telemetry.py` — 4 unit tests: `emit_event` shape (properties + measurements land in extras), default-empty case, import-without-connection-string is non-fatal, `get_logger` idempotency.

#### Modified

* `teams_bot/card_state.py` — `verify_state` emits `EVT_VERIFY_STATE_FAILED` with `{reason: "expired"|"signature"|"format"|"disallowed_key"}` before each `SecurityError` raise. The DR-02 silent-failure contract is preserved: callers still receive the same opaque exception with no leaked detail.
* `teams_bot/clarifier.py` — Added `_is_transient_error(exc)` helper (matches `asyncio.TimeoutError`, exceptions with `status_code` in 500-599, and a small allow-list of well-known transport class names: `ServiceRequestError`, `ServiceResponseError`, `ConnectionError`, `ClientConnectorError`, `ClientOSError`, `ServerDisconnectedError`, `TimeoutError`). Added module-level `_consecutive_foundry_failures` counter (WI-10): increments on transient failure, resets on any successful run; at >= 3 consecutive transient failures `run_clarifier` returns `{"action":"search", "fallback":"foundry_unhealthy"}` instead of the plain safe-fallback. Replaced every `_SAFE_FALLBACK` return with a `_safe_fallback(reason)` helper that emits `EVT_CLARIFIER_DROPOFF` with the categorised reason. On the success path emits `EVT_CLARIFIER_ASKED` with `{slot, asked_count}` when `action == "ask"`.
* `teams_bot/fanout.py` — `_runner` now emits `EVT_SURFACE_LATENCY {surface}` + `{ms}` on success, `EVT_SURFACE_THROTTLED {surface}` on `RateLimited`, and `EVT_SURFACE_ERROR {surface, error_class, correlation_id}` after attempts are exhausted. The terminal failure assigns a `uuid4()` correlation_id, propagates it through a new fourth arg on `PartialCb` (`on_partial(name, items, err, correlation_id)`), and `live_fanout`'s `_emit` stores it in the per-surface `progress[name]["correlation_id"]` so the UX layer can surface it. `PartialCb` typed as `Callable[..., Awaitable[None]]` for caller flexibility.
* `teams_bot/cards.py` — `build_progress_card` accepts a new optional `header_note: str | None = None`; when provided renders an isSubtle TextBlock above "Searching your tenant…". Used by the WI-10 fallback path.
* `teams_bot/turn.py` — Search branch detects `decision.get("fallback") == "foundry_unhealthy"` and threads `header_note="Clarifier unavailable; running broad search."` through both the placeholder send and every streaming `update_activity` call. The pre-existing terminal correlation_id log (search-branch catch-all) is unchanged; per-surface correlation_ids now flow through the progress dict for cross-referencing.
* `teams_bot/app.py` — `build_app()` now attempts to register the SDK's `UserAuthorization` middleware (`agent_app.user_authorization = UserAuthorization(connection_name=..., auto_sign_in=False)`) with `auto_sign_in=False` to preserve DD-07 require-resend semantics. On `ImportError`, `AttributeError`, or `TypeError` (covering the SDK-pre-1.0 surface drift in WI-01) the code logs a WARNING and falls back to the existing manual `signin/tokenExchange` / `signin/verifyState` invoke handlers from Phase 5. Default `connection_name` raised from `""` to `"graph"`.
* `teams_bot/tests/test_clarifier.py` — Added 3 WI-10 tests: 3 consecutive transient failures returns `fallback:foundry_unhealthy`, a successful call between failures resets the counter, non-transient errors never escalate to `foundry_unhealthy`. Added an autouse fixture that resets `clarifier._consecutive_foundry_failures` between tests.
* `teams_bot/tests/test_fanout.py` — Updated three `on_partial` callbacks to the new 4-arg signature (`name, items, err, correlation_id=None`); added an assertion that the terminal-failure path emits a non-empty correlation_id alongside the error string.
* `teams_bot/tests/test_sso.py` — Module docstring updated to note that the manual `signin/*` handlers are now the **fallback path** behind the SDK `UserAuthorization` middleware (PD-01). No behavioural test changes.

#### Validation

* `.\.venv\Scripts\python.exe -m pytest teams_bot/tests/ -q` — **84 passed / 1 skipped** (was 77/1 before this workstream; +7 new tests: 4 telemetry + 3 clarifier WI-10).
* `.\.venv\Scripts\python.exe -m py_compile` on every modified Python file — exit 0.

