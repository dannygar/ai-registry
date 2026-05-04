# Kusto Query Reference

Complete Kusto query reference for monitoring Azure Functions.

## Error Investigation

### All Errors in Last Hour

```kusto
FunctionAppLogs
| where TimeGenerated > ago(1h)
| where Level in ("Error", "Critical")
| project TimeGenerated, FunctionName, Message, ExceptionType, ExceptionMessage
| order by TimeGenerated desc
```

### Storage Connectivity Issues

```kusto
FunctionAppLogs
| where TimeGenerated > ago(1h)
| where Message contains "storage" or Message contains "authentication" or Message contains "401" or Message contains "403"
| project TimeGenerated, Level, Message
| order by TimeGenerated desc
```

### Function Runtime Status

```kusto
FunctionAppLogs
| where TimeGenerated > ago(1h)
| where Message contains "Host started" or Message contains "Host initialization" or Message contains "Host startup"
| project TimeGenerated, Message
| order by TimeGenerated desc
```

### Token/Authentication Issues

```kusto
FunctionAppLogs
| where TimeGenerated > ago(24h)
| where Message contains "token" or Message contains "authentication"
| project TimeGenerated, Level, Message
| order by TimeGenerated desc
```

## Execution Monitoring

### Function Execution Timeline

```kusto
FunctionAppLogs
| where TimeGenerated > ago(1h)
| where Message contains "Executed" or Message contains "Executing"
| project TimeGenerated, FunctionName, Message
| order by TimeGenerated desc
```

### Failed Requests

```kusto
requests
| where timestamp > ago(1h)
| where success == false
| project timestamp, name, resultCode, duration, customDimensions
| order by timestamp desc
```

### Dependency Failures (Storage, HTTP)

```kusto
dependencies
| where timestamp > ago(1h)
| where success == false
| project timestamp, name, type, target, resultCode, duration
| order by timestamp desc
```

## Performance Analysis

### Performance Over Time

```kusto
requests
| where timestamp > ago(24h)
| summarize 
    avg(duration), 
    percentile(duration, 50), 
    percentile(duration, 95), 
    percentile(duration, 99) 
    by bin(timestamp, 5m)
| render timechart
```

### Memory Usage

```kusto
customMetrics
| where name == "MemoryWorkingSet"
| summarize avg(value) by bin(timestamp, 5m)
| render timechart
```

### Request Rate

```kusto
requests
| where timestamp > ago(24h)
| summarize count() by bin(timestamp, 5m)
| render timechart
```

## Custom Queries

### Count by Function Name

```kusto
FunctionAppLogs
| where TimeGenerated > ago(1h)
| summarize count() by FunctionName
| order by count_ desc
```

### Long Running Functions

```kusto
requests
| where timestamp > ago(24h)
| where duration > 5000  // ms
| project timestamp, name, duration, customDimensions
| order by duration desc
```

### Error Rate Over Time

```kusto
FunctionAppLogs
| where TimeGenerated > ago(24h)
| summarize 
    errors = countif(Level in ("Error", "Critical")),
    total = count()
    by bin(TimeGenerated, 15m)
| extend errorRate = todouble(errors) / todouble(total) * 100
| project TimeGenerated, errorRate
| render timechart
```
