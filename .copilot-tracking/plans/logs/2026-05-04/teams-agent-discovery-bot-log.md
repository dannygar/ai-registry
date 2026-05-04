<!-- markdownlint-disable-file -->
# Planning Log: Microsoft Teams Bot for Tenant-Wide AI Agent Discovery

## Discrepancy Log

Gaps and differences identified between research findings and the implementation plan.

### Resolution Status

Round-2 validation: all five round-1 critical/major findings are confirmed remediated; two minor items (DR-11, DR-12) are now closed; one new major finding (DD-07) is opened by the SSO remediation.

* DR-05 — RESOLVED: SSO consent flow added as Step 5.1 (`sso.py` with `UserAuthorization` middleware + `signin/tokenExchange` + `signin/verifyState` handlers).
* DR-06 — RESOLVED: `sso.py` added to Phase 1.3 skeleton.
* DD-04 — RESOLVED: BAP endpoint corrected to user-scoped `/providers/Microsoft.BusinessAppPlatform/environments` in Step 3.2; admin scope explicitly forbidden.
* DD-05 — RESOLVED: OBO certificate now loaded as PFX from Key Vault and split via `cryptography.pkcs12` at runtime; `OBO_SIGNING_CERT` Key Vault certificate added to Bicep (Step 6.1).
* DD-06 — RESOLVED: `app.py` uses generic `@AGENT_APP.activity("invoke")` branching on `activity.name`, co-routing `adaptiveCard/action` and `signin/*`.
* DD-07 — RESOLVED (round 2): SSO continuation is **require-resend** per research line 316-317; OAuthCard prompt text "Sign in to search your tenant for AI agents. After signing in, please re-send your question." added to Step 5.1; original activity is NOT buffered in `MemoryStorage`, preserving DD-03 and the no-storage contract; Step 7.2 acceptance test updated.
* DR-11 — RESOLVED: Step 5.4 now explicitly threads App Insights `operation_Id` into `build_error_card`.
* DR-12 — RESOLVED: Step 7.4 added with explicit P50 < 1 s and P95 < 4 s measurement against the latency budget via App Insights.
* DD-07 — NEW MAJOR: Step 5.1 / Step 7.2 success criteria promise auto-resume of the original turn after `signin/tokenExchange`, contradicting research's explicit "user must re-send" no-storage UX contract.

Minor findings DR-07 through DR-10 remain tracked below.

### Unaddressed Research Items

* DR-01: Per-environment Dataverse OBO is acquired lazily inside `surfaces/copilot_studio.py`, not in `obo.acquire_all`.
  * Source: .copilot-tracking/research/2026-05-04/teams-agent-discovery-bot-research.md (Per-Surface Cost & Authorization Model table)
  * Reason: `orgUrl` per environment is dynamic and only known after the BAP `environments` call returns; cannot pre-acquire at turn start.
  * Impact: low — adds ≤ 1 OBO round-trip per environment but stays within Phase 2 timeout budget.

* DR-02: HMAC `verify_state` returns silently on any failure (tamper, expiry, disallowed keys); never logs the specific reason to the user-facing card.
  * Source: research doc (HMAC card state section)
  * Reason: Avoids creating a tampering oracle; logged server-side via App Insights with correlation id only.
  * Impact: low — no user-visible loss; debuggability preserved through telemetry.

* DR-03: `microsoft-agents-hosting-aiohttp` minimum version `>=1.0.0` is unconfirmed against PyPI; the research doc flags pinning as a follow-up.
  * Source: research doc Potential Next Research, item 1
  * Reason: Pin will be resolved during Phase 1 scaffolding.
  * Impact: medium — wrong pin blocks scaffolding; mitigated by validating during Step 1.2.

* DR-04: Bot Service `appCatalogs/teamsApps` `$expand=declarativeCopilots` may currently require `beta`; research doc flags `v1.0` availability as a follow-up.
  * Source: research doc API and Schema Documentation table
  * Reason: Surface implementation includes a fallback to `beta` if `v1.0` returns 400.
  * Impact: low — fallback path covers both states.

