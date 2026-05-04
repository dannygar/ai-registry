# Deployment Workflows

Complete step-by-step deployment procedures for the Tastytrade MCP Server.

## Step 1: Get Function App Details

```powershell
# Get deployment outputs
azd env get-values

# Note the following values:
# - AZURE_FUNCTION_NAME: Your function app name
# - AZURE_LOCATION: Deployment region
# - AZURE_TENANT_ID: Your tenant ID
```

Or retrieve them directly:

```powershell
# Get function app name
$functionAppName = az functionapp list --query "[?tags.\"azd-env-name\"=='<your-env-name>'].name" -o tsv

# Get resource group
$resourceGroup = az functionapp list --query "[?name=='$functionAppName'].resourceGroup" -o tsv

echo "Function App: $functionAppName"
echo "Resource Group: $resourceGroup"
```

## Step 2: Enable Microsoft Entra ID Authentication

### Automated Setup (Recommended)

```powershell
# Option 1: Set up authentication only (assign app role later)
.\scripts\setup-auth.ps1

# Option 2: Set up auth AND grant app role to AI Foundry identity
.\scripts\setup-auth.ps1 -AIFoundryManagedIdentityId <principal-id>
```

The script performs:
- Creates Azure AD app registration with workforce configuration
- Configures multi-tenant authentication (AzureADMultipleOrgs)
- Creates client secret with 180-day expiration
- Adds **App Role** "Access.Function.MCP" for service-to-service auth
- Configures "Allow requests from any application"
- Adds Microsoft Graph User.Read delegated permission
- Exposes API with `user_impersonation` scope
- Configures Function App authentication (HTTP 401 for unauthenticated)
- Enables token store
- Updates `WEBSITE_AUTH_PRM_DEFAULT_WITH_SCOPES` app setting
- **Optionally** grants app role to AI Foundry managed identity

**Save the client secret displayed during setup!**

### Manual Setup (Alternative)

#### Using Azure Portal

1. Navigate to your Function App in the Azure Portal
2. Go to **Settings** → **Authentication**
3. Click **Add identity provider**
4. Select **Microsoft**
5. Configure:
   - **Configuration**: Workforce configuration
   - **App registration**: Create new app registration
   - **Name**: Same as function app name
   - **Client secret expiration**: 180 days
   - **Supported account types**: Multi-tenant
   - **Client application requirement**: Allow requests from any application
   - **Allow requests from any identity**: Yes
   - **Issuer restriction**: Use default restrictions based on issuer
   - **Restrict access**: Require authentication
   - **Unauthenticated requests**: HTTP 401 Unauthorized
   - **Token store**: Enabled
6. Add **User.Read** delegated permission
7. Click **Add**

## Step 3: Get AI Foundry Managed Identity

```powershell
# List AI Foundry resources
az cognitiveservices account list --query "[].{name:name, kind:kind, resourceGroup:resourceGroup, location:location}" -o table

# Or list in a specific resource group
az cognitiveservices account list --resource-group <your-resource-group> --query "[].{name:name, kind:kind}" -o table

# Get managed identity principal ID
$aiFoundryName = "<your-ai-foundry-resource-name>"
$aiProjectRg = "<your-ai-foundry-resource-group>"

$aiProjectIdentity = az cognitiveservices account show `
  --name $aiFoundryName `
  --resource-group $aiProjectRg `
  --query identity.principalId -o tsv

echo "AI Foundry Identity: $aiProjectIdentity"
```

## Step 4: Grant AI Foundry Access

```powershell
# Re-run setup script with AI Foundry identity to grant app role
.\scripts\setup-auth.ps1 -AIFoundryManagedIdentityId $aiProjectIdentity
```

This grants the **Access.Function.MCP** application permission to the AI Foundry managed identity.

## Step 5: Configure MCP Connection in Azure AI Foundry

### Get MCP Endpoint URL

```powershell
$mcpEndpoint = "https://$functionAppName.azurewebsites.net/runtime/webhooks/mcp/sse"
echo "MCP Endpoint: $mcpEndpoint"
```

### Using Azure AI Foundry Studio

1. Navigate to your AI Foundry project: https://ai.azure.com
2. Go to **Agent** → **Tools** → **MCP Servers**
3. Click **Add MCP Server**
4. Configure:
   - **Name**: `tastytrade-mcp`
   - **Transport Type**: HTTP (Server-Sent Events)
   - **Endpoint URL**: `https://<your-function-app>.azurewebsites.net/runtime/webhooks/mcp/sse`
   - **Authentication**: Microsoft Entra ID
   - **Audience**: Your function app URL
5. Click **Save**

### Using Python SDK

```python
from azure.ai.projects import AIProjectClient
from azure.identity import DefaultAzureCredential

project_client = AIProjectClient.from_connection_string(
    credential=DefaultAzureCredential(),
    conn_str="<your-ai-foundry-connection-string>"
)

mcp_config = {
    "name": "tastytrade-mcp",
    "transport_type": "sse",
    "endpoint": "https://<your-function-app>.azurewebsites.net/runtime/webhooks/mcp/sse",
    "authentication": {
        "type": "entra_id",
        "audience": "https://<your-function-app>.azurewebsites.net"
    }
}
```

## Step 6: Test the Connection

### Test from Azure Portal

1. Go to Function App → **Functions** → Any MCP function
2. Click **Test/Run**
3. Verify authentication works

### Test MCP Connection

```powershell
# Get access token
$token = az account get-access-token --resource "https://$functionAppName.azurewebsites.net" --query accessToken -o tsv

# Test endpoint
curl -H "Authorization: Bearer $token" "https://$functionAppName.azurewebsites.net/runtime/webhooks/mcp/sse"
```

### Test from AI Foundry Agent

Create a test agent in AI Foundry and run:

```
Give me the list of all transactions for today
```

## Step 7: Update Infrastructure as Code (Optional)

To make authentication permanent, update `infra/app/api.bicep`:

```bicep
@description('Enable Microsoft Entra ID authentication')
param enableEntraAuth bool = true

@description('Tenant ID for authentication')
param tenantId string = tenant().tenantId

module api 'br/public:avm/res/web/site:0.15.1' = {
  params: {
    authSettingV2Configuration: enableEntraAuth ? {
      globalValidation: {
        requireAuthentication: true
        unauthenticatedClientAction: 'Return401'
      }
      identityProviders: {
        azureActiveDirectory: {
          enabled: true
          registration: {
            openIdIssuer: 'https://login.microsoftonline.com/${tenantId}/v2.0'
            clientId: name
          }
          validation: {
            allowedAudiences: [
              'https://${name}.azurewebsites.net'
            ]
          }
        }
      }
    } : null
  }
}
```

Then redeploy:

```powershell
azd deploy
```
