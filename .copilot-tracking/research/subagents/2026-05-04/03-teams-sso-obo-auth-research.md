# Teams SSO + OBO Auth Research — Multi-API Bot for AI Agent Inventory

**Date:** 2026-05-04
**Status:** Complete
**Scope:** Authentication design for a Teams bot calling ARM, Azure AI Projects, Microsoft Graph, and Power Platform admin APIs on behalf of the user.

## Repo context

- `mcp-server/auth.py` referenced in `.github/copilot-instructions.md` was NOT found in the workspace at the time of research (file_search returned 0 results). Treat repo "existing" auth pattern as the JWT+MSAL pattern documented in `.github/skills/troubleshooting-authentication/SKILL.md`:
  - Frontend MSAL.js PKCE → JWT with delegated scope (`Chat.ReadWrite`).
  - Backend validates JWT (accepts both `<clientId>` and `api://<clientId>` audiences).
  - Backend → Azure AI Foundry uses `ManagedIdentityCredential` in prod, `ChainedTokenCredential(AzureCliCredential, AzureDeveloperCliCredential)` in dev (NOT `DefaultAzureCredential` — explicit chain preferred).
- This research extends that pattern to a Teams bot context that must fan out to multiple resources per request.

## 1. Teams SSO → Bot → OBO flow

1. Teams client calls `microsoftTeams.authentication.getAuthToken()` (Teams JS) or the Bot Framework `TeamsSSOTokenExchangeMiddleware` triggers an `OAuthCard` with `tokenExchangeResource` set.
2. Teams returns an SSO id+access token whose audience is the bot's Entra app (`api://botid-<appId>/access_as_user`). This token is the **assertion** for OBO — it is NOT directly usable against Graph/ARM.
3. Bot calls Entra `/oauth2/v2.0/token` with `grant_type=urn:ietf:params:oauth:grant-type:jwt-bearer`, `requested_token_use=on_behalf_of`, `assertion=<SSO token>`, and `scope=<downstream resource scope>`.
4. Entra returns a downstream access token scoped to that ONE resource. Repeat per resource.
5. If the user has not consented to the requested scopes, Entra returns `invalid_grant` with `suberror=consent_required`. Bot must surface a consent prompt via `OAuthPrompt` / Bot Framework token service to drive interactive consent, then retry OBO.

**Bot Framework specifics:** Use `TeamsSSOTokenExchangeMiddleware` + an Azure Bot OAuth Connection of type "Azure Active Directory v2" pointing at the bot's Entra app. The connection's scope list controls what ends up in the SSO token; downstream tokens are still acquired via OBO from the bot code, NOT via the connection.

## 2. Multiple downstream resources

Entra v2 issues **one access token per resource** (audience). You cannot bundle ARM + Graph + Power Platform into a single token. Strategy:

- Maintain a per-user, in-memory MSAL token cache keyed by `home_account_id`.
- For each downstream call, call `acquire_token_on_behalf_of(user_assertion=sso_token, scopes=[<single-resource scope>])`. MSAL will return cached token if still valid; otherwise it hits Entra.
- Required scopes (delegated):
  - ARM: `https://management.azure.com/user_impersonation`
  - Azure AI Projects (Cognitive Services data plane): `https://ai.azure.com/.default` or `https://cognitiveservices.azure.com/user_impersonation` (data plane SDK uses `https://ai.azure.com/.default`).
  - Microsoft Graph: `https://graph.microsoft.com/Directory.Read.All` (or `Application.Read.All` for app inventory).
  - Power Platform admin: `https://api.bap.microsoft.com/.default` (BAP) and/or `https://service.powerapps.com/.default`. Power Platform admin APIs require the user to be a Power Platform admin; OBO works but consent is finicky.
- **Incremental consent:** First call may fail with `consent_required`. Catch `MsalUiRequiredError` / `interaction_required` and re-trigger `OAuthPrompt` with the union of needed scopes, OR pre-consent via admin consent URL during onboarding.
- **Resource boundary:** Never request scopes from two different resources in one `acquire_token_*` call — Entra rejects it.

## 3. App registration setup

