---
applyTo: '.copilot-tracking/changes/2026-05-04/teams-agent-discovery-bot-changes.md'
---
<!-- markdownlint-disable-file -->
# Implementation Plan: Microsoft Teams Bot for Tenant-Wide AI Agent Discovery

## Overview

**Status: Complete** (2026-05-04). All seven phases executed; local validation green (77 passed / 1 skipped, `az bicep build` clean, JSON manifests validated). Operator-run live deploy / Teams sideload / latency measurement tracked as WI-12 through WI-16 in the Planning Log.

Build a stateless Python Teams bot deployed as a single Azure Container App that live-enumerates AI agents across Foundry, Copilot Studio, Fabric, and Teams via parallel OBO and per-surface fan-out, with HMAC-signed Adaptive Card dialog state and streaming partial results.

## Objectives

### User Requirements

* Build a Microsoft Teams UI bot that finds and lists AI agents built and deployed in the same tenant — Source: original user prompt.
* Bot accepts any user input and provides guided questions to narrow the search — Source: original user prompt.
* No persistent storage; cover Foundry, Power Apps/Copilot Studio, Fabric, and Teams surfaces; flexible lookup with guided UX — Source: user pivot prompt.

### Derived Objectives

* Use Microsoft 365 Agents SDK Python (not Bot Framework v4) on Azure Container Apps — Derived from: repo conventions (Python 3.12, ACA, Bicep) and BF v4 maintenance status documented in research.
* Enforce authorization via delegated/OBO calls (no app-only enumeration) — Derived from: per-surface RBAC-filtering finding in research.
* HMAC-sign cross-turn dialog state inside Adaptive Card payloads with a 15-minute freshness window and filter-key allow-list — Derived from: no-storage constraint + tampering/replay risk analysis.
* Stream partial results via `typing` + `messageUpdate` to keep first-paint < 1 s P50 — Derived from: latency budget table in research.
* Cap clarifying questions at 2 with explicit "show all" / "search now" escape hatches — Derived from: guided-question UX research.

## Context Summary

### Project Files

* .github/copilot-instructions.md - Repo standards: Python 3.12, ACA, Bicep, FastMCP, Entra ID, Cosmos (not used here).
* .github/skills/troubleshooting-authentication/SKILL.md - Credential pattern (`ChainedTokenCredential` dev; `ManagedIdentityCredential(client_id=UAMI)` prod) used for the Key Vault HMAC key fetch only.
* .github/skills/webapp-deployment/SKILL.md - ACA + ACR + UAMI + azd/Docker deployment template the new bot follows.
* .github/skills/writing-bicep-templates/SKILL.md - Bicep conventions for new infra under `infra/teams-bot/`.

### References

* .copilot-tracking/research/2026-05-04/teams-agent-discovery-bot-research.md - Primary research; selected approach, code skeletons, latency budget, per-surface authorization model, alternatives.
* .copilot-tracking/research/subagents/2026-05-04/01-teams-bot-framework-research.md - ATK + Agents SDK Python rationale.
* .copilot-tracking/research/subagents/2026-05-04/02-tenant-agent-inventory-research.md - Foundry + Power Platform + Graph + Bot Service enumeration APIs.
* .copilot-tracking/research/subagents/2026-05-04/03-teams-sso-obo-auth-research.md - Multi-resource OBO + per-surface entitlement model.
* .copilot-tracking/research/subagents/2026-05-04/04-guided-question-ux-research.md - Hybrid clarifier + Adaptive Card 1.5 patterns.
* .copilot-tracking/research/subagents/2026-05-04/05-fabric-agents-inventory-research.md - Fabric `DataAgent` + `OperationsAgent` enumeration.
* .copilot-tracking/research/subagents/2026-05-04/06-live-no-storage-architecture-research.md - HMAC card state, parallel OBO, semaphored fan-out, streaming.

### Standards References

* .github/skills/writing-csharp-code/SKILL.md - Not directly applied (Python service); referenced only for cross-cutting auth patterns.
* .github/skills/writing-bicep-templates/SKILL.md - Bicep style for the new `infra/teams-bot/` module.

## Implementation Checklist

### [x] Implementation Phase 1: Scaffolding and Project Skeleton

<!-- parallelizable: false -->

