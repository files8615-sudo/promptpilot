param(
  [string]$EnvFile = ".env.staging",
  [string]$SmokeBaseUrl = "http://localhost"
)

$ErrorActionPreference = "Stop"

Write-Host "Running staging migrations..."
alembic upgrade head

Write-Host "Deploying staging stack..."
docker compose --env-file $EnvFile up -d --build

Write-Host "Running staging smoke tests..."
powershell -ExecutionPolicy Bypass -File ".\scripts\smoke-tests.ps1" -BaseUrl $SmokeBaseUrl

Write-Host "Staging deployment completed."
