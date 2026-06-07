#!/usr/bin/env bash
set -euo pipefail

IMAGE_NAME=${1:-agent_promte/metrics-sidecar:latest}
echo "Building metrics sidecar image: $IMAGE_NAME"
docker build -f ./services/metrics/Dockerfile -t "$IMAGE_NAME" .

if [[ "${DOCKER_PUSH:-0}" == "1" || "${2:-}" == "push" ]]; then
  if [[ -z "${DOCKER_REGISTRY:-}" ]]; then
    echo "DOCKER_REGISTRY is not set. Set registry or omit push." >&2
    exit 1
  fi
  full="${DOCKER_REGISTRY%/}/$IMAGE_NAME"
  docker tag "$IMAGE_NAME" "$full"
  echo "Pushing $full"
  docker push "$full"
fi
