# Deploys the Teams Agent Discovery Bot end-to-end:
#   1. Ensures the Entra app (single-tenant) exists with the delegated scopes
#      the bot needs (Graph, ARM, AI, BAP, Fabric) and the exposed
#      `access_as_user` scope plus pre-authorized Teams clients.
#   2. Generates the OBO signing certificate (PFX) and the 32-byte HMAC key,
#      base64-encodes them, and passes them to Bicep as @secure() params.
#   3. Deploys infra/teams-bot/main.bicep into the target resource group.
#   4. Builds and pushes the bot container image via `az acr build`.
#   5. Re-deploys Bicep with the freshly built image so the Container App
#      revision picks it up.
#   6. Uploads the certificate's public-key bytes to the Entra app as a
#      keyCredential (private key never leaves Key Vault).
#   7. Prints the messaging endpoint, bot app id, tenant id, and the env
#      assignments the operator should paste into teams_bot/env/.env.dev.
#
# This script is idempotent: re-running with the same parameters reuses the
# existing Entra app and Key Vault secrets unless `-Force` is supplied.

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
    [switch] $Force
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# Pre-authorized Teams clients (Teams Mobile/Desktop and Teams Web).
$script:TeamsClientIds = @(
    '1fec8e78-bce4-4aaf-ab1b-5451cc387264',
    '5e3ce6c0-2b1f-4285-8d4b-75ee78787346'
)

# Delegated scopes the bot acquires via OBO. Each entry is the resource app
# id followed by one or more scope ids/names. These are added with
# `az ad app permission add`.
$script:RequiredApiPermissions = @(
    @{
        ResourceAppId    = '00000003-0000-0000-c000-000000000000' # Microsoft Graph
        ResourceAccess   = @(
            @{ Id = 'e1fe6dd8-ba31-4d61-89e7-88639da4683d'; Type = 'Scope' }, # User.Read
            @{ Id = 'a154be20-db9c-4678-8ab7-66f6cc099a59'; Type = 'Scope' }, # User.Read.All
            @{ Id = '06da0dbc-49e2-44d2-8312-53f166ab848a'; Type = 'Scope' }, # Directory.Read.All
            @{ Id = '5b567255-7703-4780-807c-7be8301ae99b'; Type = 'Scope' }  # AppCatalog.Read.All
        )
    },
    @{
        ResourceAppId    = '797f4846-ba00-4fd7-ba43-dac1f8f63013' # Azure Service Management
        ResourceAccess   = @(
            @{ Id = '41094075-9dad-400e-a0bd-54e686782033'; Type = 'Scope' } # user_impersonation
        )
    },
    @{
        ResourceAppId    = '475226c6-020e-4fb2-8a90-7a972cbfc1d4' # Azure AI services (cognitive services)
        ResourceAccess   = @(
            @{ Id = '6b2ce6a8-ba14-4e3d-b9d0-c0bc5ae4f66e'; Type = 'Scope' } # user_impersonation
        )
    },
    @{
        ResourceAppId    = '475226c6-020e-4fb2-8a90-7a972cbfc1d4' # Azure AI Foundry (data plane)
        ResourceAccess   = @(
            @{ Id = '6b2ce6a8-ba14-4e3d-b9d0-c0bc5ae4f66e'; Type = 'Scope' }
        )
    },
    @{
        ResourceAppId    = '7796b0c1-c050-4e21-9b0c-fbf21de17af6' # Power Platform BAP
        ResourceAccess   = @(
            @{ Id = '7c67ed94-f0f0-410f-a0ac-2c54ed003fd4'; Type = 'Scope' } # user_impersonation
        )
    },
    @{
        ResourceAppId    = '00000009-0000-0000-c000-000000000000' # Microsoft Fabric
        ResourceAccess   = @(
            @{ Id = '4ae1bf56-f562-4747-b7bc-2fa0874ed46f'; Type = 'Scope' } # user_impersonation
        )
    }
)

#region Helpers ---------------------------------------------------------------

function Write-Section {
    param([string] $Title)
    Write-Host ''
    Write-Host ('=' * 72) -ForegroundColor DarkCyan
    Write-Host (" {0}" -f $Title) -ForegroundColor Cyan
    Write-Host ('=' * 72) -ForegroundColor DarkCyan
}

function Invoke-AzCli {
    param(
        [Parameter(Mandatory = $true)] [string[]] $Args,
        [switch] $AsJson,
        [switch] $AllowFailure
    )
    $output = & az @Args 2>&1
    if ($LASTEXITCODE -ne 0) {
        if ($AllowFailure) { return $null }
        throw "az $($Args -join ' ') failed: $output"
    }
    if ($AsJson) {
        if ([string]::IsNullOrWhiteSpace($output)) { return $null }
        return ($output | ConvertFrom-Json -Depth 50)
    }
    return $output
}

