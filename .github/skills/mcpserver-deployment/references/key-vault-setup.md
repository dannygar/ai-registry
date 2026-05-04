# Key Vault Setup

Configure Azure Key Vault for secure secrets management.

## Create Key Vault

```powershell
$keyVaultName = "kv-tastytrade-$((Get-Random -Maximum 9999).ToString('0000'))"
az keyvault create `
  --name $keyVaultName `
  --resource-group $resourceGroup `
  --location $AZURE_LOCATION
```

## Store Secrets

```powershell
az keyvault secret set --vault-name $keyVaultName --name "TASTYTRADE-ACCOUNT" --value "<your-username>"
az keyvault secret set --vault-name $keyVaultName --name "TASTYTRADE-PASSWORD" --value "<your-password>"
```

## Grant Function App Access

```powershell
# Get managed identity of function app
$functionIdentity = az functionapp identity show `
  --name $functionAppName `
  --resource-group $resourceGroup `
  --query principalId -o tsv

# Grant access to Key Vault
az keyvault set-policy `
  --name $keyVaultName `
  --object-id $functionIdentity `
  --secret-permissions get list
```

## Configure Key Vault References

```powershell
# Create Key Vault references
$accountRef = "@Microsoft.KeyVault(SecretUri=https://$keyVaultName.vault.azure.net/secrets/TASTYTRADE-ACCOUNT/)"
$passwordRef = "@Microsoft.KeyVault(SecretUri=https://$keyVaultName.vault.azure.net/secrets/TASTYTRADE-PASSWORD/)"

# Update function app settings
az functionapp config appsettings set `
  --name $functionAppName `
  --resource-group $resourceGroup `
  --settings "ACCOUNT=$accountRef" "PASSWORD=$passwordRef"
```

## Verify Configuration

```powershell
# List app settings (Key Vault references will show @Microsoft.KeyVault(...))
az functionapp config appsettings list `
  --name $functionAppName `
  --resource-group $resourceGroup `
  --query "[?contains(name, 'ACCOUNT') || contains(name, 'PASSWORD')]" -o table
```

## Rotate Secrets

```powershell
# Update secret in Key Vault
az keyvault secret set --vault-name $keyVaultName --name "TASTYTRADE-PASSWORD" --value "<new-password>"

# Restart function app to pick up new secret
az functionapp restart --name $functionAppName --resource-group $resourceGroup
```

## Troubleshooting

| Issue | Solution |
|-------|----------|
| Access denied to Key Vault | Verify managed identity has `get` and `list` permissions |
| Secret not resolving | Check Key Vault reference syntax is correct |
| Old value used | Restart function app after secret rotation |