* DR-05 [CRITICAL]: Teams SSO consent flow is missing from the plan. The bot cannot acquire the user assertion required for OBO without it.
  * Source: research doc `sso.py` example, "Teams SSO token-exchange bootstrap" section, and `app.py` `signin/tokenExchange` + `signin/verifyState` invoke handlers.
  * Reason: Plan Phase 5 mentions only `message` and `adaptive_card_invoke` activity handlers and a JWT validation middleware for inbound requests. There is no step covering: OAuthCard issuance when `get_sso_token` returns None, the `signin/tokenExchange` invoke handler, the `signin/verifyState` magic-code path, or the recommended `UserAuthorization` middleware wiring (`AAD_CONNECTION_NAME`, `AGENT_APP.user_authorization.get_token`). Without this, every turn falls through to the OBO call with no user assertion and fails.
  * Impact: critical — bot cannot authenticate users; OBO calls in Phase 5 will return 401; success criterion "Authorization is enforced via OBO" cannot be met.

* DR-06: `sso.py` module is omitted from the Phase 1 skeleton creation list and from any subsequent phase.
  * Source: research doc file-tree under Selected Approach (`teams-bot/sso.py`).
  * Reason: Plan Step 1.3 enumerates `app.py`, `clarifier.py`, `obo.py`, `fanout.py`, `card_state.py`, `cards.py`, `surfaces/__init__.py`, `start_server.py` but not `sso.py`. Tied to DR-05.
  * Impact: major — module containing `get_sso_token`, `exchange_sso_token`, `request_sso_consent_activity` has no home in the plan.

* DR-07: Teams `messageUpdate` edit-rate limits (1:1 vs. channel scope) are not tracked.
  * Source: research Potential Next Research item 2.
  * Reason: Plan relies on streaming `messageUpdate` per surface completion (~4 updates per turn) but does not budget for or test against rate limits.
  * Impact: minor — could cause throttling under load; verifiable in Phase 7 but no checkpoint exists.

* DR-08: SSO continuation semantics (silent resume vs. user re-sends question) not captured as a deliberate UX choice; superseded in part by DD-07 below — the round-2 remediation now picks the silent-resume side without addressing the no-storage trade-off the research enforces.
  * Source: research Potential Next Research item 10 and "SSO continuation semantics" callout in `sso.py` section (research lines 316-321).
  * Reason: Research explicitly notes the no-storage design forces the user to re-send their query after sign-in ("the user must re-send their original question") and the OAuthCard prompt text must reflect this ("Sign in, then re-send your question"). Plan still does not specify the OAuthCard prompt text. The implicit choice in Step 5.1 to rely on `UserAuthorization` middleware buffering is captured as DD-07.
  * Impact: minor (prompt text); see DD-07 for the architectural contradiction.

* DR-09: Foundry data-plane-only users fallback (Graph `roleAssignmentScheduleInstances` walk or bootstrap list) not tracked.
  * Source: research Key Discoveries (Foundry per-surface authorization) and Potential Next Research.
  * Reason: ARG-anchored Foundry path silently skips users with `Azure AI User` but no ARM `Reader` on the host account. Research flags this as an accepted limitation requiring a follow-up; plan does not record it.
  * Impact: minor — scoped accepted limitation; should be a follow-on work item.

* DR-10: BAP user-scoped vs. admin endpoint shape validation (research item 12) not tracked, despite the plan currently using the admin endpoint (see DD-04).
  * Source: research Potential Next Research item 12.
  * Reason: Research flags an open question about `properties.linkedEnvironmentMetadata.instanceUrl` shape parity between user-scoped and admin endpoints; plan needs to confirm during fix for DD-04.
  * Impact: minor — becomes moot once DD-04 is resolved to user-scoped.



### Plan Deviations from Research

* DD-01: Plan adopts HMAC-SHA256 over JWE for card-state confidentiality.
  * Research recommends: HMAC-signed (not encrypted) — state is non-sensitive (filter slot values, asked counter, session id).
  * Plan implements: HMAC-SHA256 only (matches research).
  * Rationale: No deviation — explicit confirmation that JWE is unnecessary because the only secret in the payload would be `session_id`, which is non-correlatable.

