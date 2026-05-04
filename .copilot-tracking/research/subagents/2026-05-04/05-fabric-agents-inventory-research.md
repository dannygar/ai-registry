# Microsoft Fabric Agents — Tenant-Wide Inventory Research

**Status:** Complete
**Date:** 2026-05-04
**Scope:** Programmatic enumeration of every agent-shaped artifact in Microsoft Fabric within an Entra tenant.

## 1. Agent Item Types in Fabric (current as of Nov 2026)

Per the Fabric Items API `ItemType` enumeration (both `core/items` and `admin/items`), the agent-shaped item types are:

| Item Type String | What it is | Source |
|---|---|---|
| `DataAgent` | Fabric Data Agent (formerly "AI Skill" — renamed/converted in 2025). NL-to-data over lakehouses, warehouses, KQL DBs, semantic models, mirrored DBs, ontologies. | Confirmed in `ItemType` enum on both list-items endpoints |
| `OperationsAgent` | Fabric Operations Agent (newer, ops/admin assistant agent). | Confirmed in `ItemType` enum |
| `AISkill` | **Not present** in the current `ItemType` enum. AI Skills were rebranded to Data Agents; the `AISkill` type string is no longer listed. Legacy items have been migrated to `DataAgent`. |

There is **no separate "Copilot for Fabric custom agent"** item type — Fabric custom Copilots are built in **Copilot Studio** (different API surface, not a Fabric workspace item) and then *consume* a `DataAgent` via the Fabric connector. Notebooks/User Data Functions (`UserDataFunction`) are not classified as agents.

## 2. Listing APIs — Summary Table

| Item Type | API | Scope | RBAC-filtered? | Throttle |
|---|---|---|---|---|
| `DataAgent`, `OperationsAgent` | `GET https://api.fabric.microsoft.com/v1/workspaces/{workspaceId}/items?type=DataAgent` | Per-user (or SPN) — **caller must have viewer role on the workspace** | **Yes** — only items the principal can see are returned | Standard Fabric API limits |
| `DataAgent`, `OperationsAgent` | `GET https://api.fabric.microsoft.com/v1/admin/items?type=DataAgent` | Tenant-wide admin | No filtering — returns **all** active items in tenant | **200 req/hour**, 10,000 records/page |
| Workspaces (per-user) | `GET https://api.fabric.microsoft.com/v1/workspaces` | Per-user | Yes | Standard |
| Workspaces (admin) | `GET https://api.fabric.microsoft.com/v1/admin/workspaces` | Tenant-wide admin | No | 200 req/hour, 10,000/page |

Pagination: both surfaces return `continuationToken` + `continuationUri` when more pages exist.

## 3. Required Entra Scopes / Permissions

- **Per-user (delegated)** to `core/items` list: `Workspace.Read.All` or `Workspace.ReadWrite.All` (or specific `DataAgent.Read.All` once published). Caller needs **Viewer** workspace role minimum.
- **Tenant-wide (delegated)** to `admin/items` and `admin/workspaces`: `Tenant.Read.All` or `Tenant.ReadWrite.All`, **and** the calling user/SPN must be a **Fabric administrator** (Power Platform/Fabric admin role) — or, for SPN, the tenant setting "Service principals can access read-only admin APIs" must be enabled.
- Audience for token: `https://api.fabric.microsoft.com/.default` (Fabric API) — Fabric and Power BI permissions are co-granted on the same resource.

## 4. Schema — Fields Returned

`core/items` Item: `id`, `displayName`, `description`, `type`, `workspaceId`, `folderId`, `tags[]`, `sensitivityLabel`, `defaultIdentity` (when `include=DefaultIdentity`).
`admin/items` Item: adds `name`, `state` (Active), `lastUpdatedDate`, `capacityId`, `creatorPrincipal` (owner — UPN, id, type), `defaultIdentity`, `tags[]`.

**Deep link to the agent in the Fabric portal** (constructed, not returned): `https://app.fabric.microsoft.com/groups/{workspaceId}/dataagents/{itemId}`.

## 5. Critical Snippets

### HTTP — list all Data Agents tenant-wide (admin)