- Single multi-tenant or single-tenant Entra app for the bot.
- **Expose an API:** scope `access_as_user`, audience `api://botid-<appId>`. Add Teams client IDs (`1fec8e78-bce4-4aaf-ab1b-5451cc387264`, `5e3ce6c0-2b1f-4285-8d4b-75ee78787346`) as authorized client applications.
- **API permissions (delegated, all admin-consent required for tenant inventory):**
  - Microsoft Graph: `Directory.Read.All`, `Application.Read.All`.
  - Azure Service Management: `user_impersonation`.
  - Cognitive Services / Azure AI: `user_impersonation`.
  - Power Platform: `https://api.bap.microsoft.com/.default` (no granular scopes; uses tenant role).
- **Admin consent:** Tenant admin clicks "Grant admin consent" once, OR admin consent URL: `https://login.microsoftonline.com/{tenant}/adminconsent?client_id={appId}`.
- **Redirect URIs:** For a pure bot (no web UI), no redirect URI is strictly required, but add `https://token.botframework.com/.auth/web/redirect` for Bot Framework OAuth Connection compatibility.
- **Client secret or certificate:** Required for OBO (confidential client). Store in Key Vault; access via managed identity.
- **Azure Bot resource → Configuration → OAuth Connection Settings:** Provider = "Azure Active Directory v2", Tenant ID, Client ID, Client Secret, Token Exchange URL = `api://botid-<appId>`, Scopes = `User.Read access_as_user` (just enough to mint the SSO assertion).

## 4. Application-only (client credentials) vs OBO

| Aspect | OBO (per-user) | App-only (managed identity / client credentials) |
|---|---|---|
| Freshness | Real-time per-user view | Stale by cache TTL (e.g., 15 min) |
| Permissions | Honors RBAC + Power Platform role | Sees everything the app principal sees → over-privileged |
| Data leak risk | Low — user only sees what they're entitled to | High — must filter results in app code by user RBAC; bugs leak data |
| Throttling | Per-user limits, scales with users | Single principal hits per-tenant limits hard |
| Power Platform admin API | Requires user to be PP admin | App principal needs PP admin role assignment (now supported via service principals) |
| Complexity | Multi-resource OBO, consent, token cache | Single credential, single cache |

