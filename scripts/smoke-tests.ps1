param(
  [string]$BaseUrl = "http://localhost"
)

$ErrorActionPreference = "Stop"

function Assert-StatusCode {
  param(
    [int]$Actual,
    [int[]]$Allowed,
    [string]$Label
  )
  if ($Allowed -notcontains $Actual) {
    throw "$Label failed with status code $Actual"
  }
}

Write-Host "Health check..."
$health = Invoke-WebRequest -Uri "$BaseUrl/health" -Method GET -TimeoutSec 20
Assert-StatusCode -Actual $health.StatusCode -Allowed @(200) -Label "Health"

Write-Host "Readiness check..."
$ready = Invoke-WebRequest -Uri "$BaseUrl/ready" -Method GET -TimeoutSec 20
Assert-StatusCode -Actual $ready.StatusCode -Allowed @(200, 503, 404) -Label "Readiness"

$seed = [Guid]::NewGuid().ToString("N").Substring(0, 8)
$username = "smoke_$seed"
$password = "password123"
$email = "$username@example.com"

Write-Host "Register..."
$registerBody = @{
  username = $username
  email = $email
  password = $password
} | ConvertTo-Json
$registerResp = Invoke-WebRequest -Uri "$BaseUrl/auth/register" -Method POST -ContentType "application/json" -Body $registerBody -TimeoutSec 20
Assert-StatusCode -Actual $registerResp.StatusCode -Allowed @(200) -Label "Register"

Write-Host "Login..."
$loginBody = @{
  username = $username
  password = $password
} | ConvertTo-Json
$loginResp = Invoke-WebRequest -Uri "$BaseUrl/auth/login" -Method POST -ContentType "application/json" -Body $loginBody -TimeoutSec 20
Assert-StatusCode -Actual $loginResp.StatusCode -Allowed @(200) -Label "Login"
$token = ((ConvertFrom-Json $loginResp.Content).access_token)
if (-not $token) { throw "Login did not return access_token" }

Write-Host "Analyze prompt..."
$analyzeBody = @{
  raw_prompt = "Create an onboarding email sequence for SaaS users."
  audience = "new trial users"
  tone = "professional"
  output_format = "checklist"
  enable_optimization = $false
} | ConvertTo-Json
$analyzeResp = Invoke-WebRequest -Uri "$BaseUrl/analyze-prompt" -Method POST -ContentType "application/json" -Headers @{ Authorization = "Bearer $token" } -Body $analyzeBody -TimeoutSec 20
Assert-StatusCode -Actual $analyzeResp.StatusCode -Allowed @(200) -Label "Analyze"

Write-Host "Feedback submit..."
$analyticsResp = Invoke-WebRequest -Uri "$BaseUrl/analytics" -Method GET -Headers @{ Authorization = "Bearer $token" } -TimeoutSec 20
Assert-StatusCode -Actual $analyticsResp.StatusCode -Allowed @(200) -Label "Analytics"
$analytics = ConvertFrom-Json $analyticsResp.Content
$analysisId = $analytics.recent_analyses[0].id
if (-not $analysisId) { throw "Could not resolve analysis id for feedback smoke test." }

$feedbackBody = @{
  analysis_id = $analysisId
  rating = 5
  feedback_text = "Smoke test feedback"
  improvement_suggestions = @("None")
} | ConvertTo-Json
$feedbackResp = Invoke-WebRequest -Uri "$BaseUrl/feedback" -Method POST -ContentType "application/json" -Headers @{ Authorization = "Bearer $token" } -Body $feedbackBody -TimeoutSec 20
Assert-StatusCode -Actual $feedbackResp.StatusCode -Allowed @(200) -Label "Feedback"

Write-Host "Smoke tests passed."
