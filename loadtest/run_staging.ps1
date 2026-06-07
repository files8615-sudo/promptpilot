$ErrorActionPreference = "Stop"

$StagingUrl = "https://staging.yourapp.com/api"
$StagingWs = "wss://staging.yourapp.com/ws"

Write-Host "Running load tests against STAGING: $StagingUrl" -ForegroundColor Cyan

Write-Host "1. Smoke Runner (Python)..." -ForegroundColor Yellow
python loadtest/smoke_runner.py --base-url $StagingUrl --ws-base $StagingWs --rest-requests 20 --ws-requests 10

Write-Host "2. k6 REST Baseline Profile..." -ForegroundColor Yellow
k6 run --env BASE_URL=$StagingUrl --env PROFILE=baseline loadtest/k6/analyze_prompt.js

Write-Host "3. k6 WS Baseline Profile..." -ForegroundColor Yellow
k6 run --env BASE_URL=$StagingUrl --env WS_BASE=$StagingWs --env PROFILE=baseline loadtest/k6/ws_inline_optimize.js

Write-Host "Staging load tests completed!" -ForegroundColor Green