```http
GET https://api.fabric.microsoft.com/v1/admin/items?type=DataAgent&state=Active
Authorization: Bearer <token for https://api.fabric.microsoft.com/.default with Tenant.Read.All>
```

Response includes `itemEntities[]` with `id`, `name`, `description`, `workspaceId`, `capacityId`, `creatorPrincipal.userDetails.userPrincipalName`, `lastUpdatedDate`, plus `continuationToken` for paging.

### Python — per-user enumeration across visible workspaces (RBAC-filtered)

```python
import requests
from azure.identity import DefaultAzureCredential

token = DefaultAzureCredential().get_token("https://api.fabric.microsoft.com/.default").token
H = {"Authorization": f"Bearer {token}"}
BASE = "https://api.fabric.microsoft.com/v1"
AGENT_TYPES = ("DataAgent", "OperationsAgent")

def paged(url):
    while url:
        r = requests.get(url, headers=H, timeout=30); r.raise_for_status()
        body = r.json()
        for item in body.get("value", body.get("workspaces", body.get("itemEntities", []))):
            yield item
        url = body.get("continuationUri")

agents = []
for ws in paged(f"{BASE}/workspaces"):
    for t in AGENT_TYPES:
        for it in paged(f"{BASE}/workspaces/{ws['id']}/items?type={t}&include=DefaultIdentity"):
            it["deepLink"] = f"https://app.fabric.microsoft.com/groups/{ws['id']}/dataagents/{it['id']}"
            agents.append(it)
print(len(agents), "agents visible to caller")
```

For tenant-wide, swap to `f"{BASE}/admin/items?type=DataAgent"` (one call, no per-workspace loop) — but requires Fabric admin role and is throttled at 200 req/hr.

## 6. Endpoint / "How it's called"

A published Fabric Data Agent exposes an **OpenAI-compatible chat completions endpoint** at:
`https://api.fabric.microsoft.com/v1/workspaces/{workspaceId}/aiskills/{itemId}/aiassistant/openai` (legacy aiskills path still serves DataAgent items). Consumers use the `openai` Python SDK with `base_url` set to that URL and an Entra bearer token. There is no separate registration step — publication of the item is what activates the endpoint.

## 7. Item-level Sharing API

Generic Fabric items API: `GET /v1/workspaces/{wsId}/items/{itemId}/permissions` returns the principals (users, SPNs, groups) granted Read/Write/Reshare on the agent. There's also a Data-Agent-specific sharing path documented at `learn.microsoft.com/fabric/data-science/data-agent-sharing` — same underlying permissions model: workspace role + per-item share with Read / ReadWrite / Reshare.

## 8. Critical Findings for Registry Use Case

- **Per-user delegated `GET /v1/workspaces/{id}/items` is RBAC-filtered server-side** — no separate entitlement check needed. This matches the design of Foundry/AI agent listing in your registry: each user only sees what they can already access.
- **Two clean enumeration paths**: per-user (RBAC-trimmed, can be slow over many workspaces) vs. admin (one shot, throttled, requires Fabric admin role).
- **Item type strings to filter on:** `DataAgent` (primary) and `OperationsAgent` (secondary). `AISkill` is **not** a current type; do not query for it.
- **Stable deep-link format:** `https://app.fabric.microsoft.com/groups/{workspaceId}/dataagents/{itemId}`.

## 9. Gaps / Open Questions

- Exact public endpoint path for invoking a published Data Agent has been documented as `/aiskills/{id}/aiassistant/openai` historically; Microsoft may rename it to `/dataagents/...` — verify against `learn.microsoft.com/fabric/data-science/how-to-consume-data-agent` at integration time.
- No documented bulk "list agents tenant-wide for a non-admin user" — caller must iterate workspaces via `/v1/workspaces`. Acceptable but O(workspaces) calls.
- Whether `Item.Read.All` (generic) suffices vs. requiring `Workspace.Read.All` for the items list is not explicitly stated; both are accepted in practice.
- Sharing/permissions endpoint shape (`/items/{id}/permissions`) is in preview and may change response schema.
