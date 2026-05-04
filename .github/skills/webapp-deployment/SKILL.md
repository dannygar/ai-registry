---
name: webapp-deployment
description: Deploy the Trading AI Assistant web application to Azure Container Apps. Use when asked to deploy, redeploy, or configure the web app, set up Entra ID authentication, discover AI Foundry resources, assign RBAC permissions, troubleshoot Container App issues, or configure infrastructure. Supports Azure Developer CLI (azd), Docker, ACR, and managed identity patterns.
license: Complete terms in LICENSE.txt
---

# Trading AI Assistant - Web App Deployment

Deploy the Trading AI Assistant web application to Azure Container Apps with Azure AI Foundry integration.

## When to Use This Skill

- Deploy or redeploy the web application to Azure
- Configure Microsoft Entra ID authentication for enterprise users
- Auto-discover AI Foundry resources and agents
- Assign RBAC permissions for Container App managed identity
- Set up infrastructure (ACR, Container Apps Environment, Log Analytics)
- Troubleshoot deployment or Container App issues
- Configure environment variables or scaling

## Prerequisites

| Requirement | Description | Installation |
|-------------|-------------|--------------|
| Azure CLI | Command-line interface for Azure | [Install Azure CLI](https://docs.microsoft.com/cli/azure/install-azure-cli) |
| Azure Developer CLI (azd) | Developer CLI for Azure | [Install azd](https://aka.ms/azd) |
| Docker | Container builds (optional - ACR fallback available) | [Install Docker](https://docs.docker.com/get-docker/) |
| Azure Subscription | Permissions to create Container Apps, ACR | Azure Portal |
| Azure AI Foundry | Existing project with trading-ledger agent | Azure AI Foundry Studio |

## Quick Start Workflows

### Deploy with Auto-Discovery (Recommended)

```powershell
.\scripts\deploy-webapp.ps1
```

This automatically:
1. Discovers AI Foundry resources
2. Validates RBAC permissions
3. Deploys infrastructure
4. Builds and pushes Docker image
5. Assigns 'Cognitive Services User' role

### Deploy with Entra ID Authentication

```powershell
.\scripts\deploy-webapp.ps1 -EnableEntraAuth
```

### Code-Only Deployment (Skip Infrastructure)

```powershell
.\scripts\deploy-webapp.ps1 -SkipInfrastructure -SkipDiscovery
```

See [deployment-workflows.md](./references/deployment-workflows.md) for complete workflow details.

## Step-by-Step Workflows

### Basic Deployment

| Step | Command | Description |
|------|---------|-------------|
| 1 | `.\scripts\deploy-webapp.ps1` | Run deployment script |
| 2 | Select AI Foundry resource | When prompted (if multiple exist) |
| 3 | Verify deployment | Check Container App URL |

### Manual RBAC Assignment

```powershell
.\hooks\postprovision.ps1 `
    -ContainerAppName "ca-trading-webapp-xxx" `
    -ResourceGroup "rg-webapp-dev" `
    -AIFoundryResourceGroup "rg-ai-foundry" `
    -AIFoundryResourceName "my-ai-foundry"
```

See [deployment-workflows.md](./references/deployment-workflows.md#hooks-system) for hook scripts documentation.

## Configuration

### Environment Variables

Create `web-app/.env`:

```bash
# AI Foundry Configuration
AI_FOUNDRY_ENDPOINT=https://your-endpoint.services.ai.azure.com/api/projects/your-project
AGENT_NAME=trading-ledger

# Entra ID Authentication (optional)
ENTRA_CLIENT_ID=<your-client-id>
ENTRA_TENANT_ID=<your-tenant-id>

# Flask configuration
FLASK_SECRET_KEY=your-secret-key-here
```

## Script Parameters

| Parameter | Description | Default |
|-----------|-------------|---------|
| `-EnvironmentName` | Base name for Azure resources | `"trading-webapp-dev"` |
| `-Location` | Azure region | `"eastus2"` |
| `-AIFoundryEndpoint` | AI Foundry endpoint URL (auto-discovers if not set) | None |
| `-AgentName` | AI Foundry agent name | `"trading-ledger"` |
| `-SkipInfrastructure` | Skip Bicep deployment | `$false` |
| `-SkipDiscovery` | Skip AI Foundry auto-discovery | `$false` |
| `-EnableEntraAuth` | Enable Entra ID authentication | `$false` |
| `-NonInteractive` | CI/CD pipeline mode | `$false` |

See [parameter-reference.md](./references/parameter-reference.md) for complete parameter documentation.

## Troubleshooting

| Issue | Cause | Solution |
|-------|-------|----------|
| Container won't start | Configuration error | Check logs: `az containerapp logs show -n <name> -g <rg>` |
| Health check failing | Startup error | Verify `/api/health` endpoint works locally |
| Cannot connect to AI Foundry | RBAC missing | Run postprovision hook to assign role |
| Login fails | Redirect URIs missing | Check Entra app registration configuration |
| Token validation fails | Wrong client ID | Verify ENTRA_CLIENT_ID in environment |

See [troubleshooting.md](./references/troubleshooting.md) for detailed troubleshooting steps.

## Useful Commands

```powershell
# View container logs
az containerapp logs show -n <name> -g <rg> --follow

# Get Container App URL
az containerapp show -n <name> -g <rg> --query "properties.configuration.ingress.fqdn" -o tsv

# Restart container
az containerapp revision restart -n <name> -g <rg>

# Scale container
az containerapp update -n <name> -g <rg> --min-replicas 1 --max-replicas 5
```

## Architecture

- **Azure Container Apps** - Serverless container hosting (always-on: 1-5 replicas)
- **Azure Container Registry** - Private container image storage
- **Log Analytics Workspace** - Application logging
- **Application Insights** - Performance monitoring
- **Managed Identity** - System-assigned for Azure AI Foundry access
- **Microsoft Entra ID** (Optional) - Single-tenant authentication

## References

- [Deployment Workflows](./references/deployment-workflows.md) - Complete deployment procedures
- [Parameter Reference](./references/parameter-reference.md) - All script parameters
- [Troubleshooting Guide](./references/troubleshooting.md) - Common issues and solutions
- [Infrastructure Details](./references/infrastructure.md) - Bicep templates and configuration
- [Azure Container Apps Documentation](https://docs.microsoft.com/azure/container-apps/)
- [Azure AI Foundry Documentation](https://docs.microsoft.com/azure/ai-studio/)