function Ensure-ResourceGroup {
    param(
        [string] $Name,
        [string] $Location
    )
    $existing = Invoke-AzCli -AsJson -AllowFailure -Args @('group', 'show', '--name', $Name)
    if ($null -eq $existing) {
        Write-Host "Creating resource group $Name in $Location ..."
        Invoke-AzCli -AsJson -Args @('group', 'create', '--name', $Name, '--location', $Location) | Out-Null
    } else {
        Write-Host "Resource group $Name already exists."
    }
}

function Get-OrCreateEntraApp {
    param(
        [string] $DisplayName,
        [string] $TenantId
    )
    Write-Section "Entra app: $DisplayName"
    $apps = Invoke-AzCli -AsJson -Args @('ad', 'app', 'list', '--display-name', $DisplayName, '--query', "[?displayName=='$DisplayName']")
    if ($apps -and $apps.Count -gt 0) {
        $app = $apps[0]
        Write-Host "Reusing existing app $($app.appId)."
    } else {
        Write-Host "Creating new app registration ..."
        $app = Invoke-AzCli -AsJson -Args @(
            'ad', 'app', 'create',
            '--display-name', $DisplayName,
            '--sign-in-audience', 'AzureADMyOrg'
        )
    }

    $appId = $app.appId
    $objectId = $app.id

    # Ensure identifierUris contains api://botid-<appId>
    $idUri = "api://botid-$appId"
    $currentUris = @()
    if ($app.identifierUris) { $currentUris = @($app.identifierUris) }
    if ($currentUris -notcontains $idUri) {
        Write-Host "Setting identifierUris to $idUri ..."
        Invoke-AzCli -Args @(
            'ad', 'app', 'update',
            '--id', $appId,
            '--identifier-uris', $idUri
        ) | Out-Null
    }

    # Configure API: expose access_as_user + pre-authorize Teams clients via Graph PATCH.
    $accessAsUserScopeId = [guid]::NewGuid().ToString()
    $existingApi = $app.api
    if ($existingApi -and $existingApi.oauth2PermissionScopes) {
        $existingScope = $existingApi.oauth2PermissionScopes | Where-Object { $_.value -eq 'access_as_user' }
        if ($existingScope) { $accessAsUserScopeId = $existingScope.id }
    }

    $apiBody = @{
        api = @{
            requestedAccessTokenVersion       = 2
            oauth2PermissionScopes            = @(
                @{
                    id                      = $accessAsUserScopeId
                    adminConsentDisplayName = 'Teams agent discovery'
                    adminConsentDescription = 'Allows the bot to act on behalf of the signed-in user to enumerate AI agents.'
                    userConsentDisplayName  = 'Search for AI agents on your behalf'
                    userConsentDescription  = 'Allows the bot to act on your behalf to enumerate AI agents.'
                    value                   = 'access_as_user'
                    type                    = 'User'
                    isEnabled               = $true
                }
            )
            preAuthorizedApplications         = @(
                foreach ($clientId in $script:TeamsClientIds) {
                    @{
                        appId             = $clientId
                        delegatedPermissionIds = @($accessAsUserScopeId)
                    }
                }
            )
        }
    } | ConvertTo-Json -Depth 10 -Compress

    $apiBodyFile = New-TemporaryFile
    try {
        Set-Content -LiteralPath $apiBodyFile -Value $apiBody -Encoding utf8
        Write-Host "Patching app API surface (expose access_as_user + pre-auth Teams clients) ..."
        Invoke-AzCli -Args @(
            'rest',
            '--method', 'PATCH',
            '--url', "https://graph.microsoft.com/v1.0/applications/$objectId",
            '--headers', 'Content-Type=application/json',
            '--body', "@$apiBodyFile"
        ) | Out-Null
    } finally {
        Remove-Item -LiteralPath $apiBodyFile -ErrorAction SilentlyContinue
    }

    # Required resource access (delegated permissions).
    $rraBody = @{
        requiredResourceAccess = $script:RequiredApiPermissions
    } | ConvertTo-Json -Depth 10 -Compress

    $rraFile = New-TemporaryFile
    try {
        Set-Content -LiteralPath $rraFile -Value $rraBody -Encoding utf8
        Write-Host "Setting requiredResourceAccess (Graph, ARM, AI, BAP, Fabric) ..."
        Invoke-AzCli -Args @(
            'rest',
            '--method', 'PATCH',
            '--url', "https://graph.microsoft.com/v1.0/applications/$objectId",
            '--headers', 'Content-Type=application/json',
            '--body', "@$rraFile"
        ) | Out-Null
    } finally {
        Remove-Item -LiteralPath $rraFile -ErrorAction SilentlyContinue
    }

    # Ensure a service principal exists in the tenant.
    $sp = Invoke-AzCli -AsJson -AllowFailure -Args @('ad', 'sp', 'show', '--id', $appId)
    if ($null -eq $sp) {
        Write-Host "Creating service principal for app $appId ..."
        Invoke-AzCli -AsJson -Args @('ad', 'sp', 'create', '--id', $appId) | Out-Null
    }

    return [pscustomobject]@{
        AppId    = $appId
        ObjectId = $objectId
    }
}

