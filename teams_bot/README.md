# Teams Agent Discovery Bot

A stateless Python Microsoft Teams bot that live-enumerates AI agents across
Foundry, Copilot Studio, Fabric, and Teams using parallel OBO and per-surface
fan-out. Hosted on Azure Container Apps; HMAC-signs cross-turn dialog state
inside Adaptive Card payloads (no persistent storage).

## Repository layout

```
teams_bot/                  # Python service (this folder)
infra/teams-bot/            # Bicep modules + main.bicep
scripts/
  provision-clarifier-agent.ps1   # Phase 4 — Foundry clarifier agent
  deploy-teams-bot.ps1            # Phase 6 — Entra app + Bicep + ACR build
```

## Deployment

Phase 6 deployment is driven by [`scripts/deploy-teams-bot.ps1`](../scripts/deploy-teams-bot.ps1).
The script is idempotent and performs:

1. Ensures the Entra app exists with the required delegated scopes (Graph,
   ARM, AI, BAP, Fabric), exposes `access_as_user`, and pre-authorizes the
   Teams clients.
2. Generates a self-signed OBO certificate (PFX) and a 32-byte HMAC key.
3. Deploys `infra/teams-bot/main.bicep` with the secrets passed inline as
   `@secure()` Bicep parameters (UAMI, ACR, Key Vault with the two secrets
   pre-loaded, App Insights, Container Apps environment + app, Bot Service
   with MS Teams channel enabled).
4. Builds and pushes the bot container image with `az acr build`.
5. Re-deploys Bicep with the freshly-built image so the Container App
   revision picks it up.
6. Uploads the certificate's public-key bytes to the Entra app as a
   `keyCredential` for confidential-client OBO.
7. Prints the messaging endpoint, bot app id, tenant id, and the env
   assignments to paste into [`env/.env.dev`](env/.env.dev).

```pwsh
./scripts/deploy-teams-bot.ps1 `
    -SubscriptionId <sub-guid> `
    -ResourceGroup rg-teams-bot-dev `
    -Location eastus2 `
    -EnvironmentName dev
```

After the script finishes, grant tenant admin consent and run Phase 7:

```pwsh
az ad app permission admin-consent --id <bot-app-id>
```

## Local development

`teams_bot/start_server.py` synthesises an ephemeral HMAC key when
`KEY_VAULT_URL` is unset and `ENVIRONMENT=development`. Set `AUTH_DISABLED=1`
when running against the Agents Playground (no Bot Framework JWT). See
[`env/.env.local`](env/.env.local) for the full local config.

```pwsh
$env:ENVIRONMENT = 'development'
$env:AUTH_DISABLED = '1'
python -m teams_bot.start_server
```

## Tests

```pwsh
.venv\Scripts\python.exe -m pytest teams_bot/tests/ -v
```

## Validation runbook

Phase 7 local validation (lint, py_compile, pytest, `az bicep build`, JSON
validation, import smoke, HMAC round-trip) is automated and re-runnable from
the workspace root. The remaining live-validation items below are **operator
run** because they require a real Azure subscription, Foundry project, and
Teams tenant.

### 1. Local Playground smoke

Use Microsoft 365 Agents Toolkit Playground to exercise the full UX without
deploying to Azure:

```pwsh
cd teams_bot
m365agentstoolkit run    # or: atk run
```

In the Agents Playground:

1. Say `find AI agents that summarise sales data`.
2. Confirm the **clarifying card** appears and only carries
   allowed-list slots (`surface`, `capability`, `owner_or_team`,
   `data_domain`, `language`).
3. Tap a choice. Confirm the **progress card** streams with
   `messageUpdate` (`searching…` → `{count} ✓` per surface).
4. Confirm the **results card** renders with deep links and per-surface
   sections.
5. Tap **Retry surface** on a failed surface (force one by editing
   `start_server.py` to inject a fake 429 — see
   `test_fanout.py::test_runner_retries_on_rate_limited_then_succeeds`).
   Confirm only that surface re-runs.

### 2. Live ACA deploy

```pwsh
pwsh scripts/deploy-teams-bot.ps1 `
    -SubscriptionId <sub-guid> `
    -ResourceGroup teams-bot-dev-rg `
    -Location eastus `
    -EnvironmentName dev
```

Capture the **messaging endpoint** and **bot app id** printed at the end of
the script — both are required for the Teams sideload step.

### 3. Teams sideload

In Teams [Developer Portal](https://dev.teams.microsoft.com/apps):

1. Import [`teams_bot/appPackage/manifest.json`](appPackage/manifest.json)
   after substituting `${{BOT_ID}}` with the bot app id and
   `${{BOT_DOMAIN}}` with the Container App FQDN from step 2.
2. Upload to Teams and install in **personal scope**.
3. Send the same query (`find AI agents that summarise sales data`).

### 4. Tenant admin consent (run once)

```pwsh
az ad app permission admin-consent --id <BOT_APP_ID>
```

Required so delegated scopes for Graph, ARM, AI Foundry, Power Platform
BAP, and Fabric are granted tenant-wide for OBO.

### 5. Latency measurement

Run **20 queries** in Teams. In Azure Monitor (Logs) for the bot's
Application Insights instance:

```kusto
requests
| where operation_Name == 'POST /api/messages'
| summarize p50 = percentile(duration, 50),
            p95 = percentile(duration, 95)
       by bin(timestamp, 5m)
```

**Targets** (from research latency budget):

| Turn type            | Target P50 | Target P95 |
| -------------------- | ---------- | ---------- |
| Clarifier-only turn  | < 1 s      | —          |
| Fan-out turn         | —          | < 4 s      |

If either target is missed, file a follow-on (see WI-07/WI-08 in the
[planning log](../.copilot-tracking/plans/logs/2026-05-04/teams-agent-discovery-bot-log.md)).

### 6. Observability spot-check

Trigger a forced 429 against one surface (e.g., temporarily lower
`SURFACE_CAPS["fabric"]` to `0` in `fanout.py` and redeploy to a scratch
revision):

1. Confirm the `failed[]` array in the partial-results stream carries the
   surface name through to the **retry-surface card** action.
2. In Application Insights, query for the `surface.error` custom event
   and confirm it carries the `correlation_id` matching the `Reference:`
   line on the user-visible error card (see
   [`cards.py::build_error_card`](cards.py)).

```kusto
customEvents
| where name == 'surface.error'
| project timestamp, customDimensions.surface, customDimensions.correlation_id, customDimensions.error
| order by timestamp desc
```

