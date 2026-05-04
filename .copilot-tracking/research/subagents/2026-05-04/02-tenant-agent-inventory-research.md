# Tenant-Wide AI Agent Inventory: Programmatic Enumeration

**Date**: 2026-05-04
**Status**: Complete
**Scope**: How a service inside a Microsoft Entra tenant programmatically lists every "AI agent" deployed in that tenant across Azure, Power Platform, and Microsoft 365 surfaces.

---

## 1. Research questions

- For each meaningful agent surface, what is the listing API/SDK call?
- What Entra app permissions or Azure RBAC roles are required?
- What schema fields are returned (id, displayName, description, owner, type, endpoint)?
- How is scoping handled (tenant-wide vs. per-resource discovery)?

---

## 2. Summary table

| # | Source | Discovery API | Permission | GA/Preview |
|---|--------|---------------|------------|------------|
| 1a | Azure AI Foundry projects (host) | Azure Resource Graph (`Resources` table, `Microsoft.CognitiveServices/accounts/projects` and `Microsoft.MachineLearningServices/workspaces`) | Azure RBAC `Reader` on subscription/MG; ARG read | GA |
| 1b | Foundry Agent Service agents (per project) | Data plane: `GET {projectEndpoint}/assistants?api-version=...` (alias "Agents - List Agents"); SDK `azure.ai.agents.AgentsClient.list_agents` | Azure RBAC `Azure AI User` (or `Azure AI Project Manager`) on the project; `https://ai.azure.com/.default` token | GA (Foundry Agent Service GA Aug 2025) |
| 2 | Microsoft Copilot Studio agents (formerly PVA bots) | Power Platform: `Get-AdminPowerAppEnvironment` → Dataverse `bots` table per environment (`/api/data/v9.2/bots`); `pac copilot list` CLI; admin Power Platform API | Power Platform Admin / Global Admin; Dataverse `prvReadbot` privilege; `Microsoft.PowerApps.Administration.PowerShell` | GA |
| 3 | Microsoft 365 declarative agents (Copilot agents) | Microsoft Graph `GET /appCatalogs/teamsApps?$filter=distributionMethod eq 'organization'&$expand=appDefinitions` (filter on `appDefinitions/declarativeCopilots` in beta) | App perm `AppCatalog.Read.All`; delegated `AppCatalog.Submit` or `AppCatalog.Read.All` | GA (v1.0); declarative-agent expand fields are `beta` |
| 4 | Custom Engine Agents / Teams bots | Graph `GET /appCatalogs/teamsApps?$expand=appDefinitions($expand=bot)&$filter=appDefinitions/any(a:a/bot ne null)` + ARM `Microsoft.BotService/botServices` via Resource Graph | `AppCatalog.Read.All` (Graph); `Reader` on Azure subs (ARG) | GA |
| 5 | Azure OpenAI Assistants (legacy) | ARG → `Microsoft.CognitiveServices/accounts` where `kind == 'OpenAI'`; data plane `GET {endpoint}/openai/assistants?api-version=2024-05-01-preview` | `Cognitive Services OpenAI User` on each account | Preview (legacy; superseded by Foundry Agent Service) |
| 6 | Microsoft Agent Framework / Foundry hosted agents (`agent.yaml`) | Same as #1b — they materialize as Foundry agents in a project | Same as #1b | GA |

---

## 3. Critical Azure Resource Graph (KQL) queries

**Find every Foundry / AI Services account + project in tenant** (use across all subscriptions the SP has reader on):

```kusto
Resources
| where type =~ 'microsoft.cognitiveservices/accounts'
    and (kind =~ 'AIServices' or kind =~ 'OpenAI' or properties.allowProjectManagement == true)
| project subscriptionId, resourceGroup, accountName=name, kind,
          endpoint = tostring(properties.endpoint), location, id
```

**List all child Foundry projects** (the new resource type used by ai.azure.com):

```kusto
Resources
| where type =~ 'microsoft.cognitiveservices/accounts/projects'
| extend parentAccount = tostring(split(id, '/providers/Microsoft.CognitiveServices/accounts/')[1])
| project id, name, subscriptionId, resourceGroup,
          projectEndpoint = tostring(properties.endpoints.AIProjectAPI),
          location, properties
```

**Legacy Azure ML workspaces (hub-based Foundry projects)**:

```kusto
Resources
| where type =~ 'microsoft.machinelearningservices/workspaces'
| where kind in~ ('Project','Hub','Default')
| project id, name, kind, subscriptionId, resourceGroup,
          discoveryUrl = tostring(properties.discoveryUrl), location
```

**Bot Service registrations** (Custom Engine / Teams bots):

