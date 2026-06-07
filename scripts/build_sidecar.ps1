param(
    [string]$ImageName = "agent_promte/metrics-sidecar:latest",
    [switch]$Push
)

Write-Host "Building metrics sidecar image: $ImageName"
docker build -f ./services/metrics/Dockerfile -t $ImageName .

if ($Push -or $env:DOCKER_PUSH -eq '1') {
    if (-not $env:DOCKER_REGISTRY) {
        Write-Error "DOCKER_REGISTRY is not set. Set registry or omit push."
        exit 1
    }
    $full = "$($env:DOCKER_REGISTRY.TrimEnd('/'))/$ImageName"
    docker tag $ImageName $full
    Write-Host "Pushing $full"
    docker push $full
}
