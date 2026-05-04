targetScope = 'resourceGroup'

@description('Azure region for resource-group-scoped resources.')
param location string = resourceGroup().location

@description('Short prefix for generated resource names.')
@minLength(3)
@maxLength(12)
param namePrefix string = 'teamsbot'

@description('Environment moniker (dev, test, prod).')
@allowed([
  'dev'
  'test'
  'prod'
])
param environmentName string = 'dev'

@description('Microsoft App Id (Entra app client id) for the bot. Created out-of-band by scripts/deploy-teams-bot.ps1.')
param botAppId string

@description('Tenant id of the Entra app backing the bot (SingleTenant).')
param tenantId string = subscription().tenantId

@description('HMAC signing key for HMAC-signed Adaptive Card state. Stored in Key Vault.')
@secure()
param cardStateHmacKey string

@description('Base64-encoded PFX bytes for the OBO signing certificate. Stored in Key Vault.')
@secure()
param oboCertPfxB64 string

@description('Optional resource id of an existing Log Analytics workspace. When empty, a new workspace is created.')
param existingLogAnalyticsWorkspaceId string = ''

@description('Container image to deploy. Use the bootstrap public image on first deploy; re-deploy with the ACR-built image after az acr build.')
param containerImage string = 'mcr.microsoft.com/azuredocs/aci-helloworld:latest'

@description('Foundry project endpoint passed to the bot at runtime (clarifier agent).')
param foundryProjectEndpoint string = ''

@description('Foundry clarifier agent id passed to the bot at runtime.')
param clarifierAgentId string = ''

@description('OAuth connection name configured on the Bot Service (Azure Active Directory v2).')
param aadConnectionName string = 'AAD'

@description('Tags applied to all resources.')
param tags object = {
  environment: environmentName
  workload: 'agent-finder-bot'
}

var resourceToken = toLower(uniqueString(subscription().id, resourceGroup().id, environmentName, namePrefix))
var shortToken = substring(resourceToken, 0, 8)

var uamiName = '${namePrefix}-uami-${shortToken}'
var acrName = take('cr${replace(namePrefix, '-', '')}${shortToken}', 50)
var lawName = '${namePrefix}-law-${shortToken}'
var appInsightsName = '${namePrefix}-ai-${shortToken}'
var keyVaultName = take('kv-${replace(namePrefix, '-', '')}-${shortToken}', 24)
var acaEnvName = '${namePrefix}-env-${shortToken}'
var acaAppName = '${namePrefix}-app-${shortToken}'
var botServiceName = '${namePrefix}-bot-${shortToken}'

module identity 'modules/uami.bicep' = {
  name: 'deploy-uami'
  params: {
    name: uamiName
    location: location
    tags: tags
  }
}

module observability 'modules/insights.bicep' = {
  name: 'deploy-insights'
  params: {
    workspaceName: lawName
    appInsightsName: appInsightsName
    location: location
    tags: tags
    existingWorkspaceId: existingLogAnalyticsWorkspaceId
  }
}

module registry 'modules/registry.bicep' = {
  name: 'deploy-registry'
  params: {
    name: acrName
    location: location
    tags: tags
    uamiPrincipalId: identity.outputs.principalId
  }
}

module vault 'modules/keyvault.bicep' = {
  name: 'deploy-keyvault'
  params: {
    name: keyVaultName
    location: location
    tags: tags
    tenantId: tenantId
    uamiPrincipalId: identity.outputs.principalId
    cardStateHmacKey: cardStateHmacKey
    oboCertPfxB64: oboCertPfxB64
  }
}

module acaEnv 'modules/aca-env.bicep' = {
  name: 'deploy-aca-env'
  params: {
    name: acaEnvName
    location: location
    tags: tags
    logAnalyticsWorkspaceId: observability.outputs.workspaceId
  }
}

module acaApp 'modules/aca-app.bicep' = {
  name: 'deploy-aca-app'
  params: {
    name: acaAppName
    location: location
    tags: tags
    environmentId: acaEnv.outputs.id
    containerImage: containerImage
    acrLoginServer: registry.outputs.loginServer
    uamiId: identity.outputs.id
    uamiClientId: identity.outputs.clientId
    botAppId: botAppId
    botTenantId: tenantId
    keyVaultName: vault.outputs.name
    appInsightsConnectionString: observability.outputs.connectionString
    foundryProjectEndpoint: foundryProjectEndpoint
    clarifierAgentId: clarifierAgentId
    aadConnectionName: aadConnectionName
  }
}

module bot 'modules/bot-service.bicep' = {
  name: 'deploy-bot-service'
  params: {
    name: botServiceName
    displayName: 'Agent Finder Bot (${environmentName})'
    tags: tags
    msaAppId: botAppId
    msaAppTenantId: tenantId
    endpoint: 'https://${acaApp.outputs.fqdn}/api/messages'
    appInsightsInstrumentationKey: observability.outputs.instrumentationKey
    appInsightsResourceId: observability.outputs.appInsightsId
  }
}

output containerAppName string = acaApp.outputs.name
output containerAppFqdn string = acaApp.outputs.fqdn
output messagingEndpoint string = 'https://${acaApp.outputs.fqdn}/api/messages'
output acrName string = registry.outputs.name
output acrLoginServer string = registry.outputs.loginServer
output keyVaultName string = vault.outputs.name
output keyVaultUri string = vault.outputs.uri
output appInsightsName string = observability.outputs.appInsightsName
output appInsightsConnectionString string = observability.outputs.connectionString
output uamiId string = identity.outputs.id
output uamiName string = identity.outputs.name
output uamiClientId string = identity.outputs.clientId
output uamiPrincipalId string = identity.outputs.principalId
output botResourceId string = bot.outputs.id
output botName string = bot.outputs.name
