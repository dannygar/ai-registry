# Teams Conversational Bot — Framework Research (2026-05-04)

## Research Questions

- What is the current (2025–2026) recommended approach to building a Microsoft Teams conversational bot deployed to Azure?
- Compare four options across language support, scaffolding, local debug, manifest, Azure target, SSO, LLM integration:
  1. Microsoft 365 Agents Toolkit (ATK, renamed Teams Toolkit)
  2. Bot Framework SDK v4 + Azure Bot Service
  3. Teams AI Library v2
  4. Microsoft Agent Framework / Foundry Agent for Teams
- Recommendation must fit a Python + Azure Container Apps repo.

## Status

Complete.

## Key Findings

**Landscape shift (2025–2026)**: Microsoft has consolidated Teams/Copilot bot development. The Bot Framework SDK v4 is now in maintenance mode and being **superseded** by the **Microsoft 365 Agents SDK** (`microsoft-agents-hosting-*` packages, .NET/JS/Python). The Teams Toolkit has been **renamed Microsoft 365 Agents Toolkit (ATK)** and ships a CLI `atk` plus VS Code extension. Teams AI Library v2 (TS-only) is layered on the same hosting primitives. Microsoft Agent Framework is the LLM/orchestration layer (successor to Semantic Kernel + AutoGen) and plugs *into* an Agents-SDK-hosted endpoint — it is not itself a Teams channel adapter.

### Comparison Matrix

| Dimension | M365 Agents Toolkit + Agents SDK (recommended) | Bot Framework SDK v4 | Teams AI Library v2 | Agent Framework / Foundry Agent |
|---|---|---|---|---|
| Languages | .NET, TypeScript/JavaScript, **Python** | .NET, JS, Python (Python SDK frozen) | TypeScript only (v2) | .NET, Python |
| Scaffolding | `atk new -c teams-agent -l python` | `yo botbuilder` (legacy) | `npm create teams-ai-app` | None for Teams; bring-your-own host |
| Project layout | `app.py`, `start_server.py`, `appPackage/`, `infra/`, `m365agentstoolkit.yml`, `env/.env.*` | `bot.py`, manifest hand-rolled | TS app + manifest | Library only — embed in any host |
| Local debug | **Agents Playground** (`teamsapptester`, no M365 acct) + Teams sideload via dev tunnel | Bot Framework Emulator + ngrok | Agents Playground | None (host decides) |
| Manifest gen | ATK generates + uploads to Teams Dev Portal during `atk provision` | Manual JSON | ATK or manual | Manual (if exposed via Agents SDK) |
| Azure target | **Container Apps**, App Service, or Functions (configurable in `infra/`) | App Service / Functions | Container Apps / App Service | Any (host-agnostic) |
| SSO | First-class via `AgentAuthConfiguration` + `jwt_authorization_middleware` (Entra ID) | Manual OAuth/SSO setup | Built-in helpers | Inherits host |
| LLM integration | Open — call Foundry, Azure OpenAI, or Agent Framework agent inside `@AGENT_APP.activity("message")` | Open | First-class prompt/planner abstractions | **Native** — designed for this |
| Activity / status | Active — successor SDK | Maintenance / "legacy" | Active (TS-only) | Active |

## Top Recommendation

**Use Microsoft 365 Agents Toolkit (ATK) to scaffold a Python `teams-agent` project, host it with the Microsoft 365 Agents SDK Python (`microsoft-agents-hosting-aiohttp`), deploy to Azure Container Apps, and call a Microsoft Agent Framework agent (or Foundry agent) inside the message handler for LLM logic.**

Rationale: This repo already standardizes on Python + Azure Container Apps with managed-identity auth to Foundry (see `webapp-deployment/SKILL.md` and `copilot-instructions.md`). The Agents SDK Python is the only path that is (a) Microsoft's actively-recommended successor to Bot Framework, (b) supports Python, (c) ships with ATK scaffolding, Agents Playground for tunnel-free local debug, and Bicep templates for ACA, and (d) cleanly hosts an Agent Framework / Foundry agent call inside the activity handler — preserving the existing Foundry integration pattern in the repo. Teams AI Library v2 is rejected (TS-only); raw Bot Framework v4 is rejected (maintenance mode); standalone Agent Framework is rejected as a *bot host* (it's an orchestration layer, not a Teams adapter).

## Recommended Code Snippets (Python, Agents SDK)

### 1. `requirements.txt`

```text
microsoft-agents-hosting-aiohttp>=1.0.0
agent-framework-azure-ai>=1.0.0b
azure-identity>=1.19.0
```

### 2. `app.py` — AgentApplication + message handler that delegates to Foundry/Agent Framework