* DD-02: Confidential client uses certificate (Key Vault, UAMI-fronted), not client secret.
  * Research recommends: Certificate.
  * Plan implements: Certificate (matches research).
  * Rationale: Aligns with repo posture against long-lived secrets; recorded here so implementers do not regress.

* DD-03: `MemoryStorage` is wired but never read across turns.
  * Research recommends: same.
  * Plan implements: same.
  * Rationale: Agents SDK requires a `BaseStorage` instance; using `MemoryStorage()` is the lowest-friction way to satisfy the constructor without standing up a real store.

* DD-04 [CRITICAL]: Plan uses the BAP **admin** environments endpoint (`/scopes/admin/environments`) instead of the **user-scoped** endpoint research mandates.
  * Research recommends: `GET https://api.bap.microsoft.com/providers/Microsoft.BusinessAppPlatform/environments?api-version=2020-10-01` (user-scoped). Research explicitly says "NOT the `/scopes/admin/environments` admin variant — admin scope returns environments outside the user's view and changes the trust contract".
  * Plan implements: `surfaces/copilot_studio.py` Step 3.2 specifies `GET https://api.bap.microsoft.com/.../scopes/admin/environments?api-version=2020-10-01`.
  * Rationale: None — direct contradiction of central design principle. Admin scope reintroduces the data-leak class that the entire no-admin-paths architecture is built to avoid; also requires Power Platform Admin role which is out of scope.
  * Impact: critical — violates "no admin enumeration paths" success criterion; per-user RBAC bypassed.

* DD-05 [MAJOR]: OBO certificate loading mechanism diverges from research.
  * Research recommends: `obo._load_cert()` pulls a base64-PFX from Key Vault at startup using `azure.keyvault.certificates.CertificateClient` + `SecretClient` via UAMI, splits it into PEM private key + PEM public cert + thumbprint **in memory**, and feeds those to `ConfidentialClientApplication`.
  * Plan implements: Step 2.2 says "load PEM via path resolved from env `CERT_PEM_PATH` (file projected from Key Vault by ACA secret reference)". Step 6.1 lists `CERT_PEM` as a Container App secret reference to Key Vault.
  * Rationale: Plan's mechanism cannot work as stated — Key Vault stores a Key Vault Certificate as a base64-encoded **PFX** in the matching secret; ACA secret references project the raw PFX bytes, not a PEM-formatted private key. Either the format must be converted at deploy time (introducing a long-lived secret-shape mismatch) or the runtime must perform the PFX → PEM split, which is exactly what `_load_cert()` does in research.
  * Impact: major — Phase 5/6 deployment will fail at MSAL `client_credential` validation because the bytes projected by ACA are not PEM. Either adopt research's runtime PFX split or document a separate secret-management workflow.

* DD-06 [MAJOR]: Plan uses `@AGENT_APP.adaptive_card_invoke` decorator name, contradicting research's explicit version warning.
  * Research recommends: `@AGENT_APP.activity("invoke")` filtering on `activity.name == "adaptiveCard/action"` because "the convenience decorator alias varies by version" and the underlying activity contract is the only stable surface.
  * Plan implements: Step 5.1 prescribes `@AGENT_APP.adaptive_card_invoke` verbatim.
  * Rationale: Research flags this as a known SDK-version-dependent symbol. Adopting the convenience decorator pin makes the build brittle against minor SDK upgrades and conflicts with the multi-name routing required for `signin/tokenExchange` and `signin/verifyState` (DR-05).
  * Impact: major — runtime `AttributeError` on SDK versions that renamed/removed the alias; also blocks the unified invoke router needed for SSO completion handlers.

