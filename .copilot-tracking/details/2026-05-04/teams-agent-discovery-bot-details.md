<!-- markdownlint-disable-file -->
# Implementation Details: Microsoft Teams Bot for Tenant-Wide AI Agent Discovery

## Context Reference

Sources: .copilot-tracking/research/2026-05-04/teams-agent-discovery-bot-research.md and the six subagent docs under .copilot-tracking/research/subagents/2026-05-04/.

## Implementation Phase 1: Scaffolding and Project Skeleton

<!-- parallelizable: false -->

### Step 1.1: Scaffold Teams bot via Microsoft 365 Agents Toolkit

Run `atk new -c teams-agent -n agent-finder-bot -l python -i false` from the repo root. Move the generated `agent-finder-bot/` tree into `teams-bot/`. Keep ATK's `appPackage/`, `m365agentstoolkit.yml`, `env/`, and emitted `infra/` (the latter to be merged in Phase 6). Replace the default handler with our own (Phase 5).

Files:
* teams-bot/m365agentstoolkit.yml - ATK lifecycle (provision/deploy/publish hooks).
* teams-bot/appPackage/manifest.json - Teams app manifest; set `bots[0].botId` to the Entra app id (output of Phase 6).
* teams-bot/appPackage/color.png, outline.png - Teams app icons (placeholder ATK icons; replace before publish).
* teams-bot/env/.env.dev, env/.env.local - ATK env files.

Discrepancy references:
* Addresses: research selected approach (M365 Agents SDK + ATK).

Success criteria:
* `teams-bot/` exists with ATK skeleton committed.
* `atk validate` exits 0 against the manifest.

Context references:
* .copilot-tracking/research/subagents/2026-05-04/01-teams-bot-framework-research.md - ATK CLI commands.

Dependencies:
* `atk` CLI installed locally; Node 18+ (ATK runtime requirement).

### Step 1.2: Author `requirements.txt` and `Dockerfile`

Author `requirements.txt` per the research doc's Configuration Examples block. Author a multi-stage Python 3.12 `Dockerfile` aligned with repo's webapp-deployment skill: `python:3.12-slim` base, non-root user, `uv sync`, expose 3978, run `python start_server.py`.

Files:
* teams-bot/requirements.txt - exact pin set from research doc.
* teams-bot/Dockerfile - multi-stage; UAMI consumed at runtime via env var.
* teams-bot/.dockerignore - exclude `env/`, `.venv/`, `__pycache__`, `appPackage/build/`.

Success criteria:
* `docker build -t agent-finder-bot teams-bot/` succeeds locally.
* Image runs and binds to port 3978.

Context references:
* .github/skills/webapp-deployment/SKILL.md - Dockerfile + ACA conventions.

Dependencies:
* Step 1.1 completion.

### Step 1.3: Create empty module skeletons

Create one-line stubs for each module so subsequent parallel phases can import them without circulars. Each stub raises `NotImplementedError` from a placeholder function so the lint/import pass succeeds.

Files:
* teams-bot/app.py - module docstring only; populated in Phase 5.
* teams-bot/clarifier.py - `async def run_clarifier(*, user_text, prior): raise NotImplementedError`.
* teams-bot/obo.py - module docstring + `RESOURCES` constant only.
* teams-bot/fanout.py - module docstring + `SURFACE_CAPS` constant only.
* teams-bot/card_state.py - module docstring + `SecurityError` + `ALLOWED_FILTER_KEYS`.
* teams-bot/cards.py - module docstring; populated in Phase 4.
* teams-bot/sso.py - module docstring; populated in Phase 5 (Teams SSO consent + token-exchange handlers).
* teams-bot/surfaces/__init__.py - re-export the four `list_*_agents` functions when implemented.
* teams-bot/surfaces/foundry.py, copilot_studio.py, fabric.py, teams.py - stubs.
* teams-bot/start_server.py - module docstring; populated in Phase 5.

Success criteria:
* `python -c "import teams_bot.app, teams_bot.fanout, teams_bot.surfaces"` succeeds.
* `ruff check teams-bot/` passes (or repo-equivalent linter).

Dependencies:
* Steps 1.1-1.2 completion.

