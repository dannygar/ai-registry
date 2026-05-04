targetScope = 'resourceGroup'

@description('Key Vault name.')
@minLength(3)
@maxLength(24)
param name string

@description('Azure region.')
param location string

@description('Tags applied to the vault.')
param tags object = {}

@description('Tenant id used for access checks.')
param tenantId string

@description('Principal id of the user-assigned managed identity that needs Key Vault Secrets User.')
param uamiPrincipalId string

@description('HMAC signing key for HMAC-signed Adaptive Card state.')
@secure()
param cardStateHmacKey string

@description('Base64-encoded PFX bytes for the OBO signing certificate.')
@secure()
param oboCertPfxB64 string

// Key Vault Secrets User built-in role definition id.
var kvSecretsUserRoleId = '4633458b-17de-408a-b874-0445c86b69e6'

resource vault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: name
  location: location
  tags: tags
  properties: {
    tenantId: tenantId
    sku: {
      family: 'A'
      name: 'standard'
    }
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 7
    enablePurgeProtection: false
    publicNetworkAccess: 'Enabled'
  }
}

resource hmacSecret 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = {
  parent: vault
  name: 'card-state-hmac-key'
  properties: {
    value: cardStateHmacKey
    contentType: 'application/octet-stream;base64'
  }
}

resource oboPfxSecret 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = {
  parent: vault
  name: 'obo-cert-pfx-b64'
  properties: {
    value: oboCertPfxB64
    contentType: 'application/x-pkcs12;base64'
  }
}

resource secretsUser 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(vault.id, uamiPrincipalId, kvSecretsUserRoleId)
  scope: vault
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', kvSecretsUserRoleId)
    principalId: uamiPrincipalId
    principalType: 'ServicePrincipal'
  }
}

output id string = vault.id
output name string = vault.name
output uri string = vault.properties.vaultUri
output cardStateHmacSecretName string = hmacSecret.name
output oboCertPfxSecretName string = oboPfxSecret.name
