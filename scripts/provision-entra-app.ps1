# Provisions the Entra (Azure AD) app registration backing the Teams Agent
# Discovery Bot:
#   1. Creates or updates the single-tenant app with the delegated scopes the
#      bot needs (Graph, ARM, AI, BAP, Fabric) and the exposed
#      `access_as_user` scope plus pre-authorized Teams clients.
#   2. Generates the OBO signing certificate (PFX + CER) and a 32-byte HMAC
#      key for HMAC-signed Adaptive Card state.
#   3. Uploads the certificate's public-key bytes to the Entra app as a
#      keyCredential (private key never leaves this host / Key Vault).
#   4. Optionally grants tenant admin consent (`-AdminConsent`).
#   5. Emits a JSON object on stdout with the values the deploy script needs.
#
# Idempotent: re-running reuses the existing app. `-Force` regenerates the
# certificate even when `-CertPfxPath` is supplied. `-AdminConsent` is itself
# idempotent — Microsoft Graph admin-consent is safe to repeat.

[CmdletBinding()]
param(
    [Parameter(Mandatory = $false)]
    [string] $EntraAppDisplayName = 'Teams Agent Discovery Bot',

    [Parameter(Mandatory = $false)]
    [string] $CertSubject = 'CN=teams-agent-discovery-obo',

    [Parameter(Mandatory = $false)]
    [string] $CertPfxPath,

    [Parameter(Mandatory = $false)]
    [switch] $Force,

    [Parameter(Mandatory = $false)]
    [switch] $AdminConsent
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'lib' 'teams-bot-common.ps1')

Write-Section 'Pre-flight'
$account = Invoke-AzCli -AsJson -Args @('account', 'show')
$tenantId = $account.tenantId
Write-Host "Tenant: $tenantId"

# Step 1 — Entra app
$entra = Get-OrCreateEntraApp -DisplayName $EntraAppDisplayName -TenantId $tenantId

# Step 2 — secrets (cert + HMAC key)
Write-Section 'Generating secrets'
$generatedPfx = $false
if (-not $CertPfxPath -or $Force) {
    $workDir = Join-Path ([System.IO.Path]::GetTempPath()) ("teams-bot-provision-" + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $workDir | Out-Null
    $CertPfxPath = Join-Path $workDir 'obo-cert.pfx'
    $cert = New-OboCertificate -Subject $CertSubject -OutPfxPath $CertPfxPath
    $generatedPfx = $true
} else {
    if (-not (Test-Path -LiteralPath $CertPfxPath)) {
        throw "CertPfxPath not found: $CertPfxPath"
    }
    $cerPath = [System.IO.Path]::ChangeExtension($CertPfxPath, '.cer')
    if (-not (Test-Path -LiteralPath $cerPath)) {
        Write-Warning "Public cert not found next to PFX ($cerPath); skipping keyCredential upload."
        $cerPath = $null
    }
    $cert = [pscustomobject]@{
        PfxPath    = $CertPfxPath
        CerPath    = $cerPath
        Password   = $null
        Thumbprint = $null
    }
}

$pfxB64 = Get-Base64FileBytes -Path $cert.PfxPath
$hmacB64 = New-HmacKeyBase64

# Step 3 — upload public cert to Entra app
if ($cert.CerPath) {
    Add-AppKeyCredential -AppObjectId $entra.ObjectId -CerPath $cert.CerPath
}

# Step 4 — optional admin consent (idempotent)
if ($AdminConsent) {
    [void](Invoke-AdminConsent -AppId $entra.AppId)
}

# Step 5 — emit JSON to stdout (status messages above used Write-Host so the
# pipeline output is exclusively this JSON document).
$payload = [ordered]@{
    appId            = $entra.AppId
    objectId         = $entra.ObjectId
    tenantId         = $tenantId
    certThumbprint   = $cert.Thumbprint
    oboCertPfxB64    = $pfxB64
    cardStateHmacKey = $hmacB64
    pfxPath          = $cert.PfxPath
    cerPath          = $cert.CerPath
    pfxGenerated     = $generatedPfx
}

$payload | ConvertTo-Json -Depth 5
