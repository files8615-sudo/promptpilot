param(
  [switch]$SkipInstall,
  [string]$Profile = "all",
  [string]$BaseUrl = "http://127.0.0.1:8000",
  [string]$WsBase = "ws://127.0.0.1:8000",
  [string]$AuthToken = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Test-Command($name) {
  return [bool](Get-Command $name -ErrorAction SilentlyContinue)
}

function Ensure-K6Installed {
  if (Test-Command "k6") {
    Write-Host "k6 already installed."
    return
  }
  if ($SkipInstall) {
    throw "k6 is not installed and -SkipInstall was provided."
  }

  Write-Host "k6 not found. Attempting installation..."
  if (Test-Command "winget") {
    winget install --id k6.k6 -e --accept-package-agreements --accept-source-agreements
  } elseif (Test-Command "choco") {
    choco install k6 -y
  } else {
    throw "Neither winget nor choco is available. Install k6 manually."
  }

  if (!(Test-Command "k6")) {
    throw "k6 installation attempted but command still unavailable in current shell. Restart terminal and retry."
  }
}

function Ensure-DockerReady {
  if (!(Test-Command "docker")) {
    throw "docker CLI not found. Install Docker Desktop and retry."
  }
  try {
    docker info | Out-Null
  } catch {
    throw "docker is installed but daemon is not ready. Start Docker Desktop and retry."
  }
}

function Ensure-ComposeStack {
  Write-Host "Starting required services (db, redis, api, worker)..."
  docker compose up -d db redis api worker | Out-Host
}

Write-Host "=== High-Traffic Bootstrap (Windows) ==="
Ensure-K6Installed
Ensure-DockerReady
Ensure-ComposeStack

Write-Host "Preflight complete. Running load matrix..."
powershell -ExecutionPolicy Bypass -File ".\loadtest\run_matrix.ps1" `
  -Profile $Profile `
  -BaseUrl $BaseUrl `
  -WsBase $WsBase `
  -AuthToken $AuthToken

Write-Host "Running fault injection..."
powershell -ExecutionPolicy Bypass -File ".\loadtest\fault_injection.ps1"

Write-Host "Collecting infra metrics snapshot..."
powershell -ExecutionPolicy Bypass -File ".\loadtest\collect_metrics.ps1" -DurationSeconds 300 -IntervalSeconds 10

Write-Host "Bootstrap flow complete. Review artifacts in loadtest/results/."