```python
# app.py
import os
from microsoft_agents.hosting.core import (
    AgentApplication, TurnState, TurnContext, MemoryStorage,
)
from microsoft_agents.hosting.aiohttp import CloudAdapter
from azure.identity.aio import DefaultAzureCredential
from azure.ai.projects.aio import AIProjectClient
from start_server import start_server

AGENT_APP = AgentApplication[TurnState](storage=MemoryStorage(), adapter=CloudAdapter())

_credential = DefaultAzureCredential()
_project = AIProjectClient(endpoint=os.environ["AI_FOUNDRY_ENDPOINT"], credential=_credential)
_AGENT_NAME = os.environ.get("AGENT_NAME", "trading-ledger")

async def _help(context: TurnContext, _: TurnState):
    await context.send_activity("Hi! Ask me about your trading account.")

AGENT_APP.conversation_update("membersAdded")(_help)
AGENT_APP.message("/help")(_help)

@AGENT_APP.activity("message")
async def on_message(context: TurnContext, state: TurnState):
    user_text = context.activity.text or ""
    # Reuse existing Foundry agent via Agent Framework
    agent = await _project.agents.get_agent(_AGENT_NAME)
    thread = state.conversation.get("thread_id") or (await _project.agents.threads.create()).id
    state.conversation["thread_id"] = thread
    await _project.agents.messages.create(thread_id=thread, role="user", content=user_text)
    run = await _project.agents.runs.create_and_process(thread_id=thread, agent_id=agent.id)
    msgs = _project.agents.messages.list(thread_id=thread, order="desc", limit=1)
    async for m in msgs:
        if m.role == "assistant" and m.content:
            await context.send_activity(m.content[0].text.value)
            break

if __name__ == "__main__":
    start_server(AGENT_APP, None)
```

### 3. `start_server.py` — aiohttp host with JWT middleware (SSO-ready)

```python
# start_server.py
from os import environ
from microsoft_agents.hosting.core import AgentApplication, AgentAuthConfiguration
from microsoft_agents.hosting.aiohttp import (
    start_agent_process, jwt_authorization_middleware, CloudAdapter,
)
from aiohttp.web import Request, Response, Application, run_app

def start_server(agent_app: AgentApplication, auth: AgentAuthConfiguration | None):
    async def entry_point(req: Request) -> Response:
        return await start_agent_process(req, req.app["agent_app"], req.app["adapter"])
    app = Application(middlewares=[jwt_authorization_middleware])
    app.router.add_post("/api/messages", entry_point)
    app.router.add_get("/api/messages", lambda _: Response(status=200))
    app["agent_configuration"] = auth
    app["agent_app"] = agent_app
    app["adapter"] = agent_app.adapter
    run_app(app, host="0.0.0.0", port=int(environ.get("PORT", 3978)))
```

### 4. `Dockerfile` (matches repo's ACA pattern)

```dockerfile
FROM mcr.microsoft.com/azurelinux/base/python:3.12
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
EXPOSE 3978
CMD ["python", "app.py"]
```

### 5. Scaffold + local debug + deploy (ATK CLI)

```powershell
npm i -g @microsoft/m365agentstoolkit-cli@latest
atk new -c teams-agent -n teams-trading-bot -l python -i false
cd teams-trading-bot
# Local: tunnel-free Playground
winget install agentsplayground
python app.py            # in one terminal
agentsplayground -e http://localhost:3978/api/messages -c msteams
# Deploy to Azure (uses bundled Bicep; ACA-ready by editing infra/)
atk provision --env dev --resource-group rg-teams-bot --region eastus2 -i false
atk deploy   --env dev -i false
```

## Open Questions

1. Does the existing AI Foundry Container App (`ca-trading-webapp`) need to be reused as the bot endpoint, or should the bot be a **separate** ACA app that calls the existing webapp's chat API? (Architecture choice — separate app is cleaner; one Bot Service registration per endpoint.)
2. Tenant policy for **Azure Bot Service** registration (single-tenant vs multi-tenant Entra app) — required before `atk provision`.
3. Should the Teams bot expose **proactive messaging** (e.g., trade alerts via Service Bus → bot → user)? If yes, store `conversationReference` in Cosmos DB.
4. Confirm Python 3.12 image acceptable (Agents SDK requires 3.9+; repo's other services use 3.12).

## Recommended Next Research

- [ ] Verify `microsoft-agents-hosting-aiohttp` package version pin (PyPI moves fast — confirm latest stable).
- [ ] Inspect `infra/` Bicep emitted by `atk new -l python` and diff against repo's existing ACA Bicep conventions (`writing-bicep-templates` skill).
- [ ] Decide Bot Service auth: function-key vs Entra-only (skill `mcpserver-deployment` has the Entra pattern already).
- [ ] If proactive messaging needed: research `ConversationReference` storage and `adapter.continue_conversation` in Python SDK.

## References

- Microsoft 365 Agents SDK landing: https://learn.microsoft.com/en-us/microsoft-365/agents-sdk/
- Python quickstart (entry point + handler shown above): https://learn.microsoft.com/en-us/microsoft-365/agents-sdk/quickstart-python
- Deploy to Azure / Bot Service: https://learn.microsoft.com/en-us/microsoft-365/agents-sdk/deploy-azure-bot-service-manually
- Microsoft Agent Framework overview: https://learn.microsoft.com/en-us/agent-framework/overview/agent-framework-overview
- ATK skill (this workspace): `c:\Users\dannyg\.vscode\extensions\teamsdevapp.ms-teams-vscode-extension-6.8.0\skills\microsoft-365-agents-toolkit\SKILL.md`
- Repo deployment pattern: `.github/skills/webapp-deployment/SKILL.md`
- Teams conversation bot reference (still applies — same Activity protocol): https://learn.microsoft.com/en-us/microsoftteams/platform/bots/how-to/conversations/conversation-basics
