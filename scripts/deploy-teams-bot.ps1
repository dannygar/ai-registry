# Deploys the Teams Agent Discovery Bot end-to-end:
#   1. Provisions the Entra app via `scripts/provision-entra-app.ps1`
#      (single-tenant app + delegated scopes + `access_as_user` exposure +
#      pre-authorized Teams clients + keyCredential upload + optional
#      tenant admin consent).
#   2. Generates the OBO signing PFX + 32-byte HMAC key (also via the
#      provision script) and base64-encodes them for Bicep `@secure()` params.
#   3. Deploys infra/teams-bot/main.bicep into the target resource group with
#      the bootstrap container image.
#   4. Builds and pushes the bot container image via `az acr build`.
#   5. Re-deploys Bicep with the freshly built image so the Container App
#      revision picks it up.
#   6. Prints the messaging endpoint, bot app id, tenant id, and the env
#      assignments the operator should paste into teams_bot/env/.env.dev.
#
# This script is idempotent: re-running with the same parameters reuses the
# existing Entra app and Key Vault secrets unless `-Force` is supplied.
# Re-running with `-AdminConsent` is also idempotent — Microsoft Graph
# admin-consent is safe to repeat.

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string] $SubscriptionId,

    [Parameter(Mandatory = $true)]
    [string] $ResourceGroup,

    [Parameter(Mandatory = $true)]
    [string] $Location,

    [Parameter(Mandatory = $false)]
    [ValidateSet('dev', 'test', 'prod')]
    [string] $EnvironmentName = 'dev',

    [Parameter(Mandatory = $false)]
    [string] $NamePrefix = 'teamsbot',

    [Parameter(Mandatory = $false)]
    [string] $EntraAppDisplayName = 'Teams Agent Discovery Bot',

    [Parameter(Mandatory = $false)]
    [string] $CertSubject = 'CN=teams-agent-discovery-obo',

    [Parameter(Mandatory = $false)]
    [string] $CertPfxPath,

    [Parameter(Mandatory = $false)]
    [string] $FoundryProjectEndpoint = '',

    [Parameter(Mandatory = $false)]
    [string] $ClarifierAgentId = '',

    [Parameter(Mandatory = $false)]
    [string] $ImageRepository = 'agent-finder-bot',

    [Parameter(Mandatory = $false)]
    [string] $BootstrapImage = 'mcr.microsoft.com/azuredocs/aci-helloworld:latest',

    [Parameter(Mandatory = $false)]
    [string] $DockerfileDir = (Join-Path $PSScriptRoot '..' 'teams_bot'),

    [Parameter(Mandatory = $false)]
    [switch] $Force,

    # When set, runs `az ad app permission admin-consent` after the Entra app
    # is created/updated. Caller must be a tenant administrator. Failures are
    # logged as warnings and the deploy continues (admin consent can always
    # be granted manually later).
    [Parameter(Mandatory = $false)]
    [switch] $AdminConsent
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'lib' 'teams-bot-common.ps1')

Write-Section 'Pre-flight'
Invoke-AzCli -Args @('account', 'set', '--subscription', $SubscriptionId) | Out-Null
$account = Invoke-AzCli -AsJson -Args @('account', 'show')
$tenantId = $account.tenantId
Write-Host "Subscription: $($account.name) ($SubscriptionId)"
Write-Host "Tenant      : $tenantId"

Ensure-ResourceGroup -Name $ResourceGroup -Location $Location

# Step 1 — Entra app + secrets (delegated to provision-entra-app.ps1)
$provisionScript = Join-Path $PSScriptRoot 'provision-entra-app.ps1'
$provisionArgs = @{
    EntraAppDisplayName = $EntraAppDisplayName
    CertSubject         = $CertSubject
}
if ($CertPfxPath) { $provisionArgs['CertPfxPath'] = $CertPfxPath }
if ($Force) { $provisionArgs['Force'] = $true }
if ($AdminConsent) { $provisionArgs['AdminConsent'] = $true }

Write-Section "Invoking $provisionScript"
$provisionJson = & $provisionScript @provisionArgs
if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($provisionJson)) {
    throw "provision-entra-app.ps1 failed (exit=$LASTEXITCODE)."
}
$provision = $provisionJson | ConvertFrom-Json
$botAppId = $provision.appId
$pfxB64 = $provision.oboCertPfxB64
$hmacB64 = $provision.cardStateHmacKey

