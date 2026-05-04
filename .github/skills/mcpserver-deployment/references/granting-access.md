# Granting AI Foundry Access

Methods for granting Azure AI Foundry access to the MCP server.

## Method 1: App Role (Recommended)

The app role method provides fine-grained access control specific to your MCP server.

```powershell
# Re-run setup script with AI Foundry identity to grant app role
.\scripts\setup-auth.ps1 -AIFoundryManagedIdentityId $aiProjectIdentity
```

This grants the **Access.Function.MCP** application permission to the AI Foundry managed identity, enabling service-to-service authentication without user context.

## Method 2: Azure RBAC Role (Alternative)

Less secure, grants broader management permissions but may be required in some scenarios.

```powershell
# Assign Website Contributor role to allow function invocation
az role assignment create `
  --assignee $aiProjectIdentity `
  --role "Website Contributor" `
  --scope $functionAppId

echo "Role assignment completed"
```

## Comparison

| Method | Access Level | Security | Use Case |
|--------|-------------|----------|----------|
| App Role | Fine-grained | High | Production, specific MCP access |
| RBAC Role | Broad | Lower | Quick setup, management access needed |

## Verify Role Assignment

### Check App Role

```powershell
# List app role assignments
az ad sp show --id $appId --query "appRoles" -o table
```

### Check RBAC Role

```powershell
# List role assignments
az role assignment list --assignee $aiProjectIdentity --scope $functionAppId -o table
```
