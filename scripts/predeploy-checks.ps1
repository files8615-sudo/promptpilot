param(
  [string]$FrontendPath = ".\frontend"
)

$ErrorActionPreference = "Stop"

Write-Host "Running backend tests..."
pytest tests -q

Write-Host "Running frontend lint..."
Push-Location $FrontendPath
npm run lint

Write-Host "Running frontend build..."
npm run build
Pop-Location

Write-Host "Pre-deploy checks passed."
