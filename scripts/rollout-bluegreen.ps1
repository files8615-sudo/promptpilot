param(
  [ValidateSet("blue","green")]
  [string]$TargetColor = "green",
  [string]$EnvFile = ".env.production"
)

$ErrorActionPreference = "Stop"

$ProjectName = "prompt-$TargetColor"

Write-Host "Applying migrations for $TargetColor rollout..."
alembic upgrade head

Write-Host "Deploying $TargetColor stack..."
docker compose --project-name $ProjectName --env-file $EnvFile up -d --build

Write-Host "Run smoke tests against $TargetColor endpoint before switching traffic."
