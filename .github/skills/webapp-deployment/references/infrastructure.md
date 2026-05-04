# Infrastructure Details

Bicep templates and configuration for the Trading AI Assistant web application.

## Directory Structure

```
infra/web-app/
├── main.bicep                 # Main deployment template
├── main.parameters.json       # Parameter file for azd
├── webapp-container.bicep     # Container App configuration
└── modules/
    ├── app-insights.bicep     # Application Insights
    ├── container-apps-env.bicep # Container Apps Environment
    ├── container-registry.bicep # Azure Container Registry
    └── log-analytics.bicep    # Log Analytics Workspace
```

## Container App Configuration

| Setting | Value | Description |
|---------|-------|-------------|
| CPU | 0.5 vCPU | Compute allocation |
| Memory | 1 GB | Memory allocation |
| Min Replicas | 1 | Always-on for fast response |
| Max Replicas | 5 | Scale limit |
| Port | 5000 | Application port |
| Health Check | `/api/health` | Endpoint for liveness probe |
| CORS | All origins | Cross-origin resource sharing |

## Scaling Rules

HTTP-based scaling configuration:
- **Minimum replicas:** 1 (always-on to avoid cold starts)
- **Maximum replicas:** 5
- **Scale trigger:** 100 concurrent requests

## Dockerfile

Multi-stage build (`web-app/Dockerfile`):

1. **Builder stage** - Installs Python dependencies
2. **Runtime stage** - Runs Gunicorn with Flask app

**Features:**
- Non-root user for security
- Health check endpoint
- Gunicorn for production (2 workers, 4 threads)

## Security Configuration

| Feature | Implementation |
|---------|---------------|
| Managed Identity | System-assigned for Azure AI Foundry access |
| RBAC | "Cognitive Services User" role auto-assigned |
| HTTPS | Azure Container Apps handles SSL termination |
| Secrets | Environment variables only (no secrets in code) |
| Container Security | Non-root user in Docker image |
| Authentication | Optional Entra ID with PKCE flow |
| API Protection | JWT validation for protected endpoints |

## Cost Optimization

| Configuration | Description |
|---------------|-------------|
| Always-on (default) | Min 1 replica - recommended for production |
| Scale to Zero | Set `minReplicas: 0` if cost is priority over latency |
| ACR Tier | Basic - sufficient for dev and small production |
| Log Retention | 30 days (adjustable in Bicep) |

## Local Development

```powershell
cd web-app
pip install -r requirements.txt
flask run --debug
```

App available at `http://localhost:5000`.
