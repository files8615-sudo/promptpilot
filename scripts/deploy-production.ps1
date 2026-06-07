param(
  [string]$EnvFile = ".env.production"
)

$ErrorActionPreference = "Stop"

Write-Host "Running production migrations..."
alembic upgrade head

Write-Host "Deploying production stack..."
docker compose --env-file $EnvFile up -d --build

Write-Host "Production deployment completed."
Write-Host "Run post-deploy checks immediately."
