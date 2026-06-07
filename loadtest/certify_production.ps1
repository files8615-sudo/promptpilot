  [string]$AuthToken = "",
  [string]$ComposeFile = "docker-compose.yml",
  [switch]$HighTraffic = $false
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

Write-Host "=== Production Certification: start ==="

Write-Host "[1/5] Preflight check"
try {
  $health = Invoke-WebRequest -Uri "$BaseUrl/health" -UseBasicParsing -TimeoutSec 8
  if ($health.StatusCode -ne 200) { throw "Health endpoint non-200: $($health.StatusCode)" }
} catch {
  throw "Preflight failed. API is not reachable at $BaseUrl"
}

Write-Host "[2/5] Run load matrix (HighTraffic=$HighTraffic)"
$runMatrixArgs = @(
  "-ExecutionPolicy", "Bypass",
  "-File", (Join-Path $PSScriptRoot "run_matrix.ps1"),
  "-Profile", "all",
  "-BaseUrl", $BaseUrl,
  "-WsBase", $WsBase
)
if ($HighTraffic) { $runMatrixArgs += @("-HighTraffic") }
if (-not [string]::IsNullOrWhiteSpace($AuthToken)) {
  $runMatrixArgs += @("-AuthToken", $AuthToken)
}
& powershell @runMatrixArgs

Write-Host "[3/5] Collect infra metrics snapshot"
powershell -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "collect_metrics.ps1") -DurationSeconds 300 -IntervalSeconds 10

Write-Host "[4/5] Execute fault injection and recovery checks"
powershell -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "fault_injection.ps1") -ComposeFile $ComposeFile -BaseUrl $BaseUrl -RecoveryTimeoutSeconds 180

Write-Host "[5/5] Evaluate gate matrix"
powershell -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "evaluate_gates.ps1")

Write-Host "=== Production Certification: complete ==="
