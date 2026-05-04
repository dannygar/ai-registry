<!-- markdownlint-disable-file -->
# Subagent Research: Guided Clarifying-Question UX for Teams Agent-Discovery Bot

Status: Complete
Date: 2026-05-04
Scope: UX + implementation patterns for a Teams bot that takes free-form input and asks guided clarifying questions to narrow a "find an AI agent in my tenant" search across dimensions: platform, capability, owner/team, data domain, language.

## Research Questions

1. Slot-filling vs. LLM-driven clarification — Bot Framework Dialogs vs. Teams AI Library v2 `ActionPlanner` vs. pure-LLM function-calling.
2. Adaptive Cards 1.5+ for clarifying-question and result rendering.
3. Stateful conversation across turns — TurnState/ConversationState vs. Cosmos-backed store.
4. LLM integration: intent + entity extraction, next-question selection, result re-ranking. System-prompt + JSON schema.
5. Anti-patterns.

## 1. Pattern Comparison

| Pattern | Mechanism | Pros | Cons |
|---|---|---|---|
| **Bot Framework `WaterfallDialog` + `ChoicePrompt`** | Hard-coded sequence of prompts; one slot per step; built-in retry/validators. | Deterministic, easy to test, works without LLM, stable on Teams. | Rigid order; can't skip slots inferred from free text; feels like a form. |
| **Teams AI Library v2 `ActionPlanner`** | LLM extracts intent + entities into a typed schema, then DO/SAY actions fill remaining slots; supports Adaptive Cards as actions. | Hybrid: LLM understanding + declarative actions; first-class Teams + Adaptive Card support; built-in `TurnState`. | Requires Teams AI v2 SDK adoption; learning curve; LLM cost per turn. |
| **Pure-LLM function-calling ("ask up to N then call `search_agents`")** | Single system prompt instructs model to ask ≤ N targeted questions, then emit a tool call with the filter object. | Minimal code; flexible phrasing; naturally skips known slots. | Non-deterministic question count; harder to unit-test; needs strict JSON-schema tool definition + guardrails. |

### Recommended pattern (hybrid)

**Teams AI Library v2 `ActionPlanner` as the orchestrator**, with a **single LLM "clarifier" prompt** that owns slot inference + next-question selection, and **Adaptive Cards** as the rendering layer for choices and results. Rationale:

- Native Teams + Adaptive Card + SSO integration; `TurnState` covers per-conversation memory without custom code.
- LLM does the heavy lifting on free-form input (extract everything it can in one shot) so you don't ask what you can infer.
- Action/tool layer (`search_agents`, `get_agent_details`) is deterministic and testable; Adaptive Cards keep the UX tappable instead of chatty.
- Falls back gracefully: if the LLM is unavailable, a `WaterfallDialog` over the same five slots still works.

Cap clarifying questions at **2** (max 3). If confidence on a slot is high or the user picked "Show all", skip it.

## 2. Adaptive Cards (1.5)

### Clarifying-question card (single slot, with escape hatch)

```json
{
  "type": "AdaptiveCard",
  "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
  "version": "1.5",
  "body": [
    { "type": "TextBlock", "text": "I found a few candidates. Which platform should I focus on?", "wrap": true, "weight": "Bolder" },
    { "type": "TextBlock", "text": "You asked: \"agent that summarizes contracts\"", "isSubtle": true, "wrap": true },
    {
      "type": "Input.ChoiceSet",
      "id": "platform",
      "style": "expanded",
      "isRequired": true,
      "choices": [
        { "title": "Azure AI Foundry", "value": "foundry" },
        { "title": "Microsoft Copilot Studio", "value": "copilot_studio" },
        { "title": "Declarative agent (M365)", "value": "declarative" },
        { "title": "Custom / code-first", "value": "custom" },
        { "title": "I don't know — show all", "value": "any" }
      ]
    }
  ],
  "actions": [
    { "type": "Action.Submit", "title": "Continue", "data": { "verb": "answerSlot", "slot": "platform" } },
    { "type": "Action.Submit", "title": "Skip — search now", "data": { "verb": "searchNow" } }
  ]
}
```