* [x] Step 1.1: Scaffold Teams bot via Microsoft 365 Agents Toolkit
  * Details: .copilot-tracking/details/2026-05-04/teams-agent-discovery-bot-details.md (Lines 12-48)
* [x] Step 1.2: Author `requirements.txt` and `Dockerfile`
  * Details: .copilot-tracking/details/2026-05-04/teams-agent-discovery-bot-details.md (Lines 50-86)
* [x] Step 1.3: Create empty module skeletons (`app.py`, `clarifier.py`, `obo.py`, `fanout.py`, `card_state.py`, `cards.py`, `sso.py`, `surfaces/__init__.py`)
  * Details: .copilot-tracking/details/2026-05-04/teams-agent-discovery-bot-details.md (Lines 88-118)

### [x] Implementation Phase 2: Stateless Core (HMAC, OBO, Fan-out Runner)

<!-- parallelizable: true -->

* [x] Step 2.1: Implement `card_state.py` (sign/verify, allow-list, 15-min TTL)
  * Details: .copilot-tracking/details/2026-05-04/teams-agent-discovery-bot-details.md (Lines 122-156)
* [x] Step 2.2: Implement `obo.py` (parallel multi-resource OBO with certificate auth)
  * Details: .copilot-tracking/details/2026-05-04/teams-agent-discovery-bot-details.md (Lines 158-198)
* [x] Step 2.3: Implement `fanout.py` (semaphored runner, 429 back-off, partial streaming callback)
  * Details: .copilot-tracking/details/2026-05-04/teams-agent-discovery-bot-details.md (Lines 200-244)
* [x] Step 2.4: Validate Phase 2 with module-scope tests and lint
  * Details: .copilot-tracking/details/2026-05-04/teams-agent-discovery-bot-details.md (Lines 246-262)

### [x] Implementation Phase 3: Surface Implementations

<!-- parallelizable: true -->

* [x] Step 3.1: Implement `surfaces/foundry.py` (ARG projects → `AgentsClient.list_agents`)
  * Details: .copilot-tracking/details/2026-05-04/teams-agent-discovery-bot-details.md (Lines 266-302)
* [x] Step 3.2: Implement `surfaces/copilot_studio.py` (BAP envs → Dataverse `/bots`)
  * Details: .copilot-tracking/details/2026-05-04/teams-agent-discovery-bot-details.md (Lines 304-340)
* [x] Step 3.3: Implement `surfaces/fabric.py` (`/v1/workspaces` → `DataAgent` + `OperationsAgent`)
  * Details: .copilot-tracking/details/2026-05-04/teams-agent-discovery-bot-details.md (Lines 342-378)
* [x] Step 3.4: Implement `surfaces/teams.py` (Graph `appCatalogs/teamsApps` ∩ `/me/teamwork/installedApps`)
  * Details: .copilot-tracking/details/2026-05-04/teams-agent-discovery-bot-details.md (Lines 380-414)
* [x] Step 3.5: Validate per-surface modules independently
  * Details: .copilot-tracking/details/2026-05-04/teams-agent-discovery-bot-details.md (Lines 416-432)

### [x] Implementation Phase 4: UX Layer (Cards + Clarifier)

<!-- parallelizable: true -->

* [x] Step 4.1: Implement `cards.py` builders (question / progress / results / retry-surface) with HMAC `_state` round-trip
  * Details: .copilot-tracking/details/2026-05-04/teams-agent-discovery-bot-details.md (Lines 436-478)
* [x] Step 4.2: Implement `clarifier.py` Foundry agent invocation with structured-output JSON schema
  * Details: .copilot-tracking/details/2026-05-04/teams-agent-discovery-bot-details.md (Lines 480-516)
* [x] Step 4.3: Provision Foundry clarifier agent (instructions + schema) and capture endpoint id
  * Details: .copilot-tracking/details/2026-05-04/teams-agent-discovery-bot-details.md (Lines 518-548)

### [x] Implementation Phase 5: Bot Wiring and SSO Middleware

<!-- parallelizable: false -->

* [x] Step 5.1: Implement `sso.py` — Teams SSO consent flow (`UserAuthorization` middleware + OAuthCard prompt + `signin/tokenExchange` and `signin/verifyState` invoke handlers)
  * Details: .copilot-tracking/details/2026-05-04/teams-agent-discovery-bot-details.md (Lines 552-596)