## Implementation Phase 2: Stateless Core (HMAC, OBO, Fan-out Runner)

<!-- parallelizable: true -->

### Step 2.1: Implement `card_state.py`

Implement `sign_state(state)` and `verify_state(payload)` per research doc. Use HMAC-SHA256 with key from `CARD_STATE_HMAC_KEY` env var. Enforce: 15-minute `ts` freshness window; allow-list of filter keys (`surface, capability, owner_or_team, data_domain, language`); silent failure (raise `SecurityError`, never echo reason in card output). Add unit tests covering: round-trip equality, tamper detection, expiry, disallowed filter keys.

Files:
* teams-bot/card_state.py - production implementation (~40 lines per research).
* teams-bot/tests/test_card_state.py - 4 tests minimum.

Discrepancy references:
* Addresses: DD-01 (HMAC over JWE), DR-02 (no oracle on verify failure).

Success criteria:
* All 4 unit tests pass.
* `verify_state` returns silently on success; raises `SecurityError` on any failure mode without revealing which one.

Context references:
* .copilot-tracking/research/subagents/2026-05-04/06-live-no-storage-architecture-research.md - HMAC pattern.

Dependencies:
* Phase 1 completion.

### Step 2.2: Implement `obo.py`

Implement `acquire_all(user_assertion)` returning a `dict[str, str]` mapping resource name → access token, computed in parallel via `asyncio.gather`. Use `msal.ConfidentialClientApplication` with **certificate** auth (`thumbprint` + `private_key`). At process startup, load the certificate from Key Vault as a PFX (Key Vault projects certificates as base64-PFX bytes, not PEM); split it into `private_key` PEM + `thumbprint` at runtime via `cryptography.hazmat.primitives.serialization.pkcs12.load_key_and_certificates`. Cache the parsed material in a module-level singleton. Raise `OboError` on first failure. MSAL token cache is in-memory only; do not persist.

Files:
* teams-bot/obo.py - `RESOURCES` dict + `_load_cert()` (PFX→PEM via `cryptography.pkcs12`) + `acquire_all` + `OboError`.
* teams-bot/tests/test_obo.py - mock `_cca.acquire_token_on_behalf_of` and `_load_cert`; verify parallelism and error propagation.

Discrepancy references:
* Addresses: DD-02 (certificate over client secret), DD-05 (PFX→PEM runtime split).

Success criteria:
* Five resources (`arm`, `graph`, `foundry`, `bap`, `fabric`) returned together.
* Failure on any one resource raises `OboError` and cancels siblings.

Context references:
* .copilot-tracking/research/subagents/2026-05-04/03-teams-sso-obo-auth-research.md.

Dependencies:
* Phase 1 completion.

### Step 2.3: Implement `fanout.py`

Implement `live_fanout(*, sso_token, filters, only_surfaces, on_partial_cb)` per research. Per-surface `asyncio.Semaphore` caps `{foundry: 8, power_platform: 4, fabric: 6, teams: 2}`. Per-call timeout 8 s; up to 2 retries on transient failure; honor `Retry-After` on 429 (`RateLimited` exception). Emit a partial via `on_partial_cb(progress, failed)` as each surface completes. Return `(merged_items, failed_surface_names)`.

Files:
* teams-bot/fanout.py - `_runner`, `live_fanout`, `RateLimited`.
* teams-bot/tests/test_fanout.py - mock surface fns; verify semaphore caps, partial callbacks, retry-on-429, `only_surfaces` selective rerun.

Success criteria:
* Selective `only_surfaces=["fabric"]` reruns only Fabric (drives the per-surface "Retry just X" UX).
* `failed_surfaces` accumulates names of any surface that exhausted retries.

Context references:
* .copilot-tracking/research/subagents/2026-05-04/06-live-no-storage-architecture-research.md - back-off algorithm.

Dependencies:
* Step 2.2 (imports `obo.acquire_all`).

### Step 2.4: Validate Phase 2

Run `ruff check teams-bot/` and `pytest teams-bot/tests/ -k "card_state or obo or fanout"`. Skip phase-level validation only if it conflicts with parallel sibling phases — Phase 2 is internally parallel but isolated from Phases 3-4 by file scope, so validation is safe.

