targetScope = 'resourceGroup'

@description('Container App name.')
param name string

@description('Azure region.')
param location string

@description('Tags applied to the container app.')
param tags object = {}

@description('Resource id of the Container Apps managed environment.')
param environmentId string

@description('Container image reference (registry/repository:tag). Use a public bootstrap image on first deploy.')
param containerImage string

@description('Login server of the Azure Container Registry holding the runtime image.')
param acrLoginServer string

@description('Resource id of the user-assigned managed identity used for image pull and secret references.')
param uamiId string

@description('Client id of the user-assigned managed identity (passed to the container as UAMI_CLIENT_ID).')
param uamiClientId string

@description('Bot Entra app (msaAppId) client id.')
param botAppId string

@description('Bot Entra app tenant id (single-tenant).')
param botTenantId string

@description('Key Vault name where bot secrets live.')
param keyVaultName string

@description('Application Insights connection string.')
@secure()
param appInsightsConnectionString string

@description('Foundry project endpoint for the clarifier agent.')
param foundryProjectEndpoint string = ''

@description('Foundry clarifier agent id.')
param clarifierAgentId string = ''

@description('Bot Service OAuth Connection name (Azure Active Directory v2).')
param aadConnectionName string = 'AAD'

@description('Target port the container listens on for HTTP ingress.')
param targetPort int = 3978

@description('Minimum replicas.')
@minValue(0)
param minReplicas int = 1

@description('Maximum replicas.')
@minValue(1)
param maxReplicas int = 3

resource containerApp 'Microsoft.App/containerApps@2024-03-01' = {
  name: name
  location: location
  tags: tags
  identity: {
    type: 'SystemAssigned, UserAssigned'
    userAssignedIdentities: {
      '${uamiId}': {}
    }
  }
  properties: {
    managedEnvironmentId: environmentId
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: targetPort
        transport: 'auto'
        allowInsecure: false
        traffic: [
          {
            latestRevision: true
            weight: 100
          }
        ]
      }
      registries: [
        {
          server: acrLoginServer
          identity: uamiId
        }
      ]
      secrets: [
        {
          name: 'app-insights-connection-string'
          value: appInsightsConnectionString
        }
      ]
    }
    template: {
      containers: [
        {
          name: 'agent-finder-bot'
          image: containerImage
          env: [
            { name: 'ENVIRONMENT', value: 'production' }
            { name: 'PORT', value: string(targetPort) }
            { name: 'BOT_APP_ID', value: botAppId }
            { name: 'BOT_TENANT_ID', value: botTenantId }
            { name: 'TENANT_ID', value: botTenantId }
            { name: 'UAMI_CLIENT_ID', value: uamiClientId }
            { name: 'KEY_VAULT_NAME', value: keyVaultName }
            { name: 'KEY_VAULT_URL', value: 'https://${keyVaultName}${environment().suffixes.keyvaultDns}/' }
            { name: 'CARD_STATE_HMAC_KEY_NAME', value: 'card-state-hmac-key' }
            { name: 'OBO_CERT_PFX_SECRET_NAME', value: 'obo-cert-pfx-b64' }
            { name: 'AAD_CONNECTION_NAME', value: aadConnectionName }
            { name: 'FOUNDRY_PROJECT_ENDPOINT', value: foundryProjectEndpoint }
            { name: 'CLARIFIER_AGENT_ID', value: clarifierAgentId }
            { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', secretRef: 'app-insights-connection-string' }
          ]
          resources: {
            cpu: json('0.5')
            memory: '1Gi'
          }
          probes: [
            {
              type: 'Liveness'
              httpGet: {
                path: '/healthz'
                port: targetPort
              }
              initialDelaySeconds: 10
              periodSeconds: 30
              failureThreshold: 3
            }
            {
              type: 'Readiness'
              httpGet: {
                path: '/readyz'
                port: targetPort
              }
              initialDelaySeconds: 5
              periodSeconds: 10
              failureThreshold: 3
            }
          ]
        }
      ]
      scale: {
        minReplicas: minReplicas
        maxReplicas: maxReplicas
      }
    }
  }
}

output id string = containerApp.id
output name string = containerApp.name
output fqdn string = containerApp.properties.configuration.ingress.fqdn
output principalId string = containerApp.identity.principalId
