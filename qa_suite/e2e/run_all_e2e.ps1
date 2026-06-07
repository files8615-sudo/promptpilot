param(
    [string]$BaseUrl = "http://127.0.0.1:8000",
    [string]$WsUrl = "ws://127.0.0.1:8000/ws/inline-optimize",
    [string]$SupabaseUrl = "https://tacxcngpqwlwncqwyjhh.supabase.co",
    [Alias("SupabaseAnonKey")]
    [string]$AnonKey,
    [string]$Email,
    [string]$Password,
    [string]$AuthToken,
    [string]$FrontendUrl = "http://localhost:5173",
    [bool]$UseLoadtestBypass = $true,
    [switch]$AutoStartFrontend,
    [switch]$SkipFrontend,
    [switch]$SkipApi
)

$ErrorActionPreference = "Stop"

function New-RunId {
    return (Get-Date).ToString("yyyyMMdd_HHmmss")
}

function Write-Section([string]$message) {
    Write-Host ""
    Write-Host "=== $message ==="
}

function Get-PortFromUrl {
    param([string]$Url)
    try {
        $uri = [System.Uri]::new($Url)
        return $uri.Port
    }
    catch {
        return 5173
    }
}

function Test-LocalPortOpen {
    param([int]$Port)
    try {
        $conn = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop | Select-Object -First 1
        return $null -ne $conn
    }
    catch {
        return $false
    }
}

function Wait-ForHttp {
    param(
        [string]$Url,
        [int]$TimeoutSec = 90
    )
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        try {
            $resp = Invoke-WebRequest -Uri $Url -Method Get -UseBasicParsing -TimeoutSec 5
            if ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 500) {
                return $true
            }
        }
        catch {
            # keep retrying
        }
        Start-Sleep -Seconds 2
    }
    return $false
}