Validation commands:
* `ruff check teams-bot/` - lint scope: bot only.
* `pytest teams-bot/tests/ -k "card_state or obo or fanout" -v` - unit tests.

## Implementation Phase 3: Surface Implementations

<!-- parallelizable: true -->

### Step 3.1: Implement `surfaces/foundry.py`

Implement `list_foundry_agents(arm_token, foundry_token, filters)`:
1. Query Azure Resource Graph for `Microsoft.CognitiveServices/accounts/projects` (and `MachineLearningServices/workspaces`) with the user's ARM token; collect project endpoints.
2. For each project, instantiate `azure.ai.projects.AgentsClient(project_endpoint, credential=StaticTokenCredential(foundry_token))` and call `list_agents()`.
3. Normalize each agent to the result row (`surface=foundry`, `id`, `name`, `description`, `owner` from `metadata` or `"—"`, `deepLink` to Foundry portal).

Files:
* teams-bot/surfaces/foundry.py - implementation + small `StaticTokenCredential` helper.
* teams-bot/tests/test_foundry_surface.py - mock ARG response + AgentsClient.

Success criteria:
* Returns merged rows from all reachable projects.
* Surface returns `[]` (not exception) when user has zero Foundry projects.

Context references:
* .copilot-tracking/research/subagents/2026-05-04/02-tenant-agent-inventory-research.md - ARG KQL + AgentsClient call.

Dependencies:
* Phase 2 completion (uses `RateLimited` from `fanout.py`).

### Step 3.2: Implement `surfaces/copilot_studio.py`

