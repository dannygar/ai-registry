# Troubleshooting Guide

Detailed troubleshooting procedures for MCP server deployment issues.

## Error: "401 Unauthorized"

**Causes:**
- Entra ID authentication not enabled
- AI Foundry identity missing role assignment
- Audience mismatch

**Solutions:**

1. Verify Entra ID authentication is enabled:
   ```powershell
   az webapp auth show --name $functionAppName --resource-group $resourceGroup
   ```

2. Check AI Foundry identity has proper role assignment:
   ```powershell
   az role assignment list --assignee $aiProjectIdentity --scope $functionAppId -o table
   ```

3. Confirm audience matches function app URL:
   ```powershell
   az webapp auth show --name $functionAppName --resource-group $resourceGroup --query "platform.enabled"
   ```

## Error: "403 Forbidden"

**Causes:**
- Missing or incorrect role assignment

**Solutions:**

1. Verify role assignment:
   ```powershell
   az role assignment list --assignee $aiProjectIdentity --scope $functionAppId
   ```

2. Ensure "Azure Functions Invoker" or "Website Contributor" role is assigned:
   ```powershell
   az role assignment create `
     --assignee $aiProjectIdentity `
     --role "Website Contributor" `
     --scope $functionAppId
   ```

## Error: "MCP server not responding"

**Causes:**
- Function app not running
- Environment variables not set
- Network issues

**Solutions:**

1. Check function app logs:
   ```powershell
   az functionapp log tail --name $functionAppName --resource-group $resourceGroup
   ```

2. Verify environment variables:
   ```powershell
   az functionapp config appsettings list --name $functionAppName --resource-group $resourceGroup -o table
   ```

3. Test with function key first to isolate auth vs. application issues

## Error: "InternalServerError" when testing MCP tools

**Causes:**
- Python runtime not configured
- Missing dependencies
- Deployment issues

**Solutions:**

1. Check Python runtime configuration:
   ```powershell
   az functionapp config show --name $functionAppName --resource-group $resourceGroup --query "{linuxFxVersion:linuxFxVersion}" -o json
   ```

2. If `linuxFxVersion` is empty or null, configure manually:
   - Via Azure Portal: Configuration → General settings → Stack: Python 3.12
   - Or redeploy: `azd up`

**Common causes:**
- Python runtime version not set (should be `PYTHON|3.12`)
- Missing or incorrect `requirements.txt` in `src/` directory
- Deployment failed to install dependencies
- Function app needs restart after configuration change

## Error: "Missing environment variables"

**Causes:**
- Secrets not configured
- Key Vault access denied

**Solutions:**

1. Verify settings are present:
   ```powershell
   az functionapp config appsettings list --name $functionAppName --resource-group $resourceGroup -o table
   ```

2. If using Key Vault, check managed identity has access:
   ```powershell
   az keyvault show --name $keyVaultName --query "properties.accessPolicies"
   ```

3. Set secrets directly if needed:
   ```powershell
   az functionapp config appsettings set `
     --name $functionAppName `
     --resource-group $resourceGroup `
     --settings "ACCOUNT=<username>" "PASSWORD=<password>"
   ```

## Common Diagnostic Commands

```powershell
# View function app status
az functionapp show --name $functionAppName --resource-group $resourceGroup --query "state"

# Check authentication configuration
az webapp auth show --name $functionAppName --resource-group $resourceGroup

# List all app settings
az functionapp config appsettings list --name $functionAppName --resource-group $resourceGroup -o table

# Restart function app
az functionapp restart --name $functionAppName --resource-group $resourceGroup

# View logs
az functionapp log tail --name $functionAppName --resource-group $resourceGroup
```