function Ensure-AuthToken {
    param(
        [string]$ExistingToken,
        [string]$Supabase,
        [string]$Key,
        [string]$UserEmail,
        [string]$UserPassword
    )

    if (-not [string]::IsNullOrWhiteSpace($ExistingToken)) {
        return $ExistingToken
    }

    if ([string]::IsNullOrWhiteSpace($Key) -or [string]::IsNullOrWhiteSpace($UserEmail) -or [string]::IsNullOrWhiteSpace($UserPassword)) {
        throw "AuthToken not provided. Supply -AuthToken or provide -AnonKey, -Email, and -Password."
    }

    $loginBody = @{ email = $UserEmail; password = $UserPassword } | ConvertTo-Json
    $login = Invoke-RestMethod `
        -Uri "$Supabase/auth/v1/token?grant_type=password" `
        -Method Post `
        -Headers @{ apikey = $Key; "Content-Type" = "application/json" } `
        -Body $loginBody `
        -TimeoutSec 30

    if (-not $login.access_token) {
        throw "Unable to mint auth token from Supabase login."
    }

    return $login.access_token
}

$repoRoot = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$runId = New-RunId
$resultDir = Join-Path $PSScriptRoot "results\$runId"
New-Item -ItemType Directory -Path $resultDir -Force | Out-Null

$apiLog = Join-Path $resultDir "api_stream_suite.log.txt"
$frontendLog = Join-Path $resultDir "frontend_playwright.log.txt"
$summaryPath = Join-Path $resultDir "summary.md"

$apiExit = $null
$frontendExit = $null
$frontendProc = $null
$frontendBootLog = Join-Path $resultDir "frontend_dev_server.log.txt"

Write-Section "Preparing Auth Token"
$resolvedToken = Ensure-AuthToken -ExistingToken $AuthToken -Supabase $SupabaseUrl -Key $AnonKey -UserEmail $Email -UserPassword $Password

if (-not $SkipApi) {
    if ([string]::IsNullOrWhiteSpace($AnonKey) -or [string]::IsNullOrWhiteSpace($Email) -or [string]::IsNullOrWhiteSpace($Password)) {
        throw "API suite requires -AnonKey, -Email, and -Password."
    }

    Write-Section "Running API + Streaming Suite"
    Push-Location $repoRoot
    try {
        $apiArgs = @(
            "qa_suite/e2e/streaming_e2e_suite.py",
            "--base-url", $BaseUrl,
            "--ws-url", $WsUrl,
            "--supabase-url", $SupabaseUrl,
            "--anon-key", $AnonKey,
            "--email", $Email,
            "--password", $Password
        )
        if ($UseLoadtestBypass) {
            $apiArgs += "--use-loadtest-bypass"
        }

        & python @apiArgs 2>&1 | Tee-Object -FilePath $apiLog
        $apiExit = $LASTEXITCODE
    }
    finally {
        Pop-Location
    }
}

if (-not $SkipFrontend) {
    Write-Section "Running Frontend Playwright E2E"
    Push-Location (Join-Path $repoRoot "frontend")
    try {
        if (-not (Test-Path ".\node_modules\.bin\playwright.cmd")) {
            Write-Host "Installing frontend dependencies (missing playwright binary)..."
            & npm install
            if ($LASTEXITCODE -ne 0) {
                throw "npm install failed in frontend."
            }
        }

        $frontendPort = Get-PortFromUrl -Url $FrontendUrl
        $needStartFrontend = $AutoStartFrontend -or -not (Test-LocalPortOpen -Port $frontendPort)
        if ($needStartFrontend) {
            Write-Host "Starting frontend dev server on port $frontendPort..."
            $frontendProc = Start-Process -FilePath "cmd.exe" -ArgumentList "/c", "npm run dev -- --host localhost --port $frontendPort" -PassThru -WindowStyle Hidden -RedirectStandardOutput $frontendBootLog -RedirectStandardError $frontendBootLog
            $frontendReady = Wait-ForHttp -Url $FrontendUrl -TimeoutSec 90
            if (-not $frontendReady) {
                throw "Frontend did not become ready at $FrontendUrl within timeout."
            }
        }

        $env:E2E_AUTH_TOKEN = $resolvedToken
        $env:FRONTEND_URL = $FrontendUrl
        & npm run e2e 2>&1 | Tee-Object -FilePath $frontendLog
        $frontendExit = $LASTEXITCODE
    }
    finally {
        if ($frontendProc -and -not $frontendProc.HasExited) {
            Write-Host "Stopping frontend dev server (PID=$($frontendProc.Id))"
            Stop-Process -Id $frontendProc.Id -Force -ErrorAction SilentlyContinue
        }
        Pop-Location
    }
}

Write-Section "Writing Consolidated Summary"

$apiStatus = if ($SkipApi) { "SKIPPED" } elseif ($apiExit -eq 0) { "PASS" } else { "FAIL" }
$frontendStatus = if ($SkipFrontend) { "SKIPPED" } elseif ($frontendExit -eq 0) { "PASS" } else { "FAIL" }

$lines = @()
$lines += "# Consolidated E2E QA Summary"
$lines += ""
$lines += "- Run ID: $runId"
$lines += "- Generated At: $([DateTime]::UtcNow.ToString('o'))"
$lines += "- Base URL: $BaseUrl"
$lines += "- WS URL: $WsUrl"
$lines += ""
$lines += "## Suite Status"
$lines += ""
$lines += "- API + Streaming Suite: $apiStatus"
$lines += "- Frontend Playwright: $frontendStatus"
$lines += "- Extension E2E: MANUAL (see extension/tests/EXTENSION_E2E_TEST_PLAN.md)"
$lines += ""
$lines += "## Artifacts"
$lines += ""
if (Test-Path $apiLog) {
    $lines += "- API Log: $apiLog"
}
if (Test-Path $frontendLog) {
    $lines += "- Frontend Log: $frontendLog"
}
if (Test-Path $frontendBootLog) {
    $lines += "- Frontend Dev Server Log: $frontendBootLog"
}
$lines += "- Summary: $summaryPath"

Set-Content -Path $summaryPath -Value $lines -Encoding UTF8

Write-Host "Summary written: $summaryPath"

$failed = $false
if (-not $SkipApi -and $apiExit -ne 0) { $failed = $true }
if (-not $SkipFrontend -and $frontendExit -ne 0) { $failed = $true }

if ($failed) {
    Write-Host "One or more suites failed."
    exit 1
}

Write-Host "All selected suites completed successfully."
exit 0
