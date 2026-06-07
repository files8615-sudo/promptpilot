param(
  [ValidateSet("staging", "production")]
  [string]$Environment = "staging",
  [switch]$SkipPrechecks,
  [switch]$SkipSmoke,
  [string]$BaseUrl = "http://localhost"
)

$ErrorActionPreference = "Stop"

$summary = [ordered]@{
  Environment = $Environment
  StartedAt = (Get-Date).ToString("s")
  Prechecks = "SKIPPED"
  Migrations = "PENDING"
  Deploy = "PENDING"
  SmokeTests = "SKIPPED"
  PostDeployChecks = "PENDING"
  Result = "PENDING"
}

function Invoke-Step {
  param(
    [string]$Name,
    [scriptblock]$Action
  )
  Write-Host ""
  Write-Host "=== $Name ==="
  & $Action
}

try {
  if (-not $SkipPrechecks) {
    Invoke-Step -Name "Pre-deploy checks" -Action {
      powershell -ExecutionPolicy Bypass -File ".\scripts\predeploy-checks.ps1"
    }
    $summary.Prechecks = "PASSED"
  }

  Invoke-Step -Name "Database migrations" -Action {
    alembic upgrade head
  }
  $summary.Migrations = "PASSED"

  $envFile = if ($Environment -eq "staging") { ".env.staging" } else { ".env.production" }
  Invoke-Step -Name "Docker deploy ($Environment)" -Action {
    docker compose --env-file $envFile up -d --build
  }
  $summary.Deploy = "PASSED"

  if (-not $SkipSmoke) {
    Invoke-Step -Name "Smoke tests" -Action {
      python .\scripts\smoke_tests.py --base-url $BaseUrl
    }
    $summary.SmokeTests = "PASSED"
  }

  Invoke-Step -Name "Post-deploy checks" -Action {
    powershell -ExecutionPolicy Bypass -File ".\scripts\postdeploy-checks.ps1" -BaseUrl $BaseUrl
  }
  $summary.PostDeployChecks = "PASSED"

  $summary.Result = "SUCCESS"
}
catch {
  $summary.Result = "FAILED"
  Write-Error $_
  throw
}
finally {
  $summary.EndedAt = (Get-Date).ToString("s")
  Write-Host ""
  Write-Host "=== Release Summary ==="
  $summary.GetEnumerator() | ForEach-Object {
    Write-Host ("{0}: {1}" -f $_.Key, $_.Value)
  }
}
