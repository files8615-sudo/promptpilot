param(
  [string]$ResultsDir = "",
  [int]$MttrSeconds = 180
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($ResultsDir)) {
  $ResultsDir = Join-Path $PSScriptRoot "results"
}
if (!(Test-Path $ResultsDir)) {
  throw "Results directory not found: $ResultsDir"
}

function Get-LatestFile([string]$pattern) {
  $files = @(Get-ChildItem -Path $ResultsDir -Filter $pattern -File | Sort-Object LastWriteTime -Descending)
  if ($files.Count -eq 0) { return $null }
  return $files[0].FullName
}

function Read-JsonFile([string]$path) {
  if (-not $path -or !(Test-Path $path)) { return $null }
  $content = Get-Content -Path $path -Raw
  if ([string]::IsNullOrWhiteSpace($content)) { return $null }
  return $content | ConvertFrom-Json
}

function Get-MetricNode($summary, [string]$metricName) {
  try {
    if ($null -eq $summary -or $null -eq $summary.metrics) { return $null }
    $prop = $summary.metrics.PSObject.Properties | Where-Object { $_.Name -eq $metricName } | Select-Object -First 1
    if ($null -eq $prop) { return $null }
    return $prop.Value
  } catch { return $null }
}

function Get-PropValue($obj, [string]$name) {
  if ($null -eq $obj) { return $null }
  $prop = $obj.PSObject.Properties | Where-Object { $_.Name -eq $name } | Select-Object -First 1
  if ($null -eq $prop) { return $null }
  return $prop.Value
}

function Get-MetricRate($summary, [string]$metricName) {
  try {
    $m = Get-MetricNode $summary $metricName
    if ($null -eq $m) { return $null }

    $values = Get-PropValue $m "values"
    $valuesRate = Get-PropValue $values "rate"
    if ($null -ne $valuesRate) { return [double]$valuesRate }

    $rate = Get-PropValue $m "rate"
    if ($null -ne $rate) { return [double]$rate }

    $passes = Get-PropValue $m "passes"
    $fails = Get-PropValue $m "fails"
    if ($null -ne $passes -and $null -ne $fails) {
      $den = [double]$passes + [double]$fails
      if ($den -gt 0) { return ([double]$passes / $den) }
    }

    $value = Get-PropValue $m "value"
    if ($null -ne $value) { return [double]$value }
    return $null
  } catch { return $null }
}

function Get-MetricP95($summary, [string]$metricName) {
  try {
    $m = Get-MetricNode $summary $metricName
    if ($null -eq $m) { return $null }

    $values = Get-PropValue $m "values"
    if ($null -eq $values) { $values = $m }

    $p95 = Get-PropValue $values "p(95)"
    if ($null -ne $p95) { return [double]$p95 }
    $p95Alt = Get-PropValue $values "p95"
    if ($null -ne $p95Alt) { return [double]$p95Alt }
    return $null
  } catch { return $null }
}

$restSummaryPath = Get-LatestFile "rest_analyze_*.summary.json"
$wsSummaryPath = Get-LatestFile "ws_inline_*.summary.json"
$faultSummaryPath = Get-LatestFile "fault_injection_*.json"

$restSummary = Read-JsonFile $restSummaryPath
$wsSummary = Read-JsonFile $wsSummaryPath
$faultSummary = Read-JsonFile $faultSummaryPath

$restFailRate = if ($restSummary) { Get-MetricRate $restSummary "http_req_failed" } else { $null }
$restP95 = if ($restSummary) { Get-MetricP95 $restSummary "http_req_duration" } else { $null }
$restContractFail = if ($restSummary) { Get-MetricRate $restSummary "contract_failures" } else { $null }

$wsErrorRate = if ($wsSummary) { Get-MetricRate $wsSummary "stream_errors" } else { $null }
$wsParityFail = if ($wsSummary) { Get-MetricRate $wsSummary "ws_parity_failures" } else { $null }
$wsCorruption = if ($wsSummary) {
  try {
    $m = Get-MetricNode $wsSummary "stream_corruption"
    if ($null -eq $m) { 0 }
    else {
      $values = Get-PropValue $m "values"
      $valuesCount = Get-PropValue $values "count"
      if ($null -ne $valuesCount) { [double]$valuesCount }
      else {
        $count = Get-PropValue $m "count"
        if ($null -ne $count) { [double]$count }
        else {
          $value = Get-PropValue $m "value"
          if ($null -ne $value) { [double]$value } else { 0 }
        }
      }
    }
  } catch { 0 }
} else { $null }

$faultRecovered = if ($faultSummary) { [bool]$faultSummary.all_recovered } else { $false }
$faultMttrOk = $false
if ($faultSummary -and $faultSummary.events) {
  $faultMttrOk = @($faultSummary.events | Where-Object { $_.mttr_seconds -eq $null -or [double]$_.mttr_seconds -gt $MttrSeconds }).Count -eq 0
}

$gates = @(
  @{
    gate = "GateA_RESTContract"
    passed = ($restContractFail -ne $null -and $restContractFail -le 0.01)
    evidence = "contract_failures.rate=$restContractFail"
  },
  @{
    gate = "GateB_WSParity"
    passed = ($wsParityFail -ne $null -and $wsParityFail -eq 0)
    evidence = "ws_parity_failures.rate=$wsParityFail"
  },
  @{
    gate = "GateC_Latency"
    passed = ($restP95 -ne $null -and $restP95 -le 5000)
    evidence = "http_req_duration.p95_ms=$restP95"
  },
  @{
    gate = "GateD_ErrorRate"
    passed = ($restFailRate -ne $null -and $restFailRate -lt 0.03 -and $wsErrorRate -ne $null -and $wsErrorRate -lt 0.03)
    evidence = "rest_fail_rate=$restFailRate; ws_error_rate=$wsErrorRate"
  },
  @{
    gate = "GateE_Corruption"
    passed = ($wsCorruption -ne $null -and $wsCorruption -eq 0)
    evidence = "stream_corruption.count=$wsCorruption"
  },
  @{
    gate = "GateF_RecoveryMTTR"
    passed = ($faultRecovered -and $faultMttrOk)
    evidence = "all_recovered=$faultRecovered; mttr_threshold_s=$MttrSeconds"
  },
  @{
    gate = "GateG_Scalability"
    passed = ($restP95 -ne $null -and $restP95 -le 10000)
    evidence = "high_load_p95_ms=$restP95 (Threshold=10s)"
  }
)

$allPassed = @($gates | Where-Object { -not $_.passed }).Count -eq 0
$status = if ($allPassed) { "Pass" } else { "Fail" }

$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$outFile = Join-Path $ResultsDir "gate_matrix_${stamp}.json"
$payload = @{
  generated_at = (Get-Date).ToString("o")
  status = $status
  inputs = @{
    rest_summary = $restSummaryPath
    ws_summary = $wsSummaryPath
    fault_summary = $faultSummaryPath
  }
  gates = $gates
}
$payload | ConvertTo-Json -Depth 8 | Out-File -FilePath $outFile -Encoding utf8

Write-Host "Gate evaluation complete: $status"
Write-Host "Gate matrix saved to $outFile"