### Result-list card (one item; render N in a `Container` list)

```json
{
  "type": "AdaptiveCard",
  "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
  "version": "1.5",
  "body": [
    { "type": "TextBlock", "text": "Contoso Contract Summarizer", "weight": "Bolder", "size": "Medium", "wrap": true },
    { "type": "TextBlock", "text": "Foundry agent · Owner: Legal Ops · EN, FR · Domain: Contracts", "isSubtle": true, "wrap": true },
    { "type": "TextBlock", "text": "Summarizes uploaded contracts and flags non-standard clauses.", "wrap": true },
    {
      "type": "FactSet",
      "facts": [
        { "title": "Match score", "value": "0.92" },
        { "title": "Last updated", "value": "2026-04-18" }
      ]
    }
  ],
  "actions": [
    { "type": "Action.OpenUrl", "title": "Open in Foundry", "url": "https://ai.azure.com/..." },
    { "type": "Action.Submit", "title": "Chat with this agent", "data": { "verb": "launchAgent", "agentId": "ag_123" } },
    { "type": "Action.Submit", "title": "Refine search", "data": { "verb": "refine" } }
  ]
}
```

## 3. State Across Turns

- **Default**: Teams AI v2 `TurnState` (extends Bot Framework `ConversationState`) — stores `filters`, `askedSlots`, `candidateIds`, `turnCount` keyed by `conversation.id`. Backed by `MemoryStorage` for dev; swap to `CosmosDbPartitionedStorage` for prod.
- **This repo already runs Cosmos DB Serverless** (see [.github/copilot-instructions.md](.github/copilot-instructions.md) and [infra/cosmos/main.bicep](infra/cosmos/main.bicep)). Reuse the same account; add a `botstate` container partitioned by `/id` (the conversation reference). Existing `mcp-cosmos-server` patterns can model the SDK + identity wiring.
- TTL on the container (e.g., 7 days) auto-evicts abandoned dialogs.

## 4. LLM Integration

One model call per user turn does three jobs: (a) extract entities from the latest user message, (b) merge with prior `filters`, (c) decide next action: `ask`, `search`, or `clarify_results`.

### System-prompt template

```text
You are the Agent Finder for an Entra tenant. You help users locate AI agents
across Foundry, Copilot Studio, Declarative (M365), and Custom platforms.

Slots to fill: platform, capability, owner_or_team, data_domain, language.

Rules:
- Extract every slot you can from the user's message and chat history.
- NEVER ask for a slot you have already inferred with confidence >= 0.7.
- Ask AT MOST one question per turn. Stop after 2 questions total even if slots remain empty.
- Always offer "I don't know / show all" as an option.
- If >= 2 slots are filled OR the user said "search now" / "show all", emit action="search".
- After search returns < 4 results, emit action="present" — do not ask more questions.

Respond ONLY with JSON matching the provided schema.
```

### Structured-output JSON schema

```json
{
  "type": "object",
  "required": ["filters", "action"],
  "properties": {
    "filters": {
      "type": "object",
      "properties": {
        "platform":      { "type": ["string","null"], "enum": ["foundry","copilot_studio","declarative","custom","any",null] },
        "capability":    { "type": ["string","null"] },
        "owner_or_team": { "type": ["string","null"] },
        "data_domain":   { "type": ["string","null"] },
        "language":      { "type": ["string","null"] }
      }
    },
    "confidence": {
      "type": "object",
      "additionalProperties": { "type": "number", "minimum": 0, "maximum": 1 }
    },
    "action": { "type": "string", "enum": ["ask","search","present"] },
    "ask": {
      "type": "object",
      "properties": {
        "slot":     { "type": "string" },
        "question": { "type": "string" },
        "choices":  { "type": "array", "items": { "type": "string" } }
      }
    },
    "rerank_explanation": { "type": "string" }
  }
}
```

