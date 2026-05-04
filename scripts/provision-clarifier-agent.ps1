# TODO (operator): The exact Azure CLI surface for creating a Foundry
# (azure-ai-projects) assistant agent is still in flux. If `az ai agent
# create` is available in your Azure CLI extension version, prefer that.
# Otherwise this script falls back to `az rest` against the project's
# `/assistants` data-plane endpoint. Update the URL/api-version block below
# if Foundry rotates its API. This is a manual, operator-driven step run
# once per environment (dev/test/prod) at deployment time.
#
# Prerequisites:
#   - `az login` against the tenant that owns the Foundry project.
#   - The signed-in principal has `Azure AI User` on the Foundry project.
#   - The clarifier instructions file and JSON schema exist next to the
#     teams_bot/ source tree.
#
# Output:
#   - Prints the new agent id and the env-var assignment string the
#     operator should paste into env/.env.dev (or the equivalent ATK env
#     file).
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string] $FoundryProjectEndpoint,

    [Parameter(Mandatory = $false)]
    [string] $AgentName = "agent-finder-clarifier",

    [Parameter(Mandatory = $false)]
    [string] $Model = "gpt-4o-mini",

    [Parameter(Mandatory = $false)]
    [string] $InstructionsPath = (Join-Path $PSScriptRoot ".." "teams_bot" "clarifier_instructions.md"),

    [Parameter(Mandatory = $false)]
    [string] $SchemaPath = (Join-Path $PSScriptRoot ".." "teams_bot" "clarifier_schema.json"),

    [Parameter(Mandatory = $false)]
    [string] $ApiVersion = "2024-12-01-preview"
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath $InstructionsPath)) {
    throw "Instructions file not found: $InstructionsPath"
}
if (-not (Test-Path -LiteralPath $SchemaPath)) {
    throw "Schema file not found: $SchemaPath"
}

$instructions = Get-Content -LiteralPath $InstructionsPath -Raw
$schema = Get-Content -LiteralPath $SchemaPath -Raw | ConvertFrom-Json -Depth 50

$endpoint = $FoundryProjectEndpoint.TrimEnd('/')
$url = "$endpoint/assistants?api-version=$ApiVersion"

$body = [ordered]@{
    name             = $AgentName
    model            = $Model
    instructions     = $instructions
    response_format  = [ordered]@{
        type        = "json_schema"
        json_schema = [ordered]@{
            name   = "AgentFinderClarifierResponse"
            strict = $true
            schema = $schema
        }
    }
}

$bodyJson = $body | ConvertTo-Json -Depth 50 -Compress
$bodyFile = New-TemporaryFile
try {
    Set-Content -LiteralPath $bodyFile -Value $bodyJson -Encoding utf8

    Write-Host "Creating clarifier agent '$AgentName' on $endpoint ..."
    $response = az rest `
        --method POST `
        --url $url `
        --headers "Content-Type=application/json" `
        --body "@$bodyFile" `
        --output json | ConvertFrom-Json

    if (-not $response.id) {
        throw "Agent creation succeeded but no id returned. Response: $($response | ConvertTo-Json -Depth 10)"
    }

    $agentId = $response.id
    Write-Host ""
    Write-Host "Agent created."
    Write-Host "  id    : $agentId"
    Write-Host "  name  : $AgentName"
    Write-Host "  model : $Model"
    Write-Host ""
    Write-Host "Set CLARIFIER_AGENT_ID=$agentId in env/.env.dev"
    Write-Host "Set FOUNDRY_PROJECT_ENDPOINT=$endpoint in env/.env.dev"

    # Emit just the id on stdout so the script is composable in CI.
    return $agentId
}
finally {
    Remove-Item -LiteralPath $bodyFile -ErrorAction SilentlyContinue
}
