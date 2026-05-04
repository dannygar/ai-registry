# Deployment Workflows

Detailed deployment procedures for the Trading AI Assistant web application.

## Auto-Discovery Deployment (Recommended)

```powershell
.\scripts\deploy-webapp.ps1
```

### What Happens

1. **Pre-provision hook** - Discovers AI Foundry resources in your subscription
2. **Prompt for selection** - If multiple resources exist
3. **Agent discovery** - Lists agents in the selected project
4. **RBAC validation** - Checks if user can assign roles
5. **Configuration save** - Updates `web-app/.env` for local development
6. **Resource group creation** - Creates new Azure resource group
7. **Infrastructure deployment** - ACR, Container Apps Environment, Log Analytics
8. **Docker build** - Build and push the Docker image
9. **Container App deployment** - Deploy with always-on configuration (1-5 replicas)
10. **Post-provision hook** - Assigns 'Cognitive Services User' role
11. **Health check** - Verify deployment

## Deploy with Entra ID Authentication

```powershell
.\scripts\deploy-webapp.ps1 -EnableEntraAuth
```

Additional steps:
1. **Creates Entra ID app registration** (SPA with PKCE flow)
2. **Configures redirect URIs** for localhost and deployed URL
3. **Exposes Chat.ReadWrite scope** for API access
4. **Passes Entra config** to the Container App

## Deploy with Manual Configuration

```powershell
.\scripts\deploy-webapp.ps1 -AIFoundryEndpoint "https://your-endpoint.services.ai.azure.com/api/projects/your-project"
```

## Deploy to Specific Region

```powershell
.\scripts\deploy-webapp.ps1 `
    -EnvironmentName "trading-webapp-prod" `
    -Location "westus2"
```

## Non-Interactive Deployment

For CI/CD pipelines:

```powershell
.\scripts\deploy-webapp.ps1 -NonInteractive
```

## Code-Only Deployment

For subsequent deployments after initial setup:

```powershell
.\scripts\deploy-webapp.ps1 -SkipInfrastructure -SkipDiscovery
```

## Reuse Existing Resource Group

```powershell
.\scripts\deploy-webapp.ps1 -ExistingResourceGroup "rg-my-existing-rg"
```

## Hooks System

The deployment uses a hooks-based system for AI Foundry discovery and RBAC configuration.

### Hook Scripts Structure

```
hooks/
├── preprovision.ps1           # Pre-provision: AI Foundry discovery & Entra setup
├── postprovision.ps1          # Post-provision: RBAC assignment & redirect URIs
└── modules/
    ├── Get-AIFoundryAgents.ps1       # Agent discovery module
    └── New-EntraAppRegistration.ps1  # Entra ID app registration
```

### Pre-Provision Hook

Run before infrastructure deployment:

```powershell
.\hooks\preprovision.ps1 -EnvironmentName "trading-webapp-dev"
```

**Features:**
- Resource Discovery - Lists all AI Foundry resources (`kind='AIServices'`)
- Interactive Selection - Prompts user if multiple resources exist
- Project Discovery - Finds projects in the selected resource
- RBAC Validation - Checks if user can assign roles
- Agent Discovery - Uses `Get-AIFoundryAgents.ps1` to list agents
- Entra ID Setup - Optionally creates app registration
- Configuration Save - Updates `web-app/.env`

### Post-Provision Hook

Run after Container App deployment:

```powershell
.\hooks\postprovision.ps1 `
    -ContainerAppName "ca-trading-webapp-xxx" `
    -ResourceGroup "rg-webapp-dev" `
    -AIFoundryResourceGroup "rg-ai-foundry" `
    -AIFoundryResourceName "my-ai-foundry"
```

**Features:**
- Identity Retrieval - Gets Container App's managed identity principal ID
- Role Assignment - Assigns 'Cognitive Services User' role
- Redirect URI Update - Adds deployed URL to Entra app registration
- Verification - Confirms the role assignment was successful

### Agent Discovery Module

```powershell
$agents = & ".\hooks\modules\Get-AIFoundryAgents.ps1" `
    -ProjectEndpoint "https://your-endpoint.services.ai.azure.com/api/projects/your-project"

$agents | ForEach-Object { Write-Host $_.name }
```

## Legacy Scripts (Deprecated)

```powershell
# Legacy discovery script
.\scripts\discover-ai-foundry.ps1

# Legacy RBAC assignment
.\scripts\assign-ai-foundry-rbac.ps1 `
    -ContainerAppName "ca-trading-webapp-xxx" `
    -ResourceGroup "rg-webapp-dev" `
    -AIFoundryResourceGroup "rg-ai-foundry" `
    -AIFoundryResourceName "my-ai-foundry"
```