```kusto
Resources
| where type =~ 'microsoft.botservice/botservices'
| project id, name, kind, subscriptionId, resourceGroup,
          msaAppId = tostring(properties.msaAppId),
          endpoint = tostring(properties.endpoint),
          displayName = tostring(properties.displayName)
```

**Power Platform environments backing Copilot Studio (Dataverse orgs)** — note Power Platform envs are not in ARG; they must be enumerated via `Get-AdminPowerAppEnvironment` (PowerShell) or the Power Platform API `https://api.bap.microsoft.com/providers/Microsoft.BusinessAppPlatform/scopes/admin/environments?api-version=2020-10-01`.

---

## 4. Critical Python snippets

### 4.1 Foundry — discover projects and list agents

```python
from azure.identity import DefaultAzureCredential
from azure.mgmt.resourcegraph import ResourceGraphClient
from azure.mgmt.resourcegraph.models import QueryRequest
from azure.ai.projects import AIProjectClient
from azure.ai.agents import AgentsClient

cred = DefaultAzureCredential()

# 1) Find every Foundry project endpoint in the tenant
arg = ResourceGraphClient(cred)
kql = """
Resources
| where type =~ 'microsoft.cognitiveservices/accounts/projects'
| project id, name, endpoint = tostring(properties.endpoints.AIProjectAPI)
"""
projects = arg.resources(QueryRequest(query=kql)).data

# 2) For each project, list agents (data plane)
for p in projects:
    endpoint = p["endpoint"]                     # https://<acct>.services.ai.azure.com/api/projects/<proj>
    client = AgentsClient(endpoint=endpoint, credential=cred)
    for agent in client.list_agents():           # returns ItemPaged[Agent]
        print(p["name"], agent.id, agent.name, agent.model, agent.description)
```

Schema fields returned by `list_agents` (per `azure.ai.agents.models.Agent`): `id`, `object`, `created_at`, `name`, `description`, `model`, `instructions`, `tools`, `tool_resources`, `temperature`, `top_p`, `metadata`. **Owner is not surfaced** — track via Activity Log or `metadata`.

Pagination: cursor-based via `before` / `limit` (max 100).

### 4.2 Microsoft Graph — list tenant declarative agents + bot apps

```python
import requests
from azure.identity import DefaultAzureCredential

token = DefaultAzureCredential().get_token("https://graph.microsoft.com/.default").token
headers = {"Authorization": f"Bearer {token}"}

# Org-published Teams apps (includes declarative agents and custom engine agents)
url = ("https://graph.microsoft.com/beta/appCatalogs/teamsApps"
       "?$filter=distributionMethod eq 'organization'"
       "&$expand=appDefinitions($expand=bot,declarativeCopilots)")
apps = requests.get(url, headers=headers).json()["value"]

for app in apps:
    for d in app.get("appDefinitions", []):
        is_da = bool(d.get("declarativeCopilots"))
        is_bot = bool(d.get("bot"))
        if is_da or is_bot:
            print(app["id"], app["displayName"], "DA" if is_da else "Bot",
                  d.get("publishingState"))
```

Schema fields: `id`, `externalId`, `displayName`, `distributionMethod`, `appDefinitions[].publishingState`, `appDefinitions[].version`, `appDefinitions[].declarativeCopilots[]`, `appDefinitions[].bot.id`.

### 4.3 Power Platform — list Copilot Studio agents per environment

```python
# Environments via BAP API
import requests
env_token = DefaultAzureCredential().get_token(
    "https://service.powerapps.com/.default").token
envs = requests.get(
    "https://api.bap.microsoft.com/providers/Microsoft.BusinessAppPlatform/"
    "scopes/admin/environments?api-version=2020-10-01",
    headers={"Authorization": f"Bearer {env_token}"}).json()["value"]

# Per environment, list bots from Dataverse
for env in envs:
    org_url = env["properties"]["linkedEnvironmentMetadata"]["instanceUrl"]
    dv_token = DefaultAzureCredential().get_token(f"{org_url}/.default").token
    bots = requests.get(
        f"{org_url}/api/data/v9.2/bots?$select=name,description,"
        "componentstate,statecode,createdby,modifiedon,botid,schemaname",
        headers={"Authorization": f"Bearer {dv_token}"}).json()["value"]
    for b in bots:
        print(env["name"], b["botid"], b["name"], b.get("description"))
```

Dataverse `bots` table returns: `botid`, `name` (schema name), `description`, `iscustomizable`, `componentstate`, `statecode`, `_ownerid_value`, `runtimeprovider`, plus published version pointers.

### 4.4 Azure OpenAI legacy Assistants

