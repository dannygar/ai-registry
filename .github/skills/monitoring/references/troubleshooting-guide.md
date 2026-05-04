# Troubleshooting Guide

Detailed troubleshooting procedures for Azure Functions issues.

## Issue: "We were not able to load some functions in the list"

This error in the Azure Portal typically indicates:
- Function runtime startup failure
- Deployment issues
- Configuration problems
- Storage connectivity issues

### Diagnostic Steps

#### Step 1: Check Application Insights Live Metrics

Navigate to: Azure Portal → Your Function App → Application Insights → Live Metrics

Look for:
- Any exceptions or errors
- Request failures
- Dependency failures (especially to storage)

#### Step 2: Query Function App Logs

Navigate to: Azure Portal → Your Function App → Logs

Run this Kusto query:

```kusto
FunctionAppLogs
| where TimeGenerated > ago(1h)
| where Level == "Error" or Level == "Critical"
| project TimeGenerated, Level, Message, ExceptionType, ExceptionMessage
| order by TimeGenerated desc
```

#### Step 3: Check Storage Account Connectivity

```kusto
FunctionAppLogs
| where TimeGenerated > ago(1h)
| where Message contains "storage" or Message contains "authentication" or Message contains "401" or Message contains "403"
| project TimeGenerated, Level, Message
| order by TimeGenerated desc
```

#### Step 4: Check App Settings

Verify required settings are present:
- `AzureWebJobsStorage__credential`
- `AzureWebJobsStorage__clientId`
- `AzureWebJobsStorage__blobServiceUri`
- `AzureWebJobsStorage__queueServiceUri`
- `APPLICATIONINSIGHTS_CONNECTION_STRING`

Navigate to: Azure Portal → Function App → Configuration → Application settings

#### Step 5: Check Function Runtime Status

```kusto
FunctionAppLogs
| where TimeGenerated > ago(1h)
| where Message contains "Host started" or Message contains "Host initialization" or Message contains "Host startup"
| project TimeGenerated, Message
| order by TimeGenerated desc
```

#### Step 6: Verify RBAC Permissions

The managed identity needs these roles on the storage account:
- `Storage Blob Data Owner` (for blob operations)
- `Storage Queue Data Contributor` (for queue operations)

Check: Azure Portal → Storage Account → Access Control (IAM) → Role assignments

#### Step 7: Check for Platform Updates

Sometimes Azure Functions platform updates can cause temporary issues. Check:

Azure Portal → Function App → Diagnose and solve problems → Function app down or reporting errors

## Issue: Functions Stop Working After 24 Hours

This is often related to:
- Managed Identity token expiration (tokens refresh every 24h)
- Storage account key rotation
- Connection pooling issues

### Solutions

#### Solution 1: Verify Token Refresh is Working

```kusto
FunctionAppLogs
| where TimeGenerated > ago(24h)
| where Message contains "token" or Message contains "authentication"
| project TimeGenerated, Level, Message
| order by TimeGenerated desc
```

#### Solution 2: Restart the Function App

```powershell
az functionapp restart --name <function-app-name> --resource-group <resource-group-name>
```

Or via Azure CLI:
```powershell
azd deploy
```

#### Solution 3: Enable Always On (if supported)

Note: Flex Consumption doesn't support Always On, but you can ensure quick cold starts by:
- Keeping instance count > 0
- Using health check pings

## Issue: High Memory Usage

If the `high-memory` alert fires:

### Step 1: Check for Memory Leaks

```kusto
customMetrics
| where name == "MemoryWorkingSet"
| summarize avg(value) by bin(timestamp, 5m)
| render timechart
```

### Step 2: Review Function Code

Look for:
- Large objects not being disposed
- WebSocket connections not being closed
- Event handlers not being unsubscribed

### Step 3: Increase Instance Memory

Update `infra/main.bicep`:

```bicep
instanceMemoryMB: 4096  // Increase from 2048
```

Then redeploy:

```powershell
azd deploy
```

## Common Error Messages

| Error | Likely Cause | Solution |
|-------|--------------|----------|
| "Failed to start host" | Missing dependencies | Check `requirements.txt` |
| "Storage account not accessible" | RBAC permissions | Grant Storage roles to managed identity |
| "Connection refused" | Storage firewall | Check storage network settings |
| "Token expired" | Auth token issue | Restart function app |
| "Out of memory" | Undersized instance | Increase `instanceMemoryMB` |