Re-ranking: after `search_agents(filters)` returns ≤ 20 candidates, send them back to the model with the original free-form query and ask for a `[{agentId, score, reason}]` list (separate, smaller prompt). Cap at top 5 in the result card.

## 5. Anti-patterns to Avoid

- **Asking what you can infer.** If the user said "Power Platform agent for HR", don't ask platform or owner-domain.
- **Too many questions.** Hard cap at 2; show partial results early — users prefer to filter results than answer a quiz.
- **No escape hatch.** Every `Input.ChoiceSet` must include "I don't know — show all" and every card must have a "Skip — search now" action.
- **Free-text prompts when choices are known.** Use `Input.ChoiceSet` (expanded) for the 5 known platform values; reserve free text for `capability`.
- **Losing context on retry.** Persist `filters` + `askedSlots` in `TurnState` so a re-ask never re-prompts an already-answered slot.
- **LLM hallucinating filter values.** Constrain `platform` to an enum in the JSON schema; validate server-side before calling `search_agents`.
- **Blocking on auth mid-dialog.** Resolve Entra SSO on first turn (Teams AI `OAuthPrompt`/`AuthHandler`), not after the user has answered three questions.
- **Result card without "Refine".** Always offer `Refine search` so the user can adjust filters without restarting.

## State Machine (mermaid)

```mermaid
stateDiagram-v2
    [*] --> Extract
    Extract: Extract slots from free-form input (LLM)
    Extract --> Decide
    Decide: action = ask | search | present
    Decide --> Ask: action=ask AND askedCount<2
    Decide --> Search: action=search OR askedCount>=2
    Ask: Render clarifying Adaptive Card
    Ask --> Extract: user submits answer / "show all"
    Search: Call search_agents(filters)
    Search --> Rerank
    Rerank: LLM rerank top-K
    Rerank --> Present
    Present: Render result cards (Open / Chat / Refine)
    Present --> Extract: user clicks Refine
    Present --> [*]: user opens an agent
```

## References

- Microsoft Learn — Bot Framework Dialogs library, `WaterfallDialog`, `ChoicePrompt`, `ConfirmPrompt`: https://learn.microsoft.com/azure/bot-service/bot-builder-concept-dialog
- Microsoft Learn — Teams AI Library v2 (`ActionPlanner`, `TurnState`, Adaptive Card actions): https://learn.microsoft.com/microsoftteams/platform/bots/how-to/teams-conversational-ai/teams-conversation-ai-overview
- Microsoft Learn — `CosmosDbPartitionedStorage` for bot state: https://learn.microsoft.com/azure/bot-service/bot-builder-storage
- Adaptive Cards 1.5 schema (Input.ChoiceSet, Action.Submit, Action.OpenUrl): https://adaptivecards.io/explorer/
- Azure OpenAI structured outputs / JSON schema responses: https://learn.microsoft.com/azure/ai-services/openai/how-to/structured-outputs
- Repo context: .github/copilot-instructions.md, infra/cosmos/main.bicep, mcp-cosmos-server/server.py
- Sibling research: .copilot-tracking/research/2026-05-04/teams-agent-discovery-bot-research.md

## Follow-on Questions (in scope, not pursued)

- Exact Teams AI v2 SDK version + language (TS vs. .NET) the team will adopt — affects `ActionPlanner` API surface.
- Whether `search_agents` should be an MCP tool (reusing this repo's FastMCP pattern) or a direct Graph/Foundry REST aggregator.
- Telemetry: which clarifying questions cause the most drop-off (App Insights custom events on `verb=skip` / `verb=searchNow`).

## Clarifying Questions for User

- None blocking; pattern + cards + schema can proceed against the existing research doc.
