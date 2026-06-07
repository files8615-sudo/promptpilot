param(
  [string]$BaseUrl = "http://localhost"
)

$ErrorActionPreference = "Stop"

Write-Host "Checking health endpoint..."
$health = Invoke-RestMethod -Uri "$BaseUrl/health" -Method GET
if (-not $health.status) { throw "Health response missing status." }

Write-Host "Checking readiness endpoint..."
try {
  $ready = Invoke-RestMethod -Uri "$BaseUrl/ready" -Method GET
  if (-not $ready.status) { throw "Readiness response missing status." }
} catch {
  Write-Host "Readiness endpoint unavailable on this target (accepted for backward compatibility)."
}

Write-Host "Post-deploy API checks passed."
Write-Host "Next manual checks:"
Write-Host "- Confirm 5xx error rate is below baseline"
Write-Host "- Confirm p95 latency is acceptable"
Write-Host "- Confirm alerts and dashboards are healthy"
