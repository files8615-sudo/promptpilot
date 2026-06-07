param(
  [int]$DurationSeconds = 300,
  [int]$IntervalSeconds = 10
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$resultsDir = Join-Path $PSScriptRoot "results"
if (!(Test-Path $resultsDir)) { New-Item -ItemType Directory -Path $resultsDir | Out-Null }
$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$outFile = Join-Path $resultsDir "infra_metrics_${stamp}.csv"

if (!(Get-Command docker -ErrorAction SilentlyContinue)) {
  "timestamp,warning" | Out-File -FilePath $outFile -Encoding utf8
  "$((Get-Date).ToString("o")),docker_not_available_collect_on_target_host" | Out-File -FilePath $outFile -Append -Encoding utf8
  Write-Host "Docker not available. Wrote placeholder metrics file: $outFile"
  exit 0
}

"timestamp,container,cpu_pct,mem_usage,mem_pct,net_io,block_io,pids" | Out-File -FilePath $outFile -Encoding utf8

$iterations = [Math]::Max(1, [Math]::Floor($DurationSeconds / $IntervalSeconds))
for ($i = 0; $i -lt $iterations; $i++) {
  $timestamp = (Get-Date).ToString("o")
  $rows = docker stats --no-stream --format "{{.Name}},{{.CPUPerc}},{{.MemUsage}},{{.MemPerc}},{{.NetIO}},{{.BlockIO}},{{.PIDs}}"
  foreach ($row in $rows) {
    "$timestamp,$row" | Out-File -FilePath $outFile -Append -Encoding utf8
  }
  Start-Sleep -Seconds $IntervalSeconds
}

Write-Host "Metrics snapshot saved to $outFile"