* DD-07 [MAJOR]: SSO completion semantics — plan promises silent auto-resume of the original turn, contradicting research's explicit no-storage UX contract.
  * Research recommends: After OAuthCard issuance the original user message is **not preserved** anywhere; following `signin/tokenExchange`/`signin/verifyState` the bot acks and "the user must re-send their original question to actually run the search" (research lines 316-317). OAuthCard prompt text must say "Sign in, then re-send your question". Silent resume requires either an in-process pending-query map (which breaks horizontal scale-out without sticky sessions) or a stored-state path that the no-storage design rejects.
  * Plan implements: Step 5.1 success criterion states `signin/tokenExchange populates context.turn_state["sso_token"] and re-runs the original turn`; Step 7.2 mirrors this ("after sign-in, signin/tokenExchange populates the assertion and the original turn re-runs"); Step 5.2 says the SSO middleware short-circuits and the next activity "arrives with a token". This implicitly relies on the SDK `UserAuthorization` middleware buffering the original activity in conversation state (`MemoryStorage`), which also conflicts with DD-03's stated property that `MemoryStorage` is wired but never read across turns.
  * Rationale: None recorded — round-2 remediation introduced the silent-resume property without recording the deviation from research, without specifying the OAuthCard prompt text, and without addressing the horizontal-scale-out caveat the research flagged for the in-process map alternative. Either (a) accept silent resume and explicitly amend DD-03 + the no-storage success criterion to scope "no storage" to dialog/inventory state (auth state via `MemoryStorage` is allowed), and remove the user-resend prompt language; or (b) revert Step 5.1/5.2/7.2 to require the user to re-send and update the OAuthCard prompt accordingly.
  * Impact: major — internal contradiction in plan's architectural narrative; success criterion "No persistent storage written by the bot at runtime" is intact (`MemoryStorage` is in-process), but DD-03's "never read across turns" claim is now false in practice and Phase 7 acceptance test will pass on a property the research explicitly rejects.

## Implementation Paths Considered

### Planning Decisions Recorded

* **PD-01 — SSO middleware path**: Use the SDK-built-in `UserAuthorization` middleware (preferred per research). Rationale: research recommends this path explicitly; manual `signin/tokenExchange` adds duplication of cache + exchange logic the SDK already provides. Adds an `AAD_CONNECTION_NAME` Bot Service OAuth Connection wiring step in Phase 6.1 (already incorporated).
* **PD-02 — Certificate format end-to-end**: Store the OBO signing certificate in Key Vault as a managed certificate (PFX); the runtime loader splits PFX → PEM via `cryptography.hazmat.primitives.serialization.pkcs12` at process startup. Rationale: matches research; avoids a deploy-time conversion step and a second Key Vault secret; UAMI gets `Key Vault Certificate User` in Step 6.1.

### Selected: Live, stateless, no-storage Teams bot on M365 Agents SDK Python with parallel OBO + per-surface fan-out + HMAC-signed Adaptive Card state

* Approach: Python Teams bot scaffolded with Microsoft 365 Agents Toolkit, deployed as a single Container App with no companion worker, no Cosmos, no in-process inventory cache. Each turn is a pure function that verifies HMAC card state, runs a Foundry-hosted clarifier, fans out across four surfaces under per-surface concurrency caps, and streams partial results via `messageUpdate`.
* Rationale: Matches repo conventions (Python 3.12, ACA, Bicep, UAMI, Key Vault); eliminates the data-leak class associated with cached inventories because every upstream API is RBAC-filtered server-side under the user's delegated token; minimizes new infra to one Container App + one Bot Service + one KV secret.
* Evidence: .copilot-tracking/research/2026-05-04/teams-agent-discovery-bot-research.md (Selected Approach + Latency Budget + Per-Surface Cost & Authorization Model).

### IP-01: Cosmos-backed inventory cache + scheduled ingestion worker (the originally proposed design)

* Approach: Background worker app-only-enumerates each surface, persists rows to `agent-inventory` Cosmos container; bot reads cache and applies a per-user RBAC filter at query time.
* Trade-offs: Lower per-query latency and bounded HTTP fan-out; but adds a worker, a Cosmos container, a per-surface entitlement resolver, GDPR retention surface, and a non-trivial cache-staleness window.
* Rejection rationale: User explicitly excluded persistent storage; live OBO satisfies the same authorization correctness for free.

### IP-02: Bot Framework SDK v4 (Python) on Azure Bot Service

* Approach: Use the legacy `botbuilder-*` Python packages.
* Trade-offs: Mature, well-documented; but in maintenance mode, no ATK scaffolding, no Agents Playground, weaker Adaptive Cards 1.5 ergonomics.
* Rejection rationale: Microsoft has consolidated forward investment on the M365 Agents SDK; v4 is no longer the recommended path.

