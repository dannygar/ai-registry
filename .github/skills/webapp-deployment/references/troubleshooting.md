# Troubleshooting Guide

Solutions for common issues when deploying the Trading AI Assistant web application.

## Container Won't Start

**Symptoms:** Container App shows unhealthy or restarts continuously

**Diagnostic Steps:**

```powershell
# Check container logs
az containerapp logs show -n <container-app-name> -g <resource-group>
```

**Common Causes:**
- Missing environment variables
- Invalid AI Foundry endpoint
- Docker image build failure

**Solutions:**
1. Verify environment variables are set correctly
2. Check the AI Foundry endpoint URL format
3. Redeploy with fresh build

## Health Check Failing

**Symptoms:** Deployment completes but health check fails

**Diagnostic Steps:**
1. Verify `/api/health` endpoint works locally:
   ```powershell
   cd web-app
   pip install -r requirements.txt
   flask run --debug
   # Test: curl http://localhost:5000/api/health
   ```

2. Check container logs for startup errors

3. Verify AI Foundry endpoint configuration

## Cannot Connect to AI Foundry

**Symptoms:** 401 or 403 errors when calling AI Foundry APIs

**Diagnostic Steps:**

```powershell
# Check managed identity
az containerapp show -n <name> -g <rg> --query "identity"

# List role assignments
az role assignment list --scope <ai-foundry-resource-id>
```

**Solutions:**
1. Verify AI Foundry endpoint URL is correct
2. Run postprovision hook to assign "Cognitive Services User" role:
   ```powershell
   .\hooks\postprovision.ps1 `
       -ContainerAppName "<name>" `
       -ResourceGroup "<rg>" `
       -AIFoundryResourceGroup "<ai-rg>" `
       -AIFoundryResourceName "<ai-name>"
   ```
3. Verify agent name matches exactly

## Entra ID Authentication Issues

### Login Fails

**Cause:** Redirect URIs not configured

**Solution:**
1. Check app registration in Azure Portal > App registrations
2. Verify redirect URIs include:
   - `http://localhost:5000`
   - `http://localhost:5000/auth/callback`
   - `https://<deployed-url>.azurecontainerapps.io`
   - `https://<deployed-url>.azurecontainerapps.io/auth/callback`

### Token Validation Fails

**Cause:** Client ID mismatch

**Solution:**
```powershell
# Check environment variables on Container App
az containerapp show -n <name> -g <rg> --query "properties.template.containers[0].env"
```

Verify `ENTRA_CLIENT_ID` and `ENTRA_TENANT_ID` are set correctly.

### User Not Authorized

**Cause:** User not in same Entra ID tenant

**Solution:** Ensure user is member of the same tenant as the app registration.

### Scope Errors

**Cause:** API scope not exposed or pre-authorized

**Solution:**
1. Go to Azure Portal > App registrations > your app > Expose an API
2. Verify `Chat.ReadWrite` scope exists
3. Add client app to authorized applications

## Discovery Issues

### No AI Foundry Resources Found

**Cause:** Wrong subscription or no resources

**Solution:**
```powershell
# List all AI Services resources
az cognitiveservices account list --query "[?kind=='AIServices']" -o table
```

### Agent Not Found

**Cause:** Agent name mismatch or not created

**Solution:**
1. Check agent exists in AI Foundry Studio
2. Verify agent name matches `AGENT_NAME` environment variable

## Build Issues

### Docker Build Fails

**Cause:** Missing dependencies or network issues

**Solution:**
```powershell
# Build locally first
cd web-app
docker build -t trading-webapp:test .
```

### ACR Push Fails

**Cause:** Authentication or permission issues

**Solution:**
```powershell
# Login to ACR
az acr login --name <acr-name>

# Verify push permissions
az acr repository list --name <acr-name>
```

## Useful Diagnostic Commands

```powershell
# View all container logs
az containerapp logs show -n <name> -g <rg> --follow

# Check Container App configuration
az containerapp show -n <name> -g <rg>

# Get Container App URL
az containerapp show -n <name> -g <rg> --query "properties.configuration.ingress.fqdn" -o tsv

# Check revision status
az containerapp revision list -n <name> -g <rg> -o table

# Restart container
az containerapp revision restart -n <name> -g <rg>
```
