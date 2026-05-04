---
name: monitoring
description: Monitor and troubleshoot the Tastytrade MCP Server Azure Functions deployment. Use when asked to set up monitoring, configure alerts, view logs, query Application Insights, troubleshoot function errors, investigate performance issues, or diagnose startup failures. Supports Kusto queries, Log Analytics, and Azure Monitor alerts.
license: Complete terms in LICENSE.txt
---

# Azure Functions Monitoring Guide

Monitor and troubleshoot the Tastytrade MCP Server Azure Functions deployment with Application Insights and Log Analytics.

## When to Use This Skill

- Set up monitoring for Azure Functions
- Configure email alerts for errors or failures
- View and query function logs
- Troubleshoot function execution errors
- Investigate performance issues
- Diagnose startup failures or runtime issues
- Write Kusto queries for log analysis

## Prerequisites

| Requirement | Description |
|-------------|-------------|
| Azure Functions | Deployed via `azd up` |
| Log Analytics Workspace | Created during deployment |
| Application Insights | Connected to Function App |
| Azure Portal Access | For viewing metrics and logs |

## Monitoring Resources Overview

| Resource | Purpose | What It Monitors |
|----------|---------|------------------|
| Application Insights | APM | Request telemetry, dependencies, exceptions, custom events |
| Log Analytics Workspace | Centralized logs | App Insights data, diagnostic logs, metrics |
| Diagnostic Settings | Log streaming | FunctionAppLogs, AllMetrics (30-day retention) |
| Log-Based Alerts | Issue detection | Errors, no executions, startup failures |

## Alert Configuration

### Deploy with Email Alerts

```powershell
azd up
```

When prompted, provide email address, or add to `main.parameters.json`:

```json
{
  "parameters": {
    "alertEmailAddress": {
      "value": "your-email@example.com"
    }
  }
}
```

### Alert Types

| Alert | Severity | Condition | Purpose |
|-------|----------|-----------|---------|
| Function Errors | Warning (2) | >5 errors in 15 min | Detect execution errors |
| No Executions | Error (1) | 0 executions in 15 min | Detect stopped functions |
| Host Startup Failures | Error (1) | Any startup errors | Detect runtime failures |

## Quick Diagnostic Queries

### Check for Errors

```kusto
FunctionAppLogs
| where TimeGenerated > ago(1h)
| where Level == "Error" or Level == "Critical"
| project TimeGenerated, Level, Message, ExceptionType, ExceptionMessage
| order by TimeGenerated desc
```

### Check Runtime Status

```kusto
FunctionAppLogs
| where TimeGenerated > ago(1h)
| where Message contains "Host started" or Message contains "Host initialization"
| project TimeGenerated, Message
| order by TimeGenerated desc
```

See [kusto-queries.md](./references/kusto-queries.md) for complete query reference.

## Troubleshooting

| Issue | Cause | Quick Solution |
|-------|-------|----------------|
| "We were not able to load some functions" | Runtime startup failure | Check Application Insights Live Metrics |
| Functions stop after 24 hours | Token expiration | Restart: `az functionapp restart --name <name> --resource-group <rg>` |
| High memory usage | Memory leak or undersized | Increase `instanceMemoryMB` in Bicep |
| 401/403 errors | Storage connectivity | Check managed identity RBAC |

See [troubleshooting-guide.md](./references/troubleshooting-guide.md) for detailed troubleshooting procedures.

## Step-by-Step: Diagnose Function Errors

| Step | Action | Command/Location |
|------|--------|------------------|
| 1 | Check Live Metrics | Portal → Function App → Application Insights → Live Metrics |
| 2 | Query Error Logs | Portal → Function App → Logs → Run error query |
| 3 | Check Storage | Query logs for "storage" or "authentication" |
| 4 | Verify App Settings | Portal → Function App → Configuration |
| 5 | Check RBAC | Storage Account → Access Control (IAM) |

## Required App Settings

| Setting | Description |
|---------|-------------|
| `AzureWebJobsStorage__credential` | Storage credential type |
| `AzureWebJobsStorage__clientId` | Managed identity client ID |
| `AzureWebJobsStorage__blobServiceUri` | Blob storage URI |
| `AzureWebJobsStorage__queueServiceUri` | Queue storage URI |
| `APPLICATIONINSIGHTS_CONNECTION_STRING` | App Insights connection |

## Required RBAC Permissions

| Role | Resource | Purpose |
|------|----------|---------|
| Storage Blob Data Owner | Storage Account | Blob operations |
| Storage Queue Data Contributor | Storage Account | Queue operations |

## Best Practices

1. **Monitor regularly** - Check Application Insights Live Metrics daily
2. **Review alerts** - Set up email alerts to catch issues early
3. **Query logs** - Use Kusto queries to investigate patterns
4. **Validate deployments** - Always check Live Metrics after deployment
5. **Resource sizing** - Monitor memory and adjust `instanceMemoryMB` if needed

## References

- [Kusto Queries](./references/kusto-queries.md) - Complete query reference
- [Troubleshooting Guide](./references/troubleshooting-guide.md) - Detailed troubleshooting
- [Azure Functions Monitoring](https://learn.microsoft.com/azure/azure-functions/functions-monitoring)
- [Application Insights for Azure Functions](https://learn.microsoft.com/azure/azure-functions/functions-monitoring#application-insights)
- [Kusto Query Language](https://learn.microsoft.com/azure/data-explorer/kusto/query/)
- [Azure Monitor Alerts](https://learn.microsoft.com/azure/azure-monitor/alerts/alerts-overview)