**Recommended hybrid:** Backend worker (Azure Function / Container App with **system-assigned managed identity**) populates a tenant-wide inventory cache (Cosmos DB) every N minutes using app-only tokens for ARM + Graph + AI Projects. Bot serves users via OBO for **Graph `/me`-scoped queries** (to determine the user's RBAC scope) and filters cached inventory accordingly. This keeps freshness reasonable, hides over-privileged data behind a server-side RBAC filter, and avoids per-user OBO storms for ARM listing.

## 5. Python code snippets

### 5a. Bot OBO token acquisition (per resource)

```python
from msal import ConfidentialClientApplication
from msal.exceptions import MsalServiceError

_cca = ConfidentialClientApplication(
    client_id=os.environ["BOT_APP_ID"],
    client_credential={"thumbprint": os.environ["CERT_THUMBPRINT"],
                       "private_key": _load_pem()},  # prefer cert over secret
    authority=f"https://login.microsoftonline.com/{os.environ['TENANT_ID']}",
)

DOWNSTREAM_SCOPES = {
    "arm":   ["https://management.azure.com/user_impersonation"],
    "graph": ["https://graph.microsoft.com/Directory.Read.All"],
    "aifoundry": ["https://ai.azure.com/.default"],
    "powerplatform": ["https://api.bap.microsoft.com/.default"],
}

def get_obo_token(user_assertion: str, resource: str) -> str:
    result = _cca.acquire_token_on_behalf_of(
        user_assertion=user_assertion,
        scopes=DOWNSTREAM_SCOPES[resource],
    )
    if "access_token" not in result:
        if result.get("suberror") == "consent_required":
            raise ConsentRequired(result.get("claims"))
        raise MsalServiceError(result.get("error_description", "OBO failed"))
    return result["access_token"]
```

### 5b. azure-identity OnBehalfOfCredential for SDK clients

```python
from azure.identity.aio import OnBehalfOfCredential
from azure.mgmt.resource.aio import ResourceManagementClient
from azure.ai.projects.aio import AIProjectClient

def make_user_arm_client(sub_id: str, sso_token: str) -> ResourceManagementClient:
    cred = OnBehalfOfCredential(
        tenant_id=os.environ["TENANT_ID"],
        client_id=os.environ["BOT_APP_ID"],
        client_certificate=_pfx_bytes(),     # or client_secret=...
        user_assertion=sso_token,
    )
    return ResourceManagementClient(cred, sub_id)

def make_user_aifoundry_client(endpoint: str, sso_token: str) -> AIProjectClient:
    cred = OnBehalfOfCredential(
        tenant_id=os.environ["TENANT_ID"],
        client_id=os.environ["BOT_APP_ID"],
        client_secret=os.environ["BOT_CLIENT_SECRET"],
        user_assertion=sso_token,
    )
    return AIProjectClient(endpoint=endpoint, credential=cred)
```

### 5c. App-only backend cache populator (managed identity, dev fallback)

```python
from azure.identity import ChainedTokenCredential, ManagedIdentityCredential, \
    AzureCliCredential, AzureDeveloperCliCredential

# Mirrors the repo's ChainedTokenCredential pattern (NOT DefaultAzureCredential)
def app_credential():
    if os.getenv("ENVIRONMENT", "").lower() == "development":
        return ChainedTokenCredential(AzureCliCredential(), AzureDeveloperCliCredential())
    return ManagedIdentityCredential(client_id=os.environ["UAMI_CLIENT_ID"])

cred = app_credential()
arm   = ResourceManagementClient(cred, sub_id)            # ARM Reader role on tenant root MG
graph = GraphServiceClient(credentials=cred,              # App perms: Application.Read.All
                           scopes=["https://graph.microsoft.com/.default"])
ai    = AIProjectClient(endpoint=ep, credential=cred)     # Cognitive Services Reader RBAC
```

## Recommended auth topology (one paragraph)

Use a hybrid model: a backend ingestion worker running with a **user-assigned managed identity** (mirroring the repo's existing `ChainedTokenCredential`/`ManagedIdentityCredential` pattern) holds **application permissions** for ARM (Reader at tenant root MG), Graph (`Application.Read.All`), Cognitive Services (Reader), and Power Platform admin (service principal added as PP admin), and refreshes a Cosmos-backed tenant inventory every 10–15 minutes. The Teams bot (separate Entra app exposing `access_as_user`) runs in a confidential client and uses **OBO with `OnBehalfOfCredential` per resource** only to (a) call Graph `/me` to resolve the user's group/role membership and (b) optionally fetch live ARM details for a specific resource the user drills into. The cache is filtered server-side by the user's RBAC scope before being returned, eliminating data-leak risk while keeping per-request latency low and avoiding per-user multi-resource OBO storms.

## Open questions

1. Does `mcp-server/auth.py` exist on a different branch, or is the copilot-instructions reference stale? Confirm whether to align with an existing token-validation module before implementing.
2. Power Platform admin API: will the bot's service principal be granted PP admin role, or must we strictly use OBO and require the calling user to be a PP admin?
3. Is the inventory expected to span multiple tenants (ISV scenario) or a single tenant? Multi-tenant changes consent strategy (per-tenant admin consent + per-tenant managed identity replaced by federated credentials).
4. SLA for inventory freshness — if < 1 minute is required, app-only cache is insufficient and we need per-user OBO + ARM change notifications (Event Grid).
5. Token cache backing store for the bot under scale-out: in-memory MSAL cache won't survive multi-instance; need Redis-backed `SerializableTokenCache` or per-request acquisition.
6. Certificate vs client secret for the bot confidential client — confirm Key Vault + managed-identity-fronted certificate retrieval is acceptable.

## Recommended next research (not done)

- [ ] Locate or create `mcp-server/auth.py` and align JWT validation logic with bot SSO assertion validation.
- [ ] Validate exact scope strings for Azure AI Projects data plane in current SDK version (`azure-ai-projects`).
- [ ] Prototype `TeamsSSOTokenExchangeMiddleware` wiring with `OAuthPrompt` fallback for `consent_required`.
- [ ] Benchmark Cosmos cache shape for tenant inventory (partition key by subscription vs by resource type).
- [ ] Confirm Power Platform BAP API scope and whether service principal authentication is GA for admin endpoints in the target tenant.