# Step 2 — Bicep deploy (bootstrap image, secrets passed inline as @secure params)
Write-Section 'Deploying infra (bootstrap image)'
$templateFile = (Resolve-Path (Join-Path $PSScriptRoot '..' 'infra' 'teams-bot' 'main.bicep')).Path
$bootstrapParams = @{
    location               = $Location
    namePrefix             = $NamePrefix
    environmentName        = $EnvironmentName
    botAppId               = $botAppId
    tenantId               = $tenantId
    cardStateHmacKey       = $hmacB64
    oboCertPfxB64          = $pfxB64
    containerImage         = $BootstrapImage
    foundryProjectEndpoint = $FoundryProjectEndpoint
    clarifierAgentId       = $ClarifierAgentId
}
$bootstrapDeployment = Invoke-BicepDeploy `
    -ResourceGroup $ResourceGroup `
    -TemplateFile $templateFile `
    -Params $bootstrapParams `
    -DeploymentName ("teams-bot-bootstrap-" + (Get-Date -Format 'yyyyMMddHHmmss'))

$outputs = $bootstrapDeployment.properties.outputs
$acrName = $outputs.acrName.value
$acrLoginServer = $outputs.acrLoginServer.value
$messagingEndpoint = $outputs.messagingEndpoint.value
$keyVaultName = $outputs.keyVaultName.value
$uamiClientId = $outputs.uamiClientId.value
$appInsightsConnString = $outputs.appInsightsConnectionString.value

# Step 3 — build & push image
Write-Section 'Building container image with az acr build'
$imageTag = Get-GitShortSha -RepoDir $DockerfileDir
$fullImage = "$acrLoginServer/$ImageRepository`:$imageTag"
Push-Location $DockerfileDir
try {
    Invoke-AzCli -Args @(
        'acr', 'build',
        '--registry', $acrName,
        '--image', "$ImageRepository`:$imageTag",
        '--file', 'Dockerfile',
        '.'
    ) | Out-Null
} finally {
    Pop-Location
}

# Step 4 — re-deploy with built image
Write-Section "Re-deploying with image $fullImage"
$bootstrapParams['containerImage'] = $fullImage
$null = Invoke-BicepDeploy `
    -ResourceGroup $ResourceGroup `
    -TemplateFile $templateFile `
    -Params $bootstrapParams `
    -DeploymentName ("teams-bot-" + $imageTag + '-' + (Get-Date -Format 'HHmmss'))

# Step 5 — summary
Write-Section 'Deployment summary'
Write-Host ''
Write-Host "Bot messaging endpoint : $messagingEndpoint"
Write-Host "Bot app id (msaAppId)  : $botAppId"
Write-Host "Tenant id              : $tenantId"
Write-Host "ACR login server       : $acrLoginServer"
Write-Host "Container image        : $fullImage"
Write-Host "Key Vault              : $keyVaultName"
Write-Host "UAMI client id         : $uamiClientId"
Write-Host ''
Write-Host 'Paste these into teams_bot/env/.env.dev:' -ForegroundColor Yellow
Write-Host ''
Write-Host "BOT_APP_ID=$botAppId"
Write-Host "BOT_TENANT_ID=$tenantId"
Write-Host "AAD_APP_CLIENT_ID=$botAppId"
Write-Host "AAD_APP_TENANT_ID=$tenantId"
Write-Host "KEY_VAULT_NAME=$keyVaultName"
Write-Host "UAMI_CLIENT_ID=$uamiClientId"
Write-Host "APPLICATIONINSIGHTS_CONNECTION_STRING=$appInsightsConnString"
if ($FoundryProjectEndpoint) { Write-Host "FOUNDRY_PROJECT_ENDPOINT=$FoundryProjectEndpoint" }
if ($ClarifierAgentId) { Write-Host "CLARIFIER_AGENT_ID=$ClarifierAgentId" }
Write-Host ''
Write-Host 'Next steps:' -ForegroundColor Yellow
if (-not $AdminConsent) {
    Write-Host '  1. Grant tenant admin consent on the Entra app permissions:' -ForegroundColor Yellow
    Write-Host "     az ad app permission admin-consent --id $botAppId" -ForegroundColor Yellow
    Write-Host '     (Or re-run this script with -AdminConsent as a tenant administrator.)' -ForegroundColor Yellow
} else {
    Write-Host '  1. Tenant admin consent already attempted via -AdminConsent.' -ForegroundColor Green
}
Write-Host '  2. Sideload the Teams app package (teams_bot/appPackage) into your dev tenant.' -ForegroundColor Yellow
Write-Host '  3. Run Phase 7 validation steps from the plan.' -ForegroundColor Yellow

return [pscustomobject]@{
    BotAppId          = $botAppId
    TenantId          = $tenantId
    MessagingEndpoint = $messagingEndpoint
    AcrLoginServer    = $acrLoginServer
    ContainerImage    = $fullImage
    KeyVaultName      = $keyVaultName
    UamiClientId      = $uamiClientId
}
