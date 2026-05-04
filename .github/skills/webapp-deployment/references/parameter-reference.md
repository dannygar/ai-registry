# Parameter Reference

Complete parameter documentation for all web app deployment scripts.

## deploy-webapp.ps1

| Parameter | Description | Default | Required |
|-----------|-------------|---------|----------|
| `-EnvironmentName` | Base name for Azure resources | `"trading-webapp-dev"` | No |
| `-Location` | Azure region for deployment | `"eastus2"` | No |
| `-AIFoundryEndpoint` | AI Foundry endpoint URL (optional - will auto-discover) | None | No |
| `-AgentName` | AI Foundry agent name | `"trading-ledger"` | No |
| `-ExistingResourceGroup` | Use an existing resource group | None | No |
| `-SkipInfrastructure` | Skip Bicep infrastructure deployment | `$false` | No |
| `-SkipDiscovery` | Skip AI Foundry auto-discovery | `$false` | No |
| `-SkipTest` | Skip health check after deployment | `$false` | No |
| `-NonInteractive` | Non-interactive mode for CI/CD pipelines | `$false` | No |
| `-EnableEntraAuth` | Enable Microsoft Entra ID authentication | `$false` | No |

## discover-ai-foundry.ps1

| Parameter | Description | Default | Required |
|-----------|-------------|---------|----------|
| `-SubscriptionId` | Azure subscription ID | Current subscription | No |
| `-ResourceName` | Pre-select AI Foundry resource by name | None | No |
| `-ProjectName` | Pre-select project by name | None | No |
| `-AgentName` | Pre-select agent by name | None | No |
| `-NonInteractive` | Skip prompts (use first available) | `$false` | No |
| `-OutputJson` | Output results as JSON | `$false` | No |

## assign-ai-foundry-rbac.ps1

| Parameter | Description | Default | Required |
|-----------|-------------|---------|----------|
| `-ContainerAppName` | Name of the Container App | - | Yes |
| `-ResourceGroup` | Resource group of the Container App | - | Yes |
| `-AIFoundryResourceGroup` | Resource group of AI Foundry resource | - | Yes |
| `-AIFoundryResourceName` | Name of the AI Foundry resource | - | Yes |

## preprovision.ps1

| Parameter | Description | Default | Required |
|-----------|-------------|---------|----------|
| `-EnvironmentName` | Environment name for configuration | - | Yes |
| `-EnableEntraAuth` | Enable Entra ID app registration creation | `$false` | No |

## postprovision.ps1

| Parameter | Description | Default | Required |
|-----------|-------------|---------|----------|
| `-ContainerAppName` | Name of the Container App | - | Yes |
| `-ResourceGroup` | Resource group of the Container App | - | Yes |
| `-AIFoundryResourceGroup` | Resource group of AI Foundry resource | - | Yes |
| `-AIFoundryResourceName` | Name of the AI Foundry resource | - | Yes |
| `-EntraClientId` | Entra app registration client ID (optional) | None | No |