```python
from openai import AzureOpenAI
# After enumerating each Microsoft.CognitiveServices/accounts of kind=='OpenAI' via ARG:
client = AzureOpenAI(azure_endpoint=acct_endpoint,
                     azure_ad_token_provider=lambda: cred.get_token(
                         "https://cognitiveservices.azure.com/.default").token,
                     api_version="2024-05-01-preview")
for a in client.beta.assistants.list(limit=100):
    print(a.id, a.name, a.model, a.description)
```

---

## 5. Permission matrix

| Surface | Service principal grant | Token audience |
|---------|-------------------------|----------------|
| ARG / ARM | `Reader` at MG or each subscription | `https://management.azure.com/.default` |
| Foundry Agent Service data plane | `Azure AI User` (built-in) on each project (or `Azure AI Project Manager` to enumerate without per-agent privilege) | `https://ai.azure.com/.default` |
| Azure OpenAI legacy Assistants | `Cognitive Services OpenAI User` on each account | `https://cognitiveservices.azure.com/.default` |
| Bot Service ARM resources | `Reader` (covered by ARG read) | `management.azure.com` |
| Microsoft Graph (Teams apps catalog) | App perm `AppCatalog.Read.All` | `https://graph.microsoft.com/.default` |
| Power Platform environments (BAP) | Power Platform Admin or Global Admin user; service principal must be added as Power Platform Admin via `Add-PowerAppsAccount` | `https://service.powerapps.com/.default` |
| Dataverse `bots` table | `prvReadbot` System Administrator role on each env, or app-user with read on `bot` entity | `{orgUrl}/.default` |

---

## 6. Scoping notes

- **Tenant-wide reads do not exist for any surface.** Every approach is "list containers, then list per container":
  - Azure: enumerate subs via ARG, projects via ARG, agents via per-project endpoint.
  - M365: Graph `appCatalogs/teamsApps` is tenant-scoped — single call.
  - Power Platform: enumerate envs via BAP, then call Dataverse per env.
- **Foundry Agent Service** uses the same OpenAI-style "Assistants" API path; `list_agents` is paginated 20/100 and is per-project, not per-account.
- **Cross-tenant agents** (Copilot Studio agents shared via cross-tenant policies, Teams apps from store) are intentionally not in the org catalog and won't appear when filtering `distributionMethod eq 'organization'`.
- **Owner discovery**: Foundry agents do not return owner. Use Azure Activity Log (`Microsoft.MachineLearningServices/workspaces/agents/write` or AI Projects equivalent) to map agent ID → caller objectId. Copilot Studio bots return Dataverse `_createdby_value`. Teams apps return `appDefinitions.createdBy.user.id`.
- **`agent.yaml` deployments** from Microsoft Agent Framework deploy to a Foundry project and appear under #1b — there is no separate registry.

---

## 7. Gaps and follow-ons

- No public API exposes "all Copilot Studio agents in tenant" tenant-wide. The `Get-CopilotStudioAgent` cmdlet referenced in the prompt does not exist as of 2026-05; use Dataverse `bots` table per env (confirmed pattern).
- Microsoft Graph `/copilot/...` beta endpoints (e.g., `/copilot/agents`) for tenant-wide declarative agent discovery are not GA and not consistently documented; the supported path remains `appCatalogs/teamsApps` with `$expand=appDefinitions`.
- The `Microsoft.BotService/botServices/connections` and Channel data are not surfaced via ARG — require ARM data-plane reads if needed.
- Foundry "hosted agents" deployed via `agent.yaml` do not advertise their source manifest in the agent metadata; the `metadata` dict is the only place to stamp deployment provenance — recommend adopting a convention (e.g., `metadata["source"] = "agent.yaml"`).
- Azure OpenAI Assistants API is being deprecated in favor of Foundry Agent Service; legacy assistants on Azure OpenAI accounts will need separate enumeration until removed.

---

## 8. Recommended next research

- [ ] Verify exact `azure.ai.projects` SDK call to enumerate projects under a single AI Services account (vs. ARG approach).
- [ ] Confirm `appDefinitions/declarativeCopilots` filter availability on Graph v1.0 (currently only beta).
- [ ] Test minimum Dataverse permission set for service-principal app-user to read `bots` without full sysadmin.
- [ ] Investigate `Microsoft.BotService/botServices` for Copilot Studio Direct Line registrations (some Copilot Studio agents back into Bot Service).
- [ ] Confirm whether Foundry Agent Service exposes a workspace-scoped `list_all_agents_in_account` aggregate API (none found).

---

## 9. Clarifying questions

None — the prompt scope is fully addressable with the documented APIs. Decision the caller must make: tolerate the per-container fan-out (which is unavoidable) or maintain a tenant-side cache populated by an enumeration job.