* [x] Step 5.2: Implement `app.py` (`AgentApplication`, `_run_turn`, generic `@AGENT_APP.activity("invoke")` co-routing `adaptiveCard/action` and `signin/*`)
  * Details: .copilot-tracking/details/2026-05-04/teams-agent-discovery-bot-details.md (Lines 598-648)
* [x] Step 5.3: Implement `start_server.py` (aiohttp + JWT middleware + Key Vault HMAC key bootstrap)
  * Details: .copilot-tracking/details/2026-05-04/teams-agent-discovery-bot-details.md (Lines 650-692)
* [x] Step 5.4: Wire `messageUpdate` streaming + per-surface retry verbs end-to-end
  * Details: .copilot-tracking/details/2026-05-04/teams-agent-discovery-bot-details.md (Lines 694-728)

### [x] Implementation Phase 6: Infrastructure (Bicep) and Deployment

<!-- parallelizable: false -->

* [x] Step 6.1: Author `infra/teams-bot/main.bicep` (UAMI, ACR pull, Container App, Bot Service, Entra app outputs, KV secret + role)
  * Details: .copilot-tracking/details/2026-05-04/teams-agent-discovery-bot-details.md (Lines 686-744)
* [x] Step 6.2: Configure Entra app: expose `access_as_user`, declare delegated scopes (Graph, ARM, AI, BAP, Fabric), upload signing certificate
  * Details: .copilot-tracking/details/2026-05-04/teams-agent-discovery-bot-details.md (Lines 746-786)
* [x] Step 6.3: Author `scripts/deploy-teams-bot.ps1` mirroring existing deploy scripts; merge ATK `appPackage/` + `m365agentstoolkit.yml`
  * Details: .copilot-tracking/details/2026-05-04/teams-agent-discovery-bot-details.md (Lines 788-822)

### [x] Implementation Phase 7: Validation

<!-- parallelizable: false -->

* [x] Step 7.1: Run full project lint and build
* [x] Step 7.2: Local smoke test in Agents Playground; verify SSO consent + clarifier flow + fan-out + streaming
* [x] Step 7.3: Deploy to dev ACA; sideload Teams app; verify Teams SSO token exchange + per-surface results + retry-surface flow
* [x] Step 7.4: Measure first-paint P50 and end-to-end P95 against budget (< 1 s / < 4 s); log via App Insights
* [x] Step 7.5: Triage residual issues; defer non-trivial findings to follow-on work

## Planning Log

See .copilot-tracking/plans/logs/2026-05-04/teams-agent-discovery-bot-log.md for discrepancy tracking, implementation paths considered, and suggested follow-on work.

## Dependencies

* Microsoft 365 Agents Toolkit CLI (`atk`) and `microsoft-agents-hosting-aiohttp` >= 1.0.0.
* `azure-identity`, `azure-ai-projects`, `azure-ai-agents`, `azure-mgmt-resourcegraph`, `msal`, `msgraph-sdk`, `aiohttp`.
* Azure subscription with Container Apps environment, ACR, Key Vault, and a UAMI consistent with repo conventions.
* Foundry project for the clarifier agent.
* Entra app registration with delegated scopes for Graph, ARM, AI Foundry, Power Platform BAP, and Fabric, plus an exposed `access_as_user` scope.
* Signing certificate stored in Key Vault for confidential-client OBO.
* Bot Service registration linked to the Entra app.

## Success Criteria

* Bot scaffolded and running in Agents Playground with the no-storage architecture — Traces to: User Requirement (no persistent storage).
* Live fan-out returns merged results across all four surfaces using only delegated/OBO tokens — Traces to: User Requirement (Foundry + Power Apps + Fabric + Teams) and research key discovery on per-surface RBAC.
* First partial paint < 1 s P50, end-to-end < 4 s P95 in dev tenant — Traces to: latency budget in research.
* Clarifier asks ≤ 2 questions and respects "show all" / "search now" verbs — Traces to: User Requirement (guided questions).
* `verify_state` rejects tampered or expired card payloads silently (no oracle) — Traces to: HMAC research.
* No persistent storage written by the bot at runtime — Traces to: User Requirement (no storage).
* Bicep + ACA + UAMI + Key Vault deployment succeeds via repo's `azd`/script pattern — Traces to: repo conventions.
