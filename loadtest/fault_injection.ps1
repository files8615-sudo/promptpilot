param(
  [string]$ComposeFile = "docker-compose.yml",
  [int]$PauseSeconds = 45,
  [string]$BaseUrl = "http://127.0.0.1:8000",
  [string]$HealthPath = "/openapi.json",
  [string[]]$WorkerServices = @("worker-fast", "worker-heavy", "worker-optimization"),
  [int]$RecoveryTimeoutSeconds = 180,
  [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

Write-Host "Starting controlled fault-injection sequence..."
$resultsDir = Join-Path $PSScriptRoot "results"
if (!(Test-Path $resultsDir)) { New-Item -ItemType Directory -Path $resultsDir | Out-Null }
$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$outFile = Join-Path $resultsDir "fault_injection_${stamp}.json"
$events = @()

if (!(Get-Command docker -ErrorAction SilentlyContinue) -or $DryRun) {
  Write-Host "Docker not available (or DryRun requested). Emitting fault-injection checklist only."
  Write-Host "1) Restart API under load and measure recovery."
  Write-Host "2) Stop Redis for $PauseSeconds s, then recover; measure error spike and recovery."
  Write-Host "3) Stop worker for $PauseSeconds s, then recover; inspect queue depth."
  Write-Host "4) Restart DB and validate API + worker recovery."
  exit 0
}

function Test-ApiHealthy {
  try {
    $res = Invoke-WebRequest -Uri "$BaseUrl$HealthPath" -TimeoutSec 5 -UseBasicParsing
    return ($res.StatusCode -eq 200)
  } catch {
    return $false
  }
}

function Wait-ApiRecovery([int]$timeoutSeconds) {
  $start = Get-Date
  while (((Get-Date) - $start).TotalSeconds -lt $timeoutSeconds) {
    if (Test-ApiHealthy) {
      return [Math]::Round(((Get-Date) - $start).TotalSeconds, 2)
    }
    Start-Sleep -Seconds 2
  }
  return $null
}

function Recover-Service($serviceName) {
  Write-Host "Recovering $serviceName"
  docker compose -f $ComposeFile up -d $serviceName | Out-Host
  Start-Sleep -Seconds 8
}

function Stop-ServiceIfPresent($serviceName) {
  Write-Host "Stopping $serviceName"
  docker compose -f $ComposeFile stop $serviceName | Out-Host
}

function Recover-Services([string[]]$services) {
  foreach ($serviceName in $services) {
    Recover-Service $serviceName
  }
}

# Scenario 1: API restart under load
Write-Host "[1/4] Restart API"
docker compose -f $ComposeFile restart api | Out-Host
Start-Sleep -Seconds $PauseSeconds
$mttrApi = Wait-ApiRecovery -timeoutSeconds $RecoveryTimeoutSeconds
$events += @{
  scenario = "api_restart"
  mttr_seconds = $mttrApi
  recovered = ($null -ne $mttrApi)
}

# Scenario 2: Redis outage/recovery
Write-Host "[2/4] Stop Redis"
docker compose -f $ComposeFile stop redis | Out-Host
Start-Sleep -Seconds $PauseSeconds
Recover-Service "redis"
$mttrRedis = Wait-ApiRecovery -timeoutSeconds $RecoveryTimeoutSeconds
$events += @{
  scenario = "redis_outage"
  mttr_seconds = $mttrRedis
  recovered = ($null -ne $mttrRedis)
}

# Scenario 3: Worker downscale/recovery
Write-Host "[3/4] Stop Worker"
foreach ($svc in $WorkerServices) {
  Stop-ServiceIfPresent $svc
}
Start-Sleep -Seconds $PauseSeconds
Recover-Services $WorkerServices
$mttrWorker = Wait-ApiRecovery -timeoutSeconds $RecoveryTimeoutSeconds
$events += @{
  scenario = "worker_outage"
  mttr_seconds = $mttrWorker
  recovered = ($null -ne $mttrWorker)
}

# Scenario 4: DB restart (strong disruption)
Write-Host "[4/4] Restart DB"
docker compose -f $ComposeFile restart db | Out-Host
Start-Sleep -Seconds $PauseSeconds
Recover-Service "api"
Recover-Services $WorkerServices
$mttrDb = Wait-ApiRecovery -timeoutSeconds $RecoveryTimeoutSeconds
$events += @{
  scenario = "db_restart"
  mttr_seconds = $mttrDb
  recovered = ($null -ne $mttrDb)
}

$summary = @{
  generated_at = (Get-Date).ToString("o")
  base_url = $BaseUrl
  recovery_timeout_seconds = $RecoveryTimeoutSeconds
  all_recovered = @($events | Where-Object { -not $_.recovered }).Count -eq 0
  events = $events
}
$summary | ConvertTo-Json -Depth 6 | Out-File -FilePath $outFile -Encoding utf8

Write-Host "Fault injection sequence complete. Review loadtest/results and service logs."
Write-Host "Fault summary saved to $outFile"

