$ErrorActionPreference = "Stop"

Write-Host "Starting Python Smoke Runner (Local)..." -ForegroundColor Cyan
python loadtest/smoke_runner.py --rest-requests 20 --ws-requests 10

Write-Host "Running k6 REST Smoke Test (Local)..." -ForegroundColor Cyan
k6 run --env PROFILE=smoke loadtest/k6/analyze_prompt.js

Write-Host "Running k6 WS Smoke Test (Local)..." -ForegroundColor Cyan
k6 run --env PROFILE=smoke loadtest/k6/ws_inline_optimize.js

Write-Host "Local load tests completed!" -ForegroundColor Green