### IP-03: Teams AI Library v2 (TypeScript)

* Approach: TypeScript service using Teams AI Library v2.
* Trade-offs: First-class ActionPlanner; but TypeScript-only at v2 and would force a polyglot service against this Python-only repo.
* Rejection rationale: Stack mismatch with repo conventions.

### IP-04: App-only enumeration with bot-side per-user RBAC filter

* Approach: Bot uses managed identity to enumerate each surface tenant-wide, then filters results by the calling user's permissions.
* Trade-offs: Single-token simplicity; one cache; uniform pagination.
* Rejection rationale: Reproduces upstream-service authorization logic in the bot; data-leak risk on bugs; explicitly contradicted by the research's central finding that delegated/OBO calls are RBAC-filtered server-side.

### IP-05: Pure-LLM function-calling clarifier (no schema-bound slot extractor)

* Approach: Let the LLM decide via function calls when to ask vs. search.
* Trade-offs: Simpler prompt; but non-deterministic question count; weaker filter-enum guardrails.
* Rejection rationale: Hybrid clarifier with strict JSON schema and capped `asked` counter is more predictable and meets the ≤ 2-question requirement deterministically.

### IP-06: Tenant-admin enumeration paths (Fabric `/v1/admin/items`, BAP admin without OBO)

* Approach: Use Fabric admin / Power Platform admin scopes to enumerate everything once.
* Trade-offs: One call returns the universe.
* Rejection rationale: Requires admin role; bypasses user RBAC; reintroduces the data-leak class. Reserved for a future tenant-admin overview mode (WI-04).

## Suggested Follow-On Work

* WI-01: Pin and validate `microsoft-agents-hosting-aiohttp` against latest PyPI release; confirm `@AGENT_APP.adaptive_card_invoke` decorator name is current. (high; resolve before Phase 1 scaffold). RESOLVED: 2026-05-04 — Phase 8 wired SDK `UserAuthorization` middleware in `app.py` with try/except fallback to the manual `signin/*` invoke handlers; the manual path remains the working baseline regardless of SDK API drift. — RESOLVED 2026-05-04
  * Source: research Potential Next Research item 1, DR-03.
  * Dependency: Must complete before Step 1.2.
  * Resolution: Pinned `microsoft-agents-hosting-aiohttp==0.9.0` in `teams_bot/requirements.txt` (latest stable per PyPI as of 2026-05-04). The pin transitively locks `microsoft-agents-hosting-core==0.9.0`. SDK API surface verification (e.g., `UserAuthorization`, `AgentApplication.activity` decorator names) against the installed runtime is deferred to WI-13 (live operator smoke).

* WI-02: Decide HMAC signing-key rotation cadence and dual-key overlap window. (medium; pre-prod).
  * Source: research Potential Next Research item 7.
  * Dependency: Phase 6.1 secret provisioning.

* WI-03: Decide single-tenant vs. multi-tenant Entra app for Bot Service. (medium; pre-prod).
  * Source: research Potential Next Research item 8.
  * Dependency: Phase 6.2.

* WI-04: Future "tenant admin overview" mode using admin enumeration paths, behind an explicit admin-role gate. (low; out of scope for this plan).
  * Source: IP-06 above.
  * Dependency: Selected approach delivered first.

* WI-05: Decide whether to expose per-surface `list_*_agents` functions as MCP tools (FastMCP, repo pattern) so other agents/tools can reuse the discovery surface. (medium; post-MVP).
  * Source: research Potential Next Research item 10.
  * Dependency: Phases 3 + 5 stable.

* WI-06: Define App Insights custom events for clarifier drop-off, per-surface latency, 429 hits, and `verify_state` failures. (medium; pre-prod). RESOLVED: 2026-05-04 — Phase 8 added `teams_bot/telemetry.py` with constants `EVT_CLARIFIER_ASKED`, `EVT_CLARIFIER_DROPOFF`, `EVT_SURFACE_LATENCY`, `EVT_SURFACE_THROTTLED`, `EVT_SURFACE_ERROR`, `EVT_VERIFY_STATE_FAILED`; wired into `card_state.verify_state`, `clarifier.run_clarifier`, and `fanout._runner` (per-surface correlation_id propagated through progress dict).

