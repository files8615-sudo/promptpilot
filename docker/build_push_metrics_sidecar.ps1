param(
    [string]$ImageName = "prompt-metrics-sidecar:latest",
    [string]$Registry = "",
    [string]$Tag = "latest",
    [switch]$Push
)

if ($Registry -ne "") {
    $full = "$Registry/$ImageName`:$Tag"
} else {
    $full = "$ImageName"
}

Write-Host "Building image $full"
docker build -t $full -f docker/metrics-sidecar/Dockerfile ..

if ($Push) {
    if ($Registry -eq "") {
        Write-Error "Registry must be specified when pushing"
        exit 1
    }
    Write-Host "Pushing image $full"
    docker push $full
}

Write-Host "Done. Image: $full"