Implement `list_copilot_studio_agents(bap_token, filters)`:
1. `GET https://api.bap.microsoft.com/providers/Microsoft.BusinessAppPlatform/environments?api-version=2020-10-01` (the **user-scoped** endpoint — NOT `/scopes/admin/environments`, which would return environments outside the user's view and break the no-admin-paths design contract) with the user's BAP token.
2. For each environment, exchange BAP for a per-org Dataverse token (`{orgUrl}/.default`) via OBO at request time (lazy; not pre-acquired in `obo.acquire_all`).
3. `GET {orgUrl}/api/data/v9.2/bots?$select=botid,name,description,owneridname` per environment.
4. Normalize each bot row.

Files:
* teams-bot/surfaces/copilot_studio.py.
* teams-bot/tests/test_copilot_studio_surface.py.

Discrepancy references:
* Addresses: DR-01 (per-env Dataverse OBO is lazy because `orgUrl` is dynamic), DD-04 (user-scoped BAP endpoint, not admin scope).

Success criteria:
* Skips environments where Dataverse OBO is denied (insufficient PP role) without failing the surface as a whole.

Context references:
* .copilot-tracking/research/subagents/2026-05-04/02-tenant-agent-inventory-research.md.

Dependencies:
* Phase 2 completion.

### Step 3.3: Implement `surfaces/fabric.py`

Implement `list_fabric_agents(fabric_token, filters)` per research doc's Fabric example. Walk `/v1/workspaces`, then per-workspace `/v1/workspaces/{id}/items?type=DataAgent` and `?type=OperationsAgent`. Use `aiohttp.ClientSession`. Build deep link `https://app.fabric.microsoft.com/groups/{wsId}/dataagents/{itemId}`.

Files:
* teams-bot/surfaces/fabric.py - per research code skeleton.
* teams-bot/tests/test_fabric_surface.py.

Success criteria:
* Both `DataAgent` and `OperationsAgent` types appear in results.
* `AISkill` is not enumerated.

Context references:
* .copilot-tracking/research/subagents/2026-05-04/05-fabric-agents-inventory-research.md.

Dependencies:
* Phase 2 completion.

### Step 3.4: Implement `surfaces/teams.py`

Implement `list_teams_agents(graph_token, filters)`:
1. `GET /v1.0/appCatalogs/teamsApps?$filter=distributionMethod eq 'organization'&$expand=appDefinitions($expand=bot,declarativeCopilots)`.
2. `GET /v1.0/me/teamwork/installedApps?$expand=teamsApp,teamsAppDefinition` to filter to user-visible apps.
3. Intersect on `teamsApp.id`. Emit one row per declarative copilot or bot.

Files:
* teams-bot/surfaces/teams.py.
* teams-bot/tests/test_teams_surface.py.

Discrepancy references:
* Deviates: research notes `declarativeCopilots` expand may currently require `beta`; production code falls back to `beta` if `v1.0` returns 400.

Success criteria:
* Returns rows for both declarative and custom-engine agents.
* Apps installed only at tenant scope (not for the user) are excluded.

Context references:
* .copilot-tracking/research/subagents/2026-05-04/02-tenant-agent-inventory-research.md.

Dependencies:
* Phase 2 completion.

### Step 3.5: Validate per-surface modules

Validation commands:
* `pytest teams-bot/tests/test_*_surface.py -v` - run all four surface test modules.
* `ruff check teams-bot/surfaces/`.

## Implementation Phase 4: UX Layer (Cards + Clarifier)

<!-- parallelizable: true -->

### Step 4.1: Implement `cards.py`

Implement four builders, each returning an `Activity` (or `Attachment`) ready to send:
* `build_question_card(ask, *, filters, state)` - Adaptive Card 1.5 with `Input.ChoiceSet`, "I don't know — show all", "Skip — search now"; embeds `_state` HMAC blob in every action's `data`.
* `build_progress_card(progress_dict, *, state, message_id=None)` - placeholder + per-surface counters; supports update via `message_id`.
* `build_results_card(results, filters, failed_surfaces, *, state)` - grouped by surface with deep links; per-failed-surface "Retry just X" button (`verb="retrySurface"`).
* `build_error_card(correlation_id, *, state)` - terminal failure path.

All actions use `Action.Execute` with an `Action.Submit` `fallback`.

Files:
* teams-bot/cards.py - four builders.
* teams-bot/cards_templates/*.json - Adaptive Card 1.5 JSON templates.
* teams-bot/tests/test_cards.py - each builder produces a valid AC 1.5 JSON and round-trips state.

Success criteria:
* `verify_state(card.actions[0].data._state)` returns the state passed in.
* Card JSON validates against AC 1.5 schema.

Context references:
* .copilot-tracking/research/subagents/2026-05-04/04-guided-question-ux-research.md.

Dependencies:
* Step 2.1 (`sign_state`).

### Step 4.2: Implement `clarifier.py`

Implement `run_clarifier(*, user_text, prior)` returning `{filters, action, ask}` per the structured-output schema in the research doc. Invoke a Foundry agent (id from env `CLARIFIER_AGENT_ID`) with the user text and current `filters/asked` as inputs; pass the JSON schema as `response_format`. No chat history is preserved server-side.

Files:
* teams-bot/clarifier.py.
* teams-bot/clarifier_schema.json - JSON schema (excerpt in research doc).
* teams-bot/clarifier_instructions.md - system prompt copy verbatim.
* teams-bot/tests/test_clarifier.py - mock Foundry response; verify `action="search"` after 2 questions; verify `asked` is honored.

Success criteria:
* Never asks for a slot already in `prior["asked"]`.
* Caps at 2 questions; `force_search` short-circuits.

Context references:
* .copilot-tracking/research/subagents/2026-05-04/04-guided-question-ux-research.md.

Dependencies:
* Foundry project provisioned (Step 4.3 may run in parallel).

### Step 4.3: Provision Foundry clarifier agent

Use the existing `microsoft-foundry` skill to create the clarifier agent in the Foundry project. Apply the system prompt from `clarifier_instructions.md` and bind `clarifier_schema.json` as the structured-output schema. Capture the agent id and store it as a Bicep parameter / Container App env var `CLARIFIER_AGENT_ID`.

Files:
* infra/teams-bot/main.bicep - parameter `clarifierAgentId` (added in Phase 6).
* env/.env.dev - `CLARIFIER_AGENT_ID=...`.

Success criteria:
* `az ai agent show --id $CLARIFIER_AGENT_ID` returns the agent definition.
* Smoke test: `python -m teams_bot.clarifier "find me an HR onboarding agent"` returns valid schema-compliant JSON.

Dependencies:
* Foundry project exists; UAMI has `Azure AI User` on it.

## Implementation Phase 5: Bot Wiring and SSO Middleware

<!-- parallelizable: false -->

### Step 5.1: Implement `sso.py` — Teams SSO consent flow

Implement Teams SSO using the M365 Agents SDK `UserAuthorization` middleware (preferred path per research). The middleware drives:
* OAuthCard prompt issuance when no cached user token exists.
* `signin/tokenExchange` invoke handler to exchange the Teams-issued SSO token for a user assertion bound to the bot's Entra app.
* `signin/verifyState` invoke handler for clients that fall back to the magic-code flow.
* In-memory token cache keyed by `aad_object_id` (no persistence; cleared on process restart).

The middleware uses the Bot Service OAuth Connection named by env `AAD_CONNECTION_NAME` (provisioned in Phase 6.2). On successful exchange, the user assertion is stashed at `context.turn_state["sso_token"]` for `_run_turn` to consume. **SSO continuation is require-resend, not silent-resume**: when no cached token exists, the middleware short-circuits with an OAuthCard whose body reads "Sign in to search your tenant for AI agents. After signing in, please re-send your question." The original activity is NOT buffered in `MemoryStorage` (preserves DD-03 and the no-storage contract). After `signin/tokenExchange` populates the in-memory token cache, the middleware acknowledges the invoke and waits for the user's next message activity — there is no automatic replay.

Files:
* teams-bot/sso.py - `UserAuthorization` configuration + signin invoke handlers + token-cache helper.
* teams-bot/tests/test_sso.py - unit-test the cache helper; integration of the middleware is exercised in Phase 7.

Discrepancy references:
* Addresses: DR-05 (SSO consent flow), DR-06 (`sso.py` module).

Success criteria:
* First user activity without a cached token returns an OAuthCard with the explicit "please re-send your question" prompt text.
* `signin/tokenExchange` populates `context.turn_state["sso_token"]` and acknowledges the invoke; does NOT replay the original activity.
* Subsequent message activities (the user's re-sent question) reuse the cached assertion until expiry.

Context references:
* .copilot-tracking/research/2026-05-04/teams-agent-discovery-bot-research.md - SSO/OBO sections.
* .copilot-tracking/research/subagents/2026-05-04/03-teams-sso-obo-auth-research.md.

Dependencies:
* Bot Service OAuth Connection named `AAD_CONNECTION_NAME` exists (provisioned in Phase 6.1/6.2).

### Step 5.2: Implement `app.py`

Implement `_run_turn`, the message handler, and a **generic** `@AGENT_APP.activity("invoke")` handler that branches on `context.activity.name`:
* `"adaptiveCard/action"` → extract payload from `activity.value.action.data` and call `_run_turn`.
* `"signin/tokenExchange"` / `"signin/verifyState"` → delegate to the `UserAuthorization` middleware from `sso.py`.

Do NOT use the `@AGENT_APP.adaptive_card_invoke` alias — it varies across SDK versions and would not co-route the signin invokes. The generic decorator is forward-compatible and is the only form that lets one handler service all three invoke names.

Wire: SSO assertion fetched (via middleware) → HMAC verify card state → clarifier → ask vs. search decision (≤2 cap) → parallel OBO → semaphored fan-out with `on_partial` streaming → final results card. Use `MemoryStorage()` only because the SDK requires a storage instance; never read it back.

Files:
* teams-bot/app.py - production handler (~80 lines per research).

Discrepancy references:
* Addresses: DD-06 (generic `@AGENT_APP.activity("invoke")` over `adaptive_card_invoke` alias).

Success criteria:
* Both `message` (legacy `Action.Submit`) and `invoke` (`adaptiveCard/action`) paths route through the same `_run_turn`.
* `signin/*` invokes are handled by the SSO middleware without ever entering `_run_turn`.
* `verify_state` failure starts fresh; never raises to the user.

Context references:
* Research doc Complete Examples section.

Dependencies:
* Step 5.1; Phases 2, 3, and 4 complete.

### Step 5.3: Implement `start_server.py`

aiohttp app with:
* JWT validation middleware accepting `<clientId>` and `api://<clientId>` audiences (per repo skill).
* Startup hook: fetch `CARD_STATE_HMAC_KEY` from Key Vault using `ChainedTokenCredential` in dev / `ManagedIdentityCredential(client_id=UAMI_CLIENT_ID)` in prod (NOT `DefaultAzureCredential`).
* Startup hook: fetch the OBO certificate (PFX) from Key Vault and call `obo._load_cert()` once.
* Mount `AGENT_APP` at `/api/messages`.
* Health probe at `/healthz`.

Files:
* teams-bot/start_server.py.
* teams-bot/auth_middleware.py - JWT middleware, ports patterns from `.github/skills/troubleshooting-authentication/SKILL.md`.

Success criteria:
* Local `python start_server.py` boots without Key Vault (uses env var fallback for dev).
* `/healthz` returns 200.

Context references:
* .github/skills/troubleshooting-authentication/SKILL.md.

Dependencies:
* Steps 5.1–5.2 completion.

### Step 5.4: Wire streaming + retry verbs end-to-end

Verify:
* `typing` activity sent on every turn before the placeholder card.
* Placeholder activity id captured; subsequent partials use `update_activity(id=...)`.
* `verb="retrySurface"` re-runs only the named surface (`only_surfaces=[surface]`).
* `failedSurfaces` flows back into the next card's signed state.

Files:
* teams-bot/app.py - additional wiring; no new modules.
* teams-bot/tests/test_app_e2e.py - in-process activity simulator.

Success criteria:
* End-to-end test produces: typing → placeholder → ≥1 partial update → final results card, all with valid HMAC state.
* Tampered `_state` causes silent reset; `build_error_card` includes an App Insights `operation_Id` correlation field.

Dependencies:
* Steps 5.1–5.3 complete.

## Implementation Phase 6: Infrastructure (Bicep) and Deployment

<!-- parallelizable: false -->

### Step 6.1: Author `infra/teams-bot/main.bicep`

Resources:
* `Microsoft.ManagedIdentity/userAssignedIdentities` - bot UAMI.
* `Microsoft.App/containerApps` - `ca-agent-finder-bot`, image from existing ACR, env vars (`UAMI_CLIENT_ID`, `BOT_APP_ID`, `TENANT_ID`, `CLARIFIER_AGENT_ID`, `AAD_CONNECTION_NAME`), secret refs to `CARD_STATE_HMAC_KEY` and `OBO_CERT_PFX` (base64-PFX) from Key Vault.
* `Microsoft.BotService/botServices` - `kind: 'azurebot'` linked to the Entra app, `endpoint: https://{caFqdn}/api/messages`, MS Teams channel enabled, OAuth Connection named `AAD_CONNECTION_NAME` ("Azure Active Directory v2") with scope `User.Read access_as_user` pointing at the bot's Entra app.
* `Microsoft.KeyVault/vaults/secrets` - `CARD_STATE_HMAC_KEY` (random 32-byte base64; generated by deploy script and passed as Bicep parameter).
* `Microsoft.KeyVault/vaults/certificates` - `OBO_SIGNING_CERT` (Key Vault-managed certificate; PFX consumed at runtime).
* Role assignment: `Key Vault Secrets User` and `Key Vault Certificate User` on the bot UAMI scoped to the Key Vault.
* Role assignment: `AcrPull` on the bot UAMI scoped to the existing ACR.

Files:
* infra/teams-bot/main.bicep - module entry.
* infra/teams-bot/modules/containerapp.bicep, botservice.bicep, identity.bicep, keyvault-secret.bicep.
* infra/teams-bot/main.bicepparam - environment-specific parameters (dev/prod).

Discrepancy references:
* Addresses: repo conventions (Bicep + UAMI + Key Vault).

Success criteria:
* `az deployment group what-if` produces no destructive changes against existing infra.
* `bicep build` exits 0.

Context references:
* .github/skills/writing-bicep-templates/SKILL.md.

Dependencies:
* Phases 1-5 complete (image to push must exist).

### Step 6.2: Configure Entra app

Provision a single-tenant Entra app for the bot:
* Expose API: `api://<clientId>/access_as_user`, with delegated permission `access_as_user`.
* Required delegated API permissions:
  * Microsoft Graph: `User.Read`, `AppCatalog.Read.All`, `TeamsAppInstallation.ReadForUser`.
  * Azure Service Management: `user_impersonation`.
  * Azure AI (`https://ai.azure.com/`): `user_impersonation`.
  * Power Platform BAP: `https://api.bap.microsoft.com/.default` (granted to the app).
  * Microsoft Fabric: `Workspace.Read.All`.
  * Dataverse: dynamic per-org `{orgUrl}/.default` at runtime.
* Upload signing certificate's public key (private key remains in Key Vault).
* Grant tenant admin consent.

Files:
* scripts/provision-entra-app.ps1 - thin wrapper around `az ad app create` / `az ad app permission add` (idempotent).

Success criteria:
* `az ad app show --id $BOT_APP_ID` lists all required scopes with admin consent granted.

Dependencies:
* Tenant admin consent rights.

### Step 6.3: Author deployment script and finalize ATK pipeline

Author `scripts/deploy-teams-bot.ps1` mirroring repo's existing `deploy-mcp-server.ps1`: build Docker image → `az acr login` → `docker push` → `az deployment group create` against `infra/teams-bot/` → `atk publish` for the Teams app package. Generate the HMAC key once per environment via `[Convert]::ToBase64String([byte[]] @(1..32 | ForEach-Object { Get-Random -Maximum 256 }))` and pass it as a Bicep parameter (deploy script never echoes it).

Files:
* scripts/deploy-teams-bot.ps1.
* teams-bot/m365agentstoolkit.yml - ensure `provision` stage references our Bicep, not ATK's default.

Success criteria:
* `./scripts/deploy-teams-bot.ps1 -Environment dev` succeeds end-to-end.
* Teams app is sideloadable by an admin user.

Dependencies:
* Steps 6.1-6.2 complete.

## Implementation Phase 7: Validation

<!-- parallelizable: false -->

### Step 7.1: Run full project validation

Validation commands:
* `ruff check teams-bot/` - full lint.
* `pytest teams-bot/tests/ -v` - full test suite.
* `bicep build infra/teams-bot/main.bicep` - infra syntax.
* `docker build -t agent-finder-bot teams-bot/` - image build.

### Step 7.2: Local smoke test in Agents Playground

Run `atk dev start` (Agents Playground); paste a sample query "find me an HR onboarding agent". Verify:
* SSO consent: first turn issues an OAuthCard with "please re-send your question" prompt; after sign-in, the user re-sends the original message and the search runs (no auto-replay).
* Clarifier asks at most one follow-up question.
* "Skip — search now" short-circuits to fan-out.
* Mocked surface adapters return results streaming via `messageUpdate`.
* HMAC tampering on the `_state` payload causes a silent reset (no error to user).

### Step 7.3: Deploy to dev ACA and Teams sideload

Run `scripts/deploy-teams-bot.ps1 -Environment dev`. Sideload the ATK-built Teams app package to a dev tenant. From a Teams client:
* Sign in via SSO; verify OBO acquires all five tokens.
* Issue a query; verify per-surface results from at least Foundry and Teams (Fabric/CS optional in dev tenant).
* Force a 429 by spamming refines; verify `Retry-After` is honored and the surface eventually completes.

### Step 7.4: Measure latency budget

From App Insights, query 50+ dev-tenant turns and confirm:
* First-paint (`messageUpdate` placeholder → first partial) P50 < 1 s.
* End-to-end (user message → final results card) P95 < 4 s.

If either misses budget, file a follow-on (WI-07/WI-08) rather than tuning inline.

### Step 7.5: Triage residual issues

Apply minor fixes (lint, missing `__init__.py`, env var typos) inline. For non-trivial findings (latency over budget, intermittent OBO failures, schema drift), file follow-on items in the Planning Log's Suggested Follow-On Work and surface them to the user with recommended next planning cycle.

## Dependencies

* `atk` CLI (Microsoft 365 Agents Toolkit), Node 18+, Python 3.12, `uv`, Docker, Azure CLI, Bicep.

## Success Criteria

* All Phase 7 validation steps pass.
* No critical or major Plan Validator findings remain.
* Deployment script succeeds against dev environment.
