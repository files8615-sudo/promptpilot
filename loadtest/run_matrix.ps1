param(
  [ValidateSet("smoke", "baseline", "stress", "spike", "soak", "scale", "breakpoint", "rampage", "all")]
  [string]$Profile = "all",
  [string]$BaseUrl = "http://127.0.0.1:8000",
  [string]$WsBase = "ws://127.0.0.1:8000",
  [string]$AuthToken = "",
  [switch]$HighTraffic = $false
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$resultsDir = Join-Path $PSScriptRoot "results"
if (!(Test-Path $resultsDir)) { New-Item -ItemType Directory -Path $resultsDir | Out-Null }

function Run-K6($scriptPath, $scenarioName, $profileName) {
  $stamp = Get-Date -Format "yyyyMMdd_HHmmss"
  $summaryFile = Join-Path $resultsDir "${scenarioName}_${profileName}_${stamp}.summary.json"
  $logFile = Join-Path $resultsDir "${scenarioName}_${profileName}_${stamp}.log.txt"

  $env:BASE_URL = $BaseUrl
  $env:WS_BASE = $WsBase
  $env:PROFILE = $profileName
  $env:AUTH_TOKEN = $AuthToken

  Write-Host "Running $scenarioName profile=$profileName"
  $prev = $ErrorActionPreference
  $ErrorActionPreference = "Continue"
  try {
    & k6 run $scriptPath --summary-export $summaryFile 2>&1 | Tee-Object -FilePath $logFile
    $code = $LASTEXITCODE
  } finally {
    $ErrorActionPreference = $prev
  }
  if ($code -ne 0) {
    Write-Warning "k6 exited non-zero for $scenarioName/$profileName (exit=$code). Continuing to collect full matrix."
  }
}

$profiles = if ($Profile -eq "all") {
  if ($HighTraffic) {
    @("smoke", "baseline", "stress", "spike", "soak", "rampage", "breakpoint")
  } else {
    @("smoke", "baseline", "stress", "spike", "soak")
  }
} else {
  @($Profile)
}

# Start background metrics collection if HighTraffic is on
$metricsJob = $null
if ($HighTraffic) {
  Write-Host "HighTraffic mode enabled. Starting background infrastructure metrics collection..."
  $metricsJob = Start-Job -ScriptBlock {
    param($root, $duration)
    powershell -ExecutionPolicy Bypass -File (Join-Path $root "loadtest\collect_metrics.ps1") -DurationSeconds $duration -IntervalSeconds 5
  } -ArgumentList $root, 3600
}

foreach ($p in $profiles) {
  if (Get-Command k6 -ErrorAction SilentlyContinue) {
    Run-K6 (Join-Path $PSScriptRoot "k6\analyze_prompt.js") "rest_analyze" $p
    Run-K6 (Join-Path $PSScriptRoot "k6\ws_inline_optimize.js") "ws_inline" $p
  } else {
    $stamp = Get-Date -Format "yyyyMMdd_HHmmss"
    $outFile = Join-Path $resultsDir "fallback_${p}_${stamp}.summary.json"
    Write-Host "k6 not found, using python fallback runner for profile=$p"
    python (Join-Path $PSScriptRoot "smoke_runner.py") --base-url $BaseUrl --ws-base $WsBase --out $outFile
  }
}

if ($metricsJob) {
  Write-Host "Stopping background metrics collection..."
  Stop-Job $metricsJob
  Remove-Job $metricsJob
}

Write-Host "Load matrix completed. Results in $resultsDir"