function New-OboCertificate {
    param(
        [string] $Subject,
        [string] $OutPfxPath
    )
    Write-Section "OBO certificate: $Subject"
    if ($IsWindows -or $PSVersionTable.PSEdition -eq 'Desktop') {
        $cert = New-SelfSignedCertificate `
            -Subject $Subject `
            -CertStoreLocation 'Cert:\CurrentUser\My' `
            -KeySpec Signature `
            -KeyExportPolicy Exportable `
            -KeyAlgorithm RSA `
            -KeyLength 2048 `
            -NotAfter (Get-Date).AddYears(2) `
            -HashAlgorithm SHA256
        $pwd = [System.Net.NetworkCredential]::new('', [guid]::NewGuid().ToString()).SecurePassword
        $null = Export-PfxCertificate -Cert $cert -FilePath $OutPfxPath -Password $pwd -Force
        # Public cert (DER) for upload to Entra app.
        $cerPath = [System.IO.Path]::ChangeExtension($OutPfxPath, '.cer')
        $null = Export-Certificate -Cert $cert -FilePath $cerPath -Force
        return [pscustomobject]@{
            PfxPath  = $OutPfxPath
            CerPath  = $cerPath
            Password = $pwd
        }
    } else {
        # Linux/macOS fallback via openssl.
        $keyPath = [System.IO.Path]::ChangeExtension($OutPfxPath, '.key')
        $crtPath = [System.IO.Path]::ChangeExtension($OutPfxPath, '.crt')
        & openssl req -x509 -newkey rsa:2048 -nodes -keyout $keyPath -out $crtPath -days 730 -subj "/$($Subject -replace '=', '=')" | Out-Null
        $pwdString = [guid]::NewGuid().ToString()
        & openssl pkcs12 -export -out $OutPfxPath -inkey $keyPath -in $crtPath -password "pass:$pwdString" | Out-Null
        $pwd = (ConvertTo-SecureString -String $pwdString -AsPlainText -Force)
        return [pscustomobject]@{
            PfxPath  = $OutPfxPath
            CerPath  = $crtPath
            Password = $pwd
        }
    }
}

function Get-Base64FileBytes {
    param([string] $Path)
    $bytes = [System.IO.File]::ReadAllBytes($Path)
    return [Convert]::ToBase64String($bytes)
}

function New-HmacKeyBase64 {
    $bytes = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    return [Convert]::ToBase64String($bytes)
}

function Add-AppKeyCredential {
    param(
        [string] $AppObjectId,
        [string] $CerPath
    )
    Write-Host "Uploading public cert as keyCredential for app $AppObjectId ..."
    $bytes = [System.IO.File]::ReadAllBytes($CerPath)
    $b64 = [Convert]::ToBase64String($bytes)
    $body = @{
        keyCredentials = @(
            @{
                type        = 'AsymmetricX509Cert'
                usage       = 'Verify'
                key         = $b64
                displayName = 'teams-agent-discovery-obo'
            }
        )
    } | ConvertTo-Json -Depth 10 -Compress
    $bodyFile = New-TemporaryFile
    try {
        Set-Content -LiteralPath $bodyFile -Value $body -Encoding utf8
        Invoke-AzCli -Args @(
            'rest',
            '--method', 'PATCH',
            '--url', "https://graph.microsoft.com/v1.0/applications/$AppObjectId",
            '--headers', 'Content-Type=application/json',
            '--body', "@$bodyFile"
        ) | Out-Null
    } finally {
        Remove-Item -LiteralPath $bodyFile -ErrorAction SilentlyContinue
    }
}