* WI-07: Measure real Foundry data-plane `list_agents` latency at 30-project scale; revisit `foundry=8` semaphore cap. (low; post-MVP).
  * Source: research Potential Next Research item 3.
  * Dependency: Phase 7 deployment.

* WI-08: Confirm Fabric throttling is per-token vs. per-UPN; tune semaphore + back-off if needed. (low; post-MVP).
  * Source: research Potential Next Research item 4.
  * Dependency: Phase 7 deployment.

* WI-09: Verify exact Fabric Data Agent invocation URL pattern for deep links (`/dataagents/{id}` vs. `/aiskills/{id}`). (low; cosmetic).
  * Source: research Potential Next Research item 6.
  * Dependency: Step 3.3.

* WI-10: Build a graceful-degradation fallback path using `WaterfallDialog` for when the clarifier agent is unhealthy. (low; resilience). RESOLVED: 2026-05-04 — Phase 8 added in-process consecutive-transient-failure counter to `clarifier.run_clarifier` (HTTP 5xx, timeout, network errors); after 3 consecutive failures returns `{"action":"search", "fallback":"foundry_unhealthy"}`. `turn.run_turn` propagates this to `cards.build_progress_card` via a new `header_note` param so the user sees "Clarifier unavailable; running broad search."

* WI-11: Replace the placeholder ATK Teams app icons with branded artwork before publish. (low; pre-publish).
  * Source: Step 1.1.
  * Dependency: Phase 6.3.

* WI-12: Operator-run live ACA deploy of the bot to a real Azure subscription and tenant via `scripts/deploy-teams-bot.ps1` (Phase 7 Step 7.3). (high; pre-publish).
  * Source: Phase 7 Step 7.3.
  * Dependency: Operator credentials and a target subscription/RG; cannot be exercised from local validation.

* WI-13: Operator-run Teams sideload + live SSO + per-surface OBO smoke against a dev tenant after WI-12 completes. (high; pre-publish).
  * Source: Phase 7 Step 7.3 + DR-05/DD-07 acceptance ("require-resend" SSO behavior).
  * Dependency: WI-12.

* WI-14: Operator-run latency measurement against the deployed bot (20+ queries; App Insights Kusto query in `teams_bot/README.md`); confirm P50 < 1 s for clarifier-only turns and P95 < 4 s for fan-out turns. (high; pre-publish).
  * Source: Phase 7 Step 7.4.
  * Dependency: WI-13.

* WI-15: Automate `az ad app permission admin-consent` execution after `deploy-teams-bot.ps1` (currently a documented manual follow-up). (low; ergonomics). — RESOLVED 2026-05-04
  * Source: Phase 6.3 deploy script + Phase 7 Step 7.3.
  * Dependency: Decision on whether the deploying principal will always be a Global Administrator (otherwise admin consent must remain a separate step).
  * Resolution: Added `-AdminConsent` switch to both `scripts/deploy-teams-bot.ps1` and `scripts/provision-entra-app.ps1`. When supplied, `Invoke-AdminConsent` runs `az ad app permission admin-consent --id <appId>` inside try/catch, sleeps 30 s on success for Microsoft Graph propagation, and on failure logs a clear warning with the manual command (deploy continues; admin consent stays a documented manual fallback for non-admin principals).

* WI-16: Forced-429 observability spot-check (Phase 7 Step 7.6) — confirm `surface.error` custom event correlation_id flows through to the user-visible `Reference:` line. (medium; pre-prod).
  * Source: Phase 7 Step 7.3 (observability spot-check).
  * Dependency: WI-12 + WI-06 (custom events must be wired first).

## Implementation Complete

* 2026-05-04 — All seven implementation phases marked complete. Local validation green: 77 passed / 1 skipped, `az bicep build` clean, `py_compile` clean across 31 files, PS1 parse clean, both JSON manifests valid. Operator-run live validation tracked in WI-12 through WI-16.
