#!/usr/bin/env bash
set -eo pipefail

echo "================================================================"
echo "🚨 AI SaaS Emergency Rollback Automation 🚨"
echo "================================================================"

NAMESPACE="${1:-ai-saas}"
ENVIRONMENT="${2:-prod-us-east}"

if [ -z "$KUBECONFIG" ]; then
    echo "❌ KUBECONFIG is not set. Please ensure you are connected to the cluster."
    exit 1
fi

echo "Rolling back environment: $ENVIRONMENT in namespace: $NAMESPACE"

# Argo Rollouts Rollback (Canary & Blue/Green)
echo "🔄 Checking Argo Rollouts status for api-service..."
ROLLOUT_STATUS=$(kubectl argo rollouts status api-service -n $NAMESPACE --timeout 5s || true)

if echo "$ROLLOUT_STATUS" | grep -q "Degraded\|Paused"; then
    echo "⚠️ Rollout is degraded or paused (Canary/Blue-Green failure detected)."
    echo "⏮️ Initiating Argo Rollout Abort and Rollback..."
    kubectl argo rollouts abort api-service -n $NAMESPACE
    kubectl argo rollouts undo api-service -n $NAMESPACE
    echo "✅ Rollout aborted and rolled back."
else
    echo "✅ Rollout appears healthy or not in progress."
fi

# Standard Deployments Rollback
echo "🔄 Reverting Deployments..."
DEPLOYMENTS=$(kubectl get deployments -n $NAMESPACE -o jsonpath='{.items[*].metadata.name}')

for DEPLOYMENT in $DEPLOYMENTS; do
    echo "⏮️ Rolling back deployment: $DEPLOYMENT"
    kubectl rollout undo deployment/$DEPLOYMENT -n $NAMESPACE
done

echo "================================================================"
echo "✅ Rollback procedure completed successfully."
echo "🔍 Please verify the environment health in Grafana / Jaeger."
echo "================================================================"