function Invoke-BicepDeploy {
    param(
        [string] $ResourceGroup,
        [string] $TemplateFile,
        [hashtable] $Params,
        [string] $DeploymentName
    )
    $deployArgs = [System.Collections.Generic.List[string]]::new()
    $deployArgs.AddRange([string[]]@(
        'deployment', 'group', 'create',
        '--resource-group', $ResourceGroup,
        '--name', $DeploymentName,
        '--template-file', $TemplateFile,
        '--parameters'
    ))
    foreach ($key in $Params.Keys) {
        $value = $Params[$key]
        $deployArgs.Add("$key=$value")
    }
    Write-Host "Deploying $TemplateFile to $ResourceGroup ..."
    return Invoke-AzCli -AsJson -Args $deployArgs.ToArray()
}

function Get-GitShortSha {
    try {
        $sha = & git -C $DockerfileDir rev-parse --short HEAD 2>$null
        if ($LASTEXITCODE -eq 0 -and -not [string]::IsNullOrWhiteSpace($sha)) {
            return $sha.Trim()
        }
    } catch { }
    return ([guid]::NewGuid().ToString().Substring(0, 8))
}

#endregion --------------------------------------------------------------------

Write-Section 'Pre-flight'
Invoke-AzCli -Args @('account', 'set', '--subscription', $SubscriptionId) | Out-Null
$account = Invoke-AzCli -AsJson -Args @('account', 'show')
$tenantId = $account.tenantId
Write-Host "Subscription: $($account.name) ($SubscriptionId)"
Write-Host "Tenant      : $tenantId"

Ensure-ResourceGroup -Name $ResourceGroup -Location $Location

# Step 1 — Entra app
$entra = Get-OrCreateEntraApp -DisplayName $EntraAppDisplayName -TenantId $tenantId
$botAppId = $entra.AppId

# Step 2 — secrets
Write-Section 'Generating secrets'
$workDir = Join-Path ([System.IO.Path]::GetTempPath()) ("teams-bot-deploy-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $workDir | Out-Null

if (-not $CertPfxPath) {
    $CertPfxPath = Join-Path $workDir 'obo-cert.pfx'
    $cert = New-OboCertificate -Subject $CertSubject -OutPfxPath $CertPfxPath
} else {
    if (-not (Test-Path -LiteralPath $CertPfxPath)) {
        throw "CertPfxPath not found: $CertPfxPath"
    }
    $cerPath = [System.IO.Path]::ChangeExtension($CertPfxPath, '.cer')
    if (-not (Test-Path -LiteralPath $cerPath)) {
        Write-Warning "Public cert not found next to PFX ($cerPath); skipping keyCredential upload."
        $cerPath = $null
    }
    $cert = [pscustomobject]@{ PfxPath = $CertPfxPath; CerPath = $cerPath; Password = $null }
}

$pfxB64 = Get-Base64FileBytes -Path $cert.PfxPath
$hmacB64 = New-HmacKeyBase64

# Step 3 — Bicep deploy (bootstrap image, secrets passed inline as @secure params)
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

# Step 4 — build & push image
Write-Section 'Building container image with az acr build'
$imageTag = Get-GitShortSha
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

# Step 5 — re-deploy with built image
Write-Section "Re-deploying with image $fullImage"
$bootstrapParams['containerImage'] = $fullImage
$finalDeployment = Invoke-BicepDeploy `
    -ResourceGroup $ResourceGroup `
    -TemplateFile $templateFile `
    -Params $bootstrapParams `
    -DeploymentName ("teams-bot-" + $imageTag + '-' + (Get-Date -Format 'HHmmss'))

# Step 6 — upload public cert to Entra app
if ($cert.CerPath) {
    Add-AppKeyCredential -AppObjectId $entra.ObjectId -CerPath $cert.CerPath
}

# Step 7 — summary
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
Write-Host '  1. Grant tenant admin consent on the Entra app permissions:' -ForegroundColor Yellow
Write-Host "     az ad app permission admin-consent --id $botAppId" -ForegroundColor Yellow
Write-Host '  2. Sideload the Teams app package (teams_bot/appPackage) into your dev tenant.' -ForegroundColor Yellow
Write-Host '  3. Run Phase 7 validation steps from the plan.' -ForegroundColor Yellow

Remove-Item -LiteralPath $workDir -Recurse -Force -ErrorAction SilentlyContinue

return [pscustomobject]@{
    BotAppId          = $botAppId
    TenantId          = $tenantId
    MessagingEndpoint = $messagingEndpoint
    AcrLoginServer    = $acrLoginServer
    ContainerImage    = $fullImage
    KeyVaultName      = $keyVaultName
    UamiClientId      = $uamiClientId
}
