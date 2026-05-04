---
name: mcpserver-deployment
description: Deploy the Tastytrade MCP Server to Azure Functions with Microsoft Entra ID authentication for Azure AI Foundry integration. Use when asked to deploy MCP server, configure Entra authentication, grant AI Foundry access, set up app roles, configure Key Vault secrets, test MCP connections, or troubleshoot deployment issues. Supports function key and Entra ID authentication patterns.
license: Complete terms in LICENSE.txt
---

# Tastytrade MCP Server - Azure Deployment Guide

Deploy the Tastytrade MCP Server to Azure Functions and configure Microsoft Entra ID authentication for secure access from Azure AI Foundry agents.

## When to Use This Skill

- Deploy MCP server to Azure Functions
- Configure Microsoft Entra ID authentication
- Grant Azure AI Foundry access to MCP server
- Set up app roles for service-to-service auth
- Configure Key Vault for secrets
- Test MCP connections from AI Foundry
- Troubleshoot deployment or authentication issues

## Prerequisites

| Requirement | Description |
|-------------|-------------|
| Azure Functions MCP server | Deployed via `azd up` |
| Azure AI Foundry project | Created in Azure |
| Azure CLI | Installed and authenticated |
| Role permissions | Owner or User Access Administrator on subscription |

## Overview

Azure AI Foundry requires authenticated access to MCP servers. Your MCP server is deployed as an Azure Function with:
- **User-assigned managed identity** for Azure resource access
- **Function key authentication** for API access (default)
- **Microsoft Entra ID authentication** (optional, for AI Foundry)

## Quick Start Workflows

### Step 1: Get Function App Details

```powershell
azd env get-values
# Note: AZURE_FUNCTION_NAME, AZURE_LOCATION, AZURE_TENANT_ID
```

### Step 2: Enable Entra ID Authentication

```powershell
# Option 1: Set up authentication only
.\scripts\setup-auth.ps1

# Option 2: Set up auth AND grant app role to AI Foundry
.\scripts\setup-auth.ps1 -AIFoundryManagedIdentityId <principal-id>
```

### Step 3: Configure MCP in AI Foundry

```powershell
$mcpEndpoint = "https://$functionAppName.azurewebsites.net/runtime/webhooks/mcp/sse"
```

See [deployment-workflows.md](./references/deployment-workflows.md) for complete step-by-step procedures.

## Script Parameters

| Parameter | Description | Default |
|-----------|-------------|---------|
| `-EnvironmentName` | azd environment name | `"gyc-dev"` |
| `-ClientSecretExpirationDays` | Secret expiration in days | `180` |
| `-AIFoundryManagedIdentityId` | AI Foundry managed identity principal ID | None |

## Authentication Setup

The `setup-auth.ps1` script performs:

| Action | Description |
|--------|-------------|
| Create app registration | Workforce configuration, multi-tenant |
| Create client secret | 180-day expiration |
| Add app role | "Access.Function.MCP" for service-to-service auth |
| Configure permissions | Microsoft Graph User.Read |
| Expose API | `user_impersonation` scope |
| Configure Function App | HTTP 401 for unauthenticated requests |
| Enable token store | For session management |

**Save the client secret displayed during setup!**

## Get AI Foundry Managed Identity

```powershell
# List AI Foundry resources
az cognitiveservices account list --query "[].{name:name, kind:kind, resourceGroup:resourceGroup}" -o table

# Get managed identity principal ID
$aiProjectIdentity = az cognitiveservices account show `
  --name $aiFoundryName `
  --resource-group $aiProjectRg `
  --query identity.principalId -o tsv
```

## Grant AI Foundry Access

```powershell
# Grant app role (recommended)
.\scripts\setup-auth.ps1 -AIFoundryManagedIdentityId $aiProjectIdentity
```

See [granting-access.md](./references/granting-access.md) for alternative methods.

## Configure Secrets

### Option 1: App Settings (Simple)

```powershell
az functionapp config appsettings set `
  --name $functionAppName `
  --resource-group $resourceGroup `
  --settings "ACCOUNT=<username>" "PASSWORD=<password>"
```

### Option 2: Key Vault (Recommended)

See [key-vault-setup.md](./references/key-vault-setup.md) for complete Key Vault configuration.

## Troubleshooting

| Error | Cause | Solution |
|-------|-------|----------|
| 401 Unauthorized | Entra auth not enabled | Verify authentication configuration |
| 403 Forbidden | Missing role assignment | Grant app role to AI Foundry identity |
| MCP not responding | Function app issue | Check logs: `az functionapp log tail` |
| InternalServerError | Python runtime issue | Configure Python runtime in Function App |
| Missing env variables | Secrets not set | Verify app settings or Key Vault access |

See [troubleshooting.md](./references/troubleshooting.md) for detailed troubleshooting.

## Test MCP Connection

```powershell
# Get access token
$token = az account get-access-token --resource "https://$functionAppName.azurewebsites.net" --query accessToken -o tsv

# Test endpoint
curl -H "Authorization: Bearer $token" "https://$functionAppName.azurewebsites.net/runtime/webhooks/mcp/sse"
```

## Security Best Practices

| Practice | Description |
|----------|-------------|
| Use Key Vault | Store credentials in Key Vault, not app settings |
| Managed identity | Use for all Azure resource access |
| Least privilege | Use Azure Functions Invoker instead of Contributor |
| Enable logging | Log authentication failures |
| Rotate credentials | Rotate secrets regularly in Key Vault |
| Private endpoints | Use with `vnetEnabled=true` in production |

## References

- [Deployment Workflows](./references/deployment-workflows.md) - Complete deployment procedures
- [Granting Access](./references/granting-access.md) - AI Foundry access methods
- [Key Vault Setup](./references/key-vault-setup.md) - Secure secrets configuration
- [Troubleshooting](./references/troubleshooting.md) - Common issues and solutions
- [Azure Functions Authentication](https://learn.microsoft.com/azure/azure-functions/functions-authentication)
- [Azure AI Foundry MCP Integration](https://learn.microsoft.com/azure/ai-studio/how-to/configure-mcp-servers)
- [Managed Identity Best Practices](https://learn.microsoft.com/azure/active-directory/managed-identities-azure-resources/overview)
- [Azure Key Vault Integration](https://learn.microsoft.com/azure/app-service/app-service-key-vault-references)
