# Start test infra and run pytest. Usage: ./run_tests_with_infra.ps1
$ErrorActionPreference = 'Stop'
$compose = "docker-compose.test.yml"
Write-Host "Bringing up test infra from $compose"
docker-compose -f $compose up -d --remove-orphans

# Wait for Postgres and Redis to be healthy
Write-Host "Waiting for services to become healthy (approx up to 60s)"
$max = 60
for ($i=0; $i -lt $max; $i++) {
    $pg = docker inspect --format='{{json .State.Health.Status}}' ${env:COMPOSE_PROJECT_NAME}_postgres_1 2>$null
    $rd = docker inspect --format='{{json .State.Health.Status}}' ${env:COMPOSE_PROJECT_NAME}_redis_1 2>$null
    if ($pg -and $rd -and $pg -match '"healthy"' -and $rd -match '"healthy"') {
        Write-Host "Services healthy"
        break
    }
    Start-Sleep -Seconds 2
}

# Set environment variables for tests
$env:DATABASE_URL = "postgresql://postgres:postgres@localhost:5432/postgres"
$env:REDIS_URL = "redis://localhost:6379/0"
$env:REDIS_QUEUE_URL = "redis://localhost:6379/1"
$env:TEST_USE_HTTP_STUBS = "1"

Write-Host "Running pytest (this may take a while)"
pytest -q --maxfail=3 -o log_cli=true
$exit = $LASTEXITCODE
Write-Host "pytest finished with exit code $exit"

Write-Host "Tearing down test infra"
docker-compose -f $compose down -v
exit $exit
