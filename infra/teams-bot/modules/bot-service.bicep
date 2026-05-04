targetScope = 'resourceGroup'

@description('Bot Service (channel registration) name.')
param name string

@description('Bot Service display name shown in Teams admin tooling.')
param displayName string = name

@description('Azure region for the Bot Service. Bot Service is global; use "global".')
@allowed([
  'global'
])
param location string = 'global'

@description('Tags applied to the bot.')
param tags object = {}

@description('Microsoft App Id (Entra app client id) backing the bot.')
param msaAppId string

@description('Microsoft App tenant id. Required for SingleTenant.')
param msaAppTenantId string

@description('Messaging endpoint that the channel posts activities to.')
param endpoint string

@description('Application Insights instrumentation key for bot telemetry.')
param appInsightsInstrumentationKey string = ''

@description('Application Insights resource id (used by bot diagnostics).')
param appInsightsResourceId string = ''

@description('Sku name for the Bot Service.')
@allowed([
  'F0'
  'S1'
])
param sku string = 'S1'

resource botService 'Microsoft.BotService/botServices@2022-09-15' = {
  name: name
  location: location
  tags: tags
  kind: 'azurebot'
  sku: {
    name: sku
  }
  properties: {
    displayName: displayName
    endpoint: endpoint
    msaAppId: msaAppId
    msaAppType: 'SingleTenant'
    msaAppTenantId: msaAppTenantId
    developerAppInsightKey: empty(appInsightsInstrumentationKey) ? null : appInsightsInstrumentationKey
    developerAppInsightsApplicationId: empty(appInsightsResourceId) ? null : appInsightsResourceId
    isCmekEnabled: false
    publicNetworkAccess: 'Enabled'
    schemaTransformationVersion: '1.3'
    disableLocalAuth: false
  }
}

resource teamsChannel 'Microsoft.BotService/botServices/channels@2022-09-15' = {
  parent: botService
  name: 'MsTeamsChannel'
  location: location
  properties: {
    channelName: 'MsTeamsChannel'
    properties: {
      isEnabled: true
    }
  }
}

output id string = botService.id
output name string = botService.name
